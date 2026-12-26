"""Narwal Flow Robot Vacuum integration for Home Assistant."""

from __future__ import annotations

import logging
from typing import TypeAlias

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components.vacuum import DOMAIN as VACUUM_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_AREA_ID, ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service

from .clean_profiles import (
    MOP_STRENGTH_OPTIONS,
    ROUTE_OPTIONS,
    SUCTION_OPTIONS,
    WATER_OPTIONS,
    WORK_MODE_OPTIONS,
    suction_for_model,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_MODEL,
    CONF_PRODUCT_KEY,
    DOMAIN,
    PLATFORMS,
    SERVICE_CLEAN_ROOMS,
    SERVICE_SET_PENDING_PROFILES,
    configured_model_name,
)
from .coordinator import (
    NarwalCoordinator,
    can_prepare_clean_start,
)
from .entity import narwal_robot_device_info
from .narwal_client import (
    CommandResult,
    FanLevel,
    NarwalConnectionError,
    RoomCleanSettings,
)
from .narwal_client.client import validate_zones
from .websocket_api import async_setup_websocket_api

_LOGGER = logging.getLogger(__name__)

# Configured from config entries only; async_setup just registers services and
# websocket commands.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

NarwalConfigEntry: TypeAlias = ConfigEntry[NarwalCoordinator]

_CONFIG_ENTRY_MINOR_VERSION = 2
_LEGACY_REPLACED_SENSOR_SUFFIXES = (
    "base_station_cleaning_filter_used_hours",
    "current_room",
    "map_metadata",
    "status",
    "task_progress",
    "task_status",
)

FIELD_ROOMS = "rooms"
FIELD_AREAS = "areas"
FIELD_ALL_ROOMS = "all_rooms"
FIELD_MODE = "mode"
FIELD_SUCTION = "suction"
FIELD_WATER = "water"
FIELD_MOP_STRENGTH = "mop_strength"
FIELD_PASSES = "passes"
FIELD_ROUTE = "route"


def _require_one_room_source(data: dict) -> dict:
    """Rooms, Areas and All rooms are alternatives; the UI cannot enforce that."""
    given = [bool(data.get(key)) for key in (FIELD_ROOMS, FIELD_AREAS, FIELD_ALL_ROOMS)]
    if sum(given) > 1:
        raise vol.Invalid("Choose only one of Rooms, Areas or All rooms")
    return data

SERVICE_CLEAN_ZONE = "clean_zone"
CLEAN_ZONE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTITY_ID): cv.comp_entity_ids,
            vol.Optional(ATTR_DEVICE_ID): cv.ensure_list,
            vol.Optional(ATTR_AREA_ID): cv.ensure_list,
            vol.Required("zones"): validate_zones,
            vol.Optional(FIELD_MODE, default="vacuum_and_mop"): vol.In(WORK_MODE_OPTIONS),
            vol.Optional(FIELD_SUCTION, default="standard"): vol.In(SUCTION_OPTIONS),
            vol.Optional(FIELD_WATER, default="normal"): vol.In(WATER_OPTIONS),
            vol.Optional(FIELD_MOP_STRENGTH, default="normal"): vol.In(MOP_STRENGTH_OPTIONS),
            vol.Optional(FIELD_PASSES, default=1): lambda value: _validate_pass_count(value),
            vol.Optional(FIELD_ROUTE): vol.In(ROUTE_OPTIONS),
        }
    ),
    cv.has_at_least_one_key(ATTR_ENTITY_ID, ATTR_DEVICE_ID, ATTR_AREA_ID),
)

CLEAN_ROOMS_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTITY_ID): cv.comp_entity_ids,
            vol.Optional(ATTR_DEVICE_ID): cv.ensure_list,
            vol.Optional(ATTR_AREA_ID): cv.ensure_list,
            vol.Optional(FIELD_ROOMS): cv.ensure_list,
            vol.Optional(FIELD_AREAS): cv.ensure_list,
            vol.Optional(FIELD_ALL_ROOMS): cv.boolean,
            vol.Optional(FIELD_MODE, default="vacuum_and_mop"): vol.In(WORK_MODE_OPTIONS),
            vol.Optional(FIELD_SUCTION, default="standard"): vol.In(SUCTION_OPTIONS),
            vol.Optional(FIELD_WATER, default="normal"): vol.In(WATER_OPTIONS),
            vol.Optional(FIELD_MOP_STRENGTH, default="normal"): vol.In(MOP_STRENGTH_OPTIONS),
            vol.Optional(FIELD_PASSES, default=1): lambda value: _validate_pass_count(value),
            vol.Optional(FIELD_ROUTE): vol.In(ROUTE_OPTIONS),
        }
    ),
    cv.has_at_least_one_key(FIELD_ROOMS, FIELD_AREAS, FIELD_ALL_ROOMS),
    _require_one_room_source,
)


def _validate_pending_pass_count(value: object) -> int:
    """Pending profiles require integer passes, including in YAML automations."""
    if type(value) is not int or value not in (1, 2, 3):
        raise vol.Invalid("Narwal pass count must be an integer between 1 and 3")
    return value


def _validate_room_reference(value: object) -> int | str:
    """Keep room names intact and reject booleans or coerced numeric IDs."""
    if (type(value) is int and value > 0) or (isinstance(value, str) and value):
        return value
    raise vol.Invalid("Narwal room must be a positive ID or a nonempty name")


_PENDING_PROFILE_FIELDS = {
    vol.Required(FIELD_MODE): vol.In(WORK_MODE_OPTIONS),
    vol.Optional(FIELD_SUCTION): vol.In(SUCTION_OPTIONS),
    vol.Optional(FIELD_WATER): vol.In(WATER_OPTIONS),
    vol.Optional(FIELD_MOP_STRENGTH): vol.In(MOP_STRENGTH_OPTIONS),
    vol.Required(FIELD_PASSES): _validate_pending_pass_count,
    vol.Required(FIELD_ROUTE): vol.In(ROUTE_OPTIONS),
}
SET_PENDING_PROFILES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.comp_entity_ids,
        vol.Required("global_profile"): vol.Schema(_PENDING_PROFILE_FIELDS),
        vol.Required("room_profiles"): {
            _validate_room_reference: vol.Schema(_PENDING_PROFILE_FIELDS)
        },
        vol.Optional("selected_rooms"): [_validate_room_reference],
    }
)


def _suction_for_coordinator(
    coordinator: NarwalCoordinator,
    option: str,
) -> FanLevel:
    """Return the model-valid suction level for a service option."""
    try:
        return suction_for_model(coordinator.config_entry.data, option)
    except ValueError as err:
        raise HomeAssistantError(str(err)) from err


def _domain_data(hass: HomeAssistant) -> dict[str, NarwalCoordinator]:
    """Return Narwal domain runtime data."""
    return hass.data.setdefault(DOMAIN, {})


def _validate_pass_count(value: object) -> int:
    """Return a pass count, rejecting fractional coercion."""
    if isinstance(value, bool):
        raise vol.Invalid("Narwal pass count must be an integer")
    if isinstance(value, int):
        passes = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise vol.Invalid("Narwal pass count must be an integer")
        passes = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text.isdecimal():
            raise vol.Invalid("Narwal pass count must be an integer")
        passes = int(text)
    else:
        raise vol.Invalid("Narwal pass count must be an integer")
    if passes < 1 or passes > 3:
        raise vol.Invalid("Narwal pass count must be between 1 and 3")
    return passes


def _room_tokens(raw_rooms: list) -> list[object]:
    """Return room request tokens split the same way for all/all+room checks.

    A string that is not purely IDs and "all" is a room name and stays whole.
    """
    tokens: list[object] = []
    for item in raw_rooms:
        if isinstance(item, str):
            cleaned = item.strip().strip("[]")
            parts = cleaned.replace(",", " ").split()
            if all(part.isdecimal() or part.lower() == "all" for part in parts):
                tokens.extend(parts)
            elif item.strip():
                tokens.append(item.strip())
        else:
            tokens.append(item)
    return tokens


def _normalise_room_ids(raw_rooms: list) -> list[int | str]:
    """Return room IDs, plus room names left for map resolution, in order."""
    room_ids: list[int | str] = []
    seen: set[int | str] = set()
    for value in _room_tokens(raw_rooms):
        if isinstance(value, str) and value.lower() == "all":
            continue
        if isinstance(value, bool):
            raise HomeAssistantError(f"Invalid Narwal room ID: {value}")
        try:
            if isinstance(value, float):
                if not value.is_integer():
                    raise ValueError
                room_id = int(value)
            elif isinstance(value, int):
                room_id = value
            elif isinstance(value, str) and value.isdecimal():
                room_id = int(value)
            elif isinstance(value, str) and value:
                if value not in seen:
                    seen.add(value)
                    room_ids.append(value)
                continue
            else:
                raise ValueError
        except (TypeError, ValueError) as err:
            raise HomeAssistantError(f"Invalid Narwal room ID: {value}") from err
        if room_id <= 0:
            raise HomeAssistantError("Narwal room IDs must be positive")
        if room_id not in seen:
            seen.add(room_id)
            room_ids.append(room_id)
    return room_ids


def _rooms_requested_all(raw_rooms: list) -> bool:
    """Return True if a service call requests all current map rooms."""
    return any(
        isinstance(item, str) and item.lower() == "all"
        for item in _room_tokens(raw_rooms)
    )


def _area_name(hass: HomeAssistant, area_id: str) -> str:
    """Return an area's display name, falling back to its ID."""
    area = ar.async_get(hass).async_get_area(area_id)
    return area.name if area is not None else area_id


def _room_ids_from_areas(
    hass: HomeAssistant,
    vacuum_entity_id: str,
    area_ids: list[str],
) -> list[int]:
    """Map HA areas to room IDs with the vacuum entity's own area mapping."""
    if not area_ids:
        return []
    entry = er.async_get(hass).async_get(vacuum_entity_id)
    options = entry.options.get(VACUUM_DOMAIN) if entry is not None else None
    area_mapping = options.get("area_mapping") if options else None
    if not area_mapping:
        raise HomeAssistantError(
            f"No area mapping is configured for {vacuum_entity_id}. Map the Narwal "
            "rooms to areas in the vacuum entity's settings first"
        )
    mapped_area_ids = []
    for area_id in area_ids:
        if area_mapping.get(area_id):
            mapped_area_ids.append(area_id)
        else:
            _LOGGER.warning(
                "Area %s is not mapped to a Narwal room of %s and is skipped; add it to "
                "the area mapping in the vacuum entity's settings to clean it",
                _area_name(hass, area_id),
                vacuum_entity_id,
            )
    if not mapped_area_ids:
        raise HomeAssistantError(
            f"None of the selected areas are mapped to a Narwal room of {vacuum_entity_id}: "
            + ", ".join(_area_name(hass, area_id) for area_id in area_ids)
            + ". Add them to the area mapping in the vacuum entity's settings"
        )
    room_ids: list[int] = []
    for area_id in mapped_area_ids:
        for segment in area_mapping[area_id]:
            try:
                room_ids.append(int(segment))
            except (TypeError, ValueError) as err:
                raise HomeAssistantError(
                    f"Area {_area_name(hass, area_id)} maps to an invalid Narwal room: {segment}"
                ) from err
    return room_ids


def _resolve_room_requests(
    requests: list[int | str],
    rooms: list,
) -> tuple[list[int], list[int | str]]:
    """Resolve IDs and exact names against map rooms, keeping request order."""
    known_ids = {room.room_id for room in rooms if room.room_id > 0}
    resolved: list[int] = []
    unknown: list[int | str] = []
    for item in requests:
        if isinstance(item, str):
            matches = [
                room.room_id for room in rooms if room.room_id > 0 and room.display_name == item
            ]
            if len(matches) > 1:
                raise HomeAssistantError(f"Ambiguous Narwal room name: {item}; use a room ID")
            if not matches:
                unknown.append(item)
                continue
            room_id = matches[0]
        elif item in known_ids:
            room_id = item
        else:
            unknown.append(item)
            continue
        if room_id not in resolved:
            resolved.append(room_id)
    return resolved, unknown


async def _async_room_ids_for_coordinator(
    coordinator: NarwalCoordinator,
    raw_rooms: list,
) -> list[int]:
    """Resolve configured service rooms for a single Narwal coordinator."""
    requested_all = _rooms_requested_all(raw_rooms)
    tokens = _room_tokens(raw_rooms)
    if requested_all and len(tokens) > 1:
        raise HomeAssistantError('Use either "all" or explicit room IDs, not both')
    state = coordinator.client.state
    room_ids = [] if requested_all else _normalise_room_ids(raw_rooms)
    # Explicit IDs already on the cached map leave nothing to resolve, so a
    # map refresh that times out must not abort the clean (#108).
    if room_ids and state.map_data is not None:
        resolved, unknown = _resolve_room_requests(room_ids, state.map_data.rooms)
        if not unknown:
            return resolved
    try:
        await coordinator.client.get_map()
    except Exception as err:
        raise HomeAssistantError("Narwal map could not be refreshed") from err
    if state.map_data is None:
        raise HomeAssistantError("Narwal map is not available")
    map_room_ids = [room.room_id for room in state.map_data.rooms if room.room_id > 0]
    known_room_ids = set(map_room_ids)
    if requested_all:
        map_id = coordinator.room_settings_map_id(state.map_data)
        saved_order = coordinator.room_clean_orders.get(map_id or "")
        if saved_order:
            return coordinator.ordered_clean_room_ids_for(
                map_room_ids,
                map_id=map_id,
            )
        return sorted(known_room_ids)

    resolved, unknown = _resolve_room_requests(room_ids, state.map_data.rooms)
    unknown_names = [item for item in unknown if isinstance(item, str)]
    unknown_ids = [item for item in unknown if not isinstance(item, str)]
    if unknown_ids:
        raise HomeAssistantError(
            f"Unknown Narwal room ID: {', '.join(str(room_id) for room_id in unknown_ids)}"
        )
    if unknown_names:
        raise HomeAssistantError(f"Unknown Narwal room name: {', '.join(unknown_names)}")
    return resolved


async def _async_validate_target_permissions(
    hass: HomeAssistant,
    call: ServiceCall,
    entity_ids: list[str],
) -> None:
    """Validate control permission for service target entities."""
    user_id = call.context.user_id
    if not user_id:
        return
    user = await hass.auth.async_get_user(user_id)
    if user is None:
        raise UnknownUser(context=call.context)
    if user.is_admin:
        return
    for entity_id in entity_ids:
        if not user.permissions.check_entity(entity_id, POLICY_CONTROL):
            raise Unauthorized(
                context=call.context,
                entity_id=entity_id,
                permission=POLICY_CONTROL,
            )


async def _async_validate_clean_rooms_targets(
    hass: HomeAssistant,
    call: ServiceCall,
    entity_ids: list[str],
) -> list[str]:
    """Validate clean-room target domains and user permissions."""
    registry = er.async_get(hass)
    vacuum_entity_ids: list[str] = []
    for entity_id in entity_ids:
        registry_entry = registry.async_get(entity_id)
        if (
            entity_id.startswith(f"{VACUUM_DOMAIN}.")
            and registry_entry is not None
            and registry_entry.platform == DOMAIN
            and hass.states.get(entity_id) is not None
        ):
            vacuum_entity_ids.append(entity_id)

    direct_entity_ids = call.data.get(ATTR_ENTITY_ID, [])
    if isinstance(direct_entity_ids, str):
        direct_entity_ids = [direct_entity_ids]
    direct_entity_ids = [
        entity_id
        for entity_id in direct_entity_ids
        if entity_id != "all" and not entity_id.startswith("group.")
    ]
    if any(entity_id not in vacuum_entity_ids for entity_id in direct_entity_ids):
        raise HomeAssistantError("Target must be a Narwal vacuum entity")

    await _async_validate_target_permissions(hass, call, vacuum_entity_ids)
    return vacuum_entity_ids


async def _async_get_service_coordinators(
    hass: HomeAssistant,
    entity_ids: list[str] | None,
) -> list[NarwalCoordinator]:
    """Resolve service entity IDs to Narwal coordinators."""
    data = _domain_data(hass)
    if not entity_ids:
        raise HomeAssistantError("Target a Narwal vacuum")

    registry = er.async_get(hass)
    coordinators: list[NarwalCoordinator] = []
    for entity_id in entity_ids:
        registry_entry = registry.async_get(entity_id)
        if registry_entry is None or registry_entry.config_entry_id is None:
            raise HomeAssistantError(
                f"Narwal target is not loaded: {entity_id}"
            )
        coordinator = data.get(registry_entry.config_entry_id)
        if not isinstance(coordinator, NarwalCoordinator):
            raise HomeAssistantError(
                f"Narwal target is not loaded: {entity_id}"
            )
        if coordinator not in coordinators:
            coordinators.append(coordinator)
    if not coordinators:
        raise HomeAssistantError("Target does not contain a Narwal entity")
    return coordinators


def _async_register_services(hass: HomeAssistant) -> None:
    """Register Narwal domain services."""
    register_clean_rooms = not hass.services.has_service(DOMAIN, SERVICE_CLEAN_ROOMS)
    register_pending_profiles = not hass.services.has_service(DOMAIN, SERVICE_SET_PENDING_PROFILES)
    register_zone = not hass.services.has_service(DOMAIN, SERVICE_CLEAN_ZONE)
    if not register_clean_rooms and not register_pending_profiles and not register_zone:
        return

    async def _async_extract_entity_ids(call: ServiceCall) -> list[str]:
        """Extract target entity IDs across supported HA helper signatures."""
        try:
            entity_ids = await service.async_extract_entity_ids(call)
        except TypeError:
            entity_ids = await service.async_extract_entity_ids(hass, call)
        return list(entity_ids)

    async def _clean_target(call: ServiceCall):
        entity_ids = await _async_extract_entity_ids(call)
        if not entity_ids and any(
            key in call.data for key in (ATTR_ENTITY_ID, ATTR_DEVICE_ID, ATTR_AREA_ID)
        ):
            raise HomeAssistantError("Target does not contain a Narwal entity")
        entity_ids = await _async_validate_clean_rooms_targets(hass, call, entity_ids)
        coordinators = await _async_get_service_coordinators(hass, entity_ids)
        if len(coordinators) != 1:
            raise HomeAssistantError("Target exactly one Narwal vacuum")
        return coordinators[0], entity_ids

    async def async_clean_zone(call: ServiceCall) -> None:
        coordinator, _ = await _clean_target(call)
        client = coordinator.client
        settings = RoomCleanSettings(
            work_mode=WORK_MODE_OPTIONS[call.data[FIELD_MODE]],
            fan=_suction_for_coordinator(coordinator, call.data[FIELD_SUCTION]),
            water=WATER_OPTIONS[call.data[FIELD_WATER]],
            mop_strength=MOP_STRENGTH_OPTIONS[call.data[FIELD_MOP_STRENGTH]],
            passes=call.data[FIELD_PASSES],
            route=ROUTE_OPTIONS.get(call.data.get(FIELD_ROUTE), coordinator.clean_settings.route),
        )
        async with coordinator.dock_action_lock:
            if not await coordinator.async_refresh_dock_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            if not client.state.is_docked or not can_prepare_clean_start(client.state):
                raise HomeAssistantError("Zone cleaning requires an idle docked robot")
            try:
                resp = await client.start_zone(
                    call.data["zones"],
                    settings,
                    apply_map=coordinator.apply_fetched_map,
                    prepare=coordinator.async_prepare_clean_start,
                )
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err
            if not resp.accepted:
                raise HomeAssistantError(f"Zone clean failed ({resp.result_code})")
            coordinator.record_accepted_zone_start(settings)
            await coordinator.async_clear_map_display_cache()
            coordinator.async_set_updated_data(client.state)

    if register_zone:
        hass.services.async_register(
            DOMAIN, SERVICE_CLEAN_ZONE, async_clean_zone, schema=CLEAN_ZONE_SCHEMA
        )

    async def async_clean_rooms(call: ServiceCall) -> None:
        coordinator, entity_ids = await _clean_target(call)
        work_mode = WORK_MODE_OPTIONS[call.data[FIELD_MODE]]
        water = WATER_OPTIONS[call.data[FIELD_WATER]]
        mop_strength = MOP_STRENGTH_OPTIONS[call.data[FIELD_MOP_STRENGTH]]
        passes = call.data[FIELD_PASSES]
        route_label = call.data.get(FIELD_ROUTE)

        # all_rooms overrides rooms and areas, which are then not even resolved.
        if call.data.get(FIELD_ALL_ROOMS):
            raw_rooms = ["all"]
        else:
            raw_rooms = [
                *call.data.get(FIELD_ROOMS, []),
                *_room_ids_from_areas(hass, entity_ids[0], call.data.get(FIELD_AREAS, [])),
            ]

        if not coordinator.client.robot_awake:
            await coordinator.client.wake(timeout=10.0)

        room_ids = await _async_room_ids_for_coordinator(coordinator, raw_rooms)
        if not room_ids:
            raise HomeAssistantError("At least one room must be selected")

        fan = _suction_for_coordinator(coordinator, call.data[FIELD_SUCTION])
        route = ROUTE_OPTIONS.get(route_label, coordinator.clean_settings.route)
        requested_settings = RoomCleanSettings(
            work_mode=work_mode,
            fan=fan,
            water=water,
            mop_strength=mop_strength,
            passes=passes,
            route=route,
        )
        room_settings = coordinator.room_clean_settings_for_rooms(
            room_ids,
            default=requested_settings,
            use_room_profiles=False,
        )

        async with coordinator.dock_action_lock:
            if not await coordinator.async_refresh_dock_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            if not can_prepare_clean_start(coordinator.client.state):
                raise HomeAssistantError("Narwal room clean cannot be started right now")
            if not await coordinator.async_prepare_clean_start():
                raise HomeAssistantError("Narwal room clean cannot be started right now")

            client = coordinator.client
            resp = await client.start_rooms(
                room_ids,
                work_mode=requested_settings.work_mode,
                fan=requested_settings.fan,
                water=requested_settings.water,
                mop_strength=requested_settings.mop_strength,
                passes=requested_settings.passes,
                route=requested_settings.route,
                room_settings=room_settings,
            )
            if resp.result_code == 0:
                result_name = "ACCEPTED"
            else:
                try:
                    result_name = CommandResult(resp.result_code).name
                except ValueError:
                    result_name = f"UNKNOWN({resp.result_code})"
            _LOGGER.info(
                "Clean rooms response: %s (code=%s), rooms=%s",
                result_name,
                resp.result_code,
                room_ids,
            )
            if not resp.accepted:
                raise HomeAssistantError(
                    f"Narwal room clean failed: {result_name} ({resp.result_code})"
                )
            coordinator.clean_settings.work_mode = requested_settings.work_mode
            coordinator.clean_settings.fan = requested_settings.fan
            coordinator.clean_settings.water = requested_settings.water
            coordinator.clean_settings.mop_strength = requested_settings.mop_strength
            coordinator.clean_settings.passes = requested_settings.passes
            coordinator.clean_settings.route = requested_settings.route
            coordinator.record_accepted_clean_start(room_settings)
            client.state.assume_robot_clean()
            await coordinator.async_clear_map_display_cache()
            coordinator.async_set_updated_data(client.state)

    if register_clean_rooms:
        hass.services.async_register(
            DOMAIN,
            SERVICE_CLEAN_ROOMS,
            async_clean_rooms,
            schema=CLEAN_ROOMS_SCHEMA,
        )

    async def _async_apply_pending_profiles(call: ServiceCall) -> None:
        """Apply an idle-only pending profile and selection transaction."""
        entity_ids = await _async_extract_entity_ids(call)
        if len(entity_ids) != 1:
            raise HomeAssistantError("Target exactly one Narwal vacuum")
        entity_ids = await _async_validate_clean_rooms_targets(hass, call, entity_ids)
        coordinators = await _async_get_service_coordinators(hass, entity_ids)
        if len(coordinators) != 1:
            raise HomeAssistantError("Target exactly one Narwal vacuum")
        coordinator = coordinators[0]

        try:
            transaction = coordinator.parse_pending_profile_transaction(
                global_profile=call.data["global_profile"],
                room_profiles=call.data["room_profiles"],
                selected_rooms=call.data.get("selected_rooms"),
            )
            async with coordinator.dock_action_lock:
                coordinator.set_pending_profile_transaction(transaction)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_set_pending_profiles(call: ServiceCall) -> None:
        """Log a visible warning and preserve a failed service result."""
        try:
            await _async_apply_pending_profiles(call)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Pending profiles were not applied for %s: %s",
                call.data.get(ATTR_ENTITY_ID),
                err,
            )
            raise

    if register_pending_profiles:
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_PENDING_PROFILES,
            async_set_pending_profiles,
            schema=SET_PENDING_PROFILES_SCHEMA,
        )


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up Narwal services and websocket commands."""
    _async_register_services(hass)
    async_setup_websocket_api(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Migrate old config entries and remove replaced status sensors."""
    update_kwargs: dict[str, object] = {}

    if config_entry.version < 2:
        _LOGGER.info(
            "Migrating Narwal config entry from version %d to 2",
            config_entry.version,
        )
        new_data = {**config_entry.data}
        if CONF_PRODUCT_KEY not in new_data:
            new_data[CONF_PRODUCT_KEY] = "QoEsI5qYXO"
        if CONF_MODEL not in new_data:
            new_data[CONF_MODEL] = "Narwal Flow"
        update_kwargs["data"] = new_data
        update_kwargs["version"] = 2
        _LOGGER.info("Migration complete: product_key=%s", new_data[CONF_PRODUCT_KEY])

    if getattr(config_entry, "minor_version", 1) < _CONFIG_ENTRY_MINOR_VERSION:
        _async_remove_legacy_replaced_sensors(hass, config_entry)
        update_kwargs["minor_version"] = _CONFIG_ENTRY_MINOR_VERSION

    if update_kwargs:
        hass.config_entries.async_update_entry(config_entry, **update_kwargs)
    return True


def _async_remove_legacy_replaced_sensors(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
) -> None:
    """Remove old sensors now represented by native entities or attributes."""
    device_id = config_entry.data.get(CONF_DEVICE_ID)
    if not device_id:
        return

    registry = er.async_get(hass)
    unique_ids = {
        f"{device_id}_{suffix}" for suffix in _LEGACY_REPLACED_SENSOR_SUFFIXES
    }
    entity_ids: set[str] = set()

    for unique_id in unique_ids:
        entity_id = registry.async_get_entity_id(
            "sensor",
            DOMAIN,
            unique_id,
        )
        if entity_id is not None:
            entity_ids.add(entity_id)

    for entry in er.async_entries_for_config_entry(
        registry,
        config_entry.entry_id,
    ):
        if (
            entry.domain == "sensor"
            and entry.platform == DOMAIN
            and entry.unique_id in unique_ids
        ):
            entity_ids.add(entry.entity_id)

    for entity_id in sorted(entity_ids):
        registry_entry = registry.async_get(entity_id)
        if registry_entry is None or registry_entry.platform != DOMAIN:
            continue
        _LOGGER.info("Removing legacy Narwal sensor %s", entity_id)
        registry.async_remove(entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: NarwalConfigEntry) -> bool:
    """Set up Narwal from a config entry."""
    _async_remove_legacy_replaced_sensors(hass, entry)
    coordinator = NarwalCoordinator(hass, entry)
    try:
        await coordinator.async_setup()
    except NarwalConnectionError as err:
        raise ConfigEntryNotReady(
            f"Cannot connect to Narwal vacuum at {entry.data['host']}: {err}"
        ) from err
    except Exception as err:  # noqa: BLE001 - any startup failure must retry
        # An unexpected exception here leaves the entry in HA's setup-error
        # state, which is never retried (#101). Ask for a retry instead.
        _LOGGER.warning(
            "Narwal setup at %s failed unexpectedly, will retry: %s",
            entry.data.get("host"),
            err,
        )
        raise ConfigEntryNotReady(
            f"Narwal setup at {entry.data.get('host')} failed: {err}"
        ) from err

    entry.runtime_data = coordinator
    _domain_data(hass)[entry.entry_id] = coordinator

    # The dock links to the robot by registry id, so the robot's device must exist
    # before any platform builds a dock entity.
    device_registry = dr.async_get(hass)
    robot_info = narwal_robot_device_info(coordinator)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers=robot_info["identifiers"],
        manufacturer=robot_info["manufacturer"],
        model=robot_info["model"],
        name=robot_info["name"],
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    identifier = (DOMAIN, entry.data["device_id"])
    # async_get_device is deprecated (removed in HA 2027.8) because identifiers are no
    # longer unique across config entries; the per-entry lookup replaces it but does
    # not exist on older Home Assistant (our minimum is 2026.3), so fall back to it.
    get_by_identifier = getattr(device_registry, "async_get_device_by_identifier", None)
    if get_by_identifier is not None:
        device = get_by_identifier(identifier, entry.entry_id)
    else:
        device = device_registry.async_get_device(identifiers={identifier})
    if device is not None:
        device_registry.async_update_device(
            device.id,
            model=configured_model_name(entry.data),
            sw_version=coordinator.client.state.firmware_version or None,
        )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: NarwalConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        await entry.runtime_data.async_shutdown()
        _domain_data(hass).pop(entry.entry_id, None)

    return unload_ok
