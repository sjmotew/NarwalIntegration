"""Map-editing entity actions: forbidden zones and per-carpet options.

The robot stores both in its map and applies them on every clean. Setting a zone
before a clean and deleting it afterwards makes it temporary; the robot keeps no
notion of that itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .carpet_select import CARPET_OPTIONS
from .narwal_client import NarwalCommandError, NarwalConnectionError
from .narwal_client.map_edit import (
    ForbiddenZoneOperation,
    ForbiddenZoneType,
    carpet_option_operation,
    forbidden_zone_operation,
    next_forbidden_zone_id,
    rectangle_polygon,
)

if TYPE_CHECKING:
    from .vacuum import NarwalVacuum

SERVICE_SET_FORBIDDEN_ZONE = "set_forbidden_zone"
SERVICE_DELETE_FORBIDDEN_ZONE = "delete_forbidden_zone"
SERVICE_SET_CARPET_OPTION = "set_carpet_option"

ATTR_ZONE = "zone"
ATTR_ZONE_ID = "zone_id"
ATTR_BLOCKS = "blocks"
ATTR_CARPET_ID = "carpet_id"
ATTR_OPTION = "option"

FORBIDDEN_ZONE_TYPES = {
    "vacuum": ForbiddenZoneType.VACUUM,
    "mop": ForbiddenZoneType.MOP,
    "vacuum_and_mop": ForbiddenZoneType.VACUUM_AND_MOP,
}


def _rectangle(value: Any) -> list[float]:
    """Validate ``[x1, y1, x2, y2]`` in world grid cells (the units of clean_zone)."""
    if not isinstance(value, list | tuple) or len(value) != 4:
        raise vol.Invalid("zone must be [x1, y1, x2, y2]")
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError) as err:
        raise vol.Invalid("zone must hold four numbers") from err
    if any(abs(item) > 32767 for item in numbers):
        raise vol.Invalid("zone is outside the map grid")
    try:
        rectangle_polygon(*numbers)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err
    return numbers


SET_FORBIDDEN_ZONE_SCHEMA = {
    vol.Required(ATTR_ZONE): _rectangle,
    vol.Optional(ATTR_ZONE_ID): vol.All(vol.Coerce(int), vol.Range(min=1)),
    vol.Optional(ATTR_BLOCKS, default="vacuum_and_mop"): vol.In(FORBIDDEN_ZONE_TYPES),
}
DELETE_FORBIDDEN_ZONE_SCHEMA = {
    vol.Required(ATTR_ZONE_ID): vol.All(vol.Coerce(int), vol.Range(min=1)),
}
SET_CARPET_OPTION_SCHEMA = {
    vol.Required(ATTR_OPTION): vol.In(CARPET_OPTIONS),
    vol.Optional(ATTR_CARPET_ID): vol.All(
        cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=0))]
    ),
}


async def _async_edit(entity: NarwalVacuum, operations: list[bytes]) -> None:
    """Send the edits under the dock action lock and publish the new map."""
    coordinator = entity.coordinator
    try:
        await entity._ensure_awake()
        async with coordinator.dock_action_lock:
            await coordinator.client.edit_map(operations)
    except (NarwalCommandError, NarwalConnectionError, TimeoutError) as err:
        raise HomeAssistantError(f"Narwal map edit failed: {err}") from err
    await coordinator.async_clear_map_display_cache()
    coordinator.async_set_updated_data(coordinator.client.state)


def _held_map(entity: NarwalVacuum) -> Any:
    map_data = entity.coordinator.client.state.map_data
    if map_data is None or not map_data.map_id:
        raise HomeAssistantError("Narwal has no map loaded yet")
    return map_data


async def async_set_forbidden_zone(
    entity: NarwalVacuum,
    zone: list[float],
    blocks: str = "vacuum_and_mop",
    zone_id: int | None = None,
) -> dict[str, Any]:
    """Create or replace a rectangular forbidden zone; return its id."""
    map_data = _held_map(entity)
    if zone_id is None:
        zone_id = next_forbidden_zone_id(map_data.forbidden_zones)
    elif zone_id not in {zone.zone_id for zone in map_data.forbidden_zones}:
        # The robot treats SET as an upsert and would add a zone under this id.
        raise HomeAssistantError(f"Narwal map has no forbidden zone {zone_id}")
    operation = forbidden_zone_operation(
        ForbiddenZoneOperation.SET,
        zone_id,
        rectangle_polygon(*zone),
        FORBIDDEN_ZONE_TYPES[blocks],
    )
    await _async_edit(entity, [operation])
    new_map = entity.coordinator.client.state.map_data
    if new_map is None or zone_id not in {z.zone_id for z in new_map.forbidden_zones}:
        raise HomeAssistantError(
            f"Narwal accepted the edit but the map holds no forbidden zone {zone_id}"
        )
    return {ATTR_ZONE_ID: zone_id}


async def async_delete_forbidden_zone(entity: NarwalVacuum, zone_id: int) -> None:
    """Delete one forbidden zone by id."""
    map_data = _held_map(entity)
    if zone_id not in {zone.zone_id for zone in map_data.forbidden_zones}:
        raise HomeAssistantError(f"Narwal map has no forbidden zone {zone_id}")
    await _async_edit(
        entity, [forbidden_zone_operation(ForbiddenZoneOperation.DELETE, zone_id)]
    )


async def async_set_carpet_option(
    entity: NarwalVacuum, option: str, carpet_id: list[int] | None = None
) -> None:
    """Set the clean option of the given carpets, or of every carpet on the map."""
    map_data = _held_map(entity)
    known = {carpet.carpet_id for carpet in map_data.carpets}
    targets = list(carpet_id) if carpet_id else sorted(known)
    if not targets:
        raise HomeAssistantError("Narwal map has no carpets")
    unknown = [item for item in targets if item not in known]
    if unknown:
        raise HomeAssistantError(f"Narwal map has no carpet {unknown[0]}")
    await _async_edit(
        entity,
        [carpet_option_operation(item, CARPET_OPTIONS[option]) for item in targets],
    )
