"""Binary sensor entities for Narwal vacuum."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NarwalConfigEntry
from .const import (
    CLEAN_WATER_TANK_FAULT_CODES,
    CONSUMABLE_MAINTAIN_ITEMS,
    CONSUMABLE_REPLACE_ITEMS,
    ERROR_HELP_URL_TEMPLATE,
    SEWAGE_TANK_FAULT_CODES,
)
from .coordinator import NarwalCoordinator
from .entity import NarwalDockEntity, NarwalEntity
from .narwal_client import NarwalState


@dataclass(frozen=True, kw_only=True)
class NarwalBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describes a Narwal binary sensor; value_fn returns None when unavailable."""

    value_fn: Callable[[NarwalState], bool | None]
    attrs_fn: Callable[[NarwalState], dict[str, Any] | None] | None = None
    dock_device: bool = False


def _named(items: list[int], names: dict[int, str]) -> list[str]:
    """Names for the consumable ids this integration knows."""
    return [names[i] for i in items if i in names]


def _unnamed(items: list[int], names: dict[int, str]) -> list[int]:
    """Consumable ids that are not in the enum, kept for diagnosis."""
    return [i for i in items if i not in names]


def _tank_problem(
    attr: str, bad: frozenset[int], fault_codes: frozenset[int] = frozenset()
) -> Callable[[NarwalState], bool | None]:
    """A station tank/bag state is a problem when its enum value is one of `bad`.

    An active fault whose code is in `fault_codes` is a problem too, whatever the
    enum says: the robot can report a tank only through the fault (#77).

    The state attr is None when this model doesn't report that field, which
    keeps the entity unavailable rather than asserting "OK".
    """
    def fn(state: NarwalState) -> bool | None:
        if fault_codes.intersection((*state.error_codes, state.pause_fault_code)):
            return True
        value = getattr(state, attr)
        return None if value is None else value in bad
    return fn


# status/time_line_status closing entry, field 1.5 (#166, CX7 capture).
_TIMELINE_END_REASONS = {1: "completed", 7: "fault", 9: "stopped_from_app"}


def _error_attributes(state: Any) -> dict[str, Any]:
    """Return the Error sensor's attributes for a field 1 fault or a field 48 pause fault."""
    pause_fault = not state.error_codes and state.has_pause_fault
    codes = [state.pause_fault_code] if pause_fault else list(state.error_codes)
    attributes: dict[str, Any] = {
        "codes": codes,
        "codes_hex": [f"0x{code:08x}" for code in codes],
        "level": state.pause_fault_level if pause_fault else state.error_level,
        "detail": state.pause_fault_detail if pause_fault else state.error_detail,
        "source": "paused_task" if pause_fault else "error_code" if codes else None,
    }
    if state.timeline_end_reason:
        attributes["end_reason"] = _TIMELINE_END_REASONS.get(
            state.timeline_end_reason, state.timeline_end_reason
        )
    if codes:
        attributes["help_url"] = ERROR_HELP_URL_TEMPLATE.format(code=codes[0])
    return attributes


# Station tank/bag problem sensors. Bad-value sets come from the decoded enums
# (RobotBaseStatus.pbenum): every named value ≥ 2 is an attention state
# (empty / abnormal / not-installed / suggest-replace); 0=unspecified, 1=ok.
BINARY_SENSOR_DESCRIPTIONS: tuple[NarwalBinarySensorEntityDescription, ...] = (
    NarwalBinarySensorEntityDescription(
        key="error",
        translation_key="error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        # base_status field 1 errorCode, or a fault carried by a paused task in
        # field 48 (#212): empty when healthy, populated on a fault.
        value_fn=lambda s: (s.has_error or s.has_pause_fault) if s.raw_base_status else None,
        # Expose the fault detail (numeric code(s), severity, debug string, help link) when present.
        attrs_fn=lambda s: _error_attributes(s) if s.raw_base_status else None,
    ),
    NarwalBinarySensorEntityDescription(
        key="maintenance_required",
        translation_key="maintenance_required",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        # consumable/get_consumable_info maintainItems (clean/check these parts).
        # Only ids in the enum raise a problem: some firmware answers this topic with
        # a payload that is not an id list at all, and an unrecognised value is not
        # evidence of a fault. Unknown ids stay visible for diagnosis.
        value_fn=lambda s: bool(_named(s.maintain_items, CONSUMABLE_MAINTAIN_ITEMS))
        if s.raw_base_status
        else None,
        attrs_fn=lambda s: {
            "items": _named(s.maintain_items, CONSUMABLE_MAINTAIN_ITEMS),
            "unknown_ids": _unnamed(s.maintain_items, CONSUMABLE_MAINTAIN_ITEMS),
        } if s.raw_base_status else None,
    ),
    NarwalBinarySensorEntityDescription(
        key="replacement_required",
        translation_key="replacement_required",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        # consumable/get_consumable_info replaceItems (replace these parts).
        # Same id filtering as maintenance_required above.
        value_fn=lambda s: bool(_named(s.replace_items, CONSUMABLE_REPLACE_ITEMS))
        if s.raw_base_status
        else None,
        attrs_fn=lambda s: {
            "items": _named(s.replace_items, CONSUMABLE_REPLACE_ITEMS),
            "unknown_ids": _unnamed(s.replace_items, CONSUMABLE_REPLACE_ITEMS),
        } if s.raw_base_status else None,
    ),
    NarwalBinarySensorEntityDescription(
        key="clean_water_tank",
        translation_key="clean_water_tank",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        dock_device=True,
        value_fn=_tank_problem(
            "clean_water_tank_state", frozenset({2, 3, 4}), CLEAN_WATER_TANK_FAULT_CODES
        ),
    ),
    NarwalBinarySensorEntityDescription(
        key="sewage_tank",
        translation_key="sewage_tank",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        dock_device=True,
        value_fn=_tank_problem("sewage_tank_state", frozenset({2, 3}), SEWAGE_TANK_FAULT_CODES),
    ),
    NarwalBinarySensorEntityDescription(
        key="dust_box",
        translation_key="dust_box",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        dock_device=True,
        value_fn=_tank_problem("dust_box_state", frozenset({2, 3, 4})),
    ),
    NarwalBinarySensorEntityDescription(
        key="dust_bag",
        translation_key="dust_bag",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        dock_device=True,
        value_fn=_tank_problem("dust_bag_state", frozenset({2, 3, 4})),
    ),
    NarwalBinarySensorEntityDescription(
        key="station_bag",
        translation_key="station_bag",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        dock_device=True,
        value_fn=_tank_problem("station_bag_state", frozenset({2, 3, 4})),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NarwalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Narwal binary sensor entities."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [NarwalDockedSensor(coordinator)]
    entities += [
        (
            NarwalDockBinarySensor(coordinator, description)
            if description.dock_device
            else NarwalBinarySensor(coordinator, description)
        )
        for description in BINARY_SENSOR_DESCRIPTIONS
    ]
    async_add_entities(entities)


class NarwalDockedSensor(NarwalEntity, BinarySensorEntity):
    """Binary sensor that reports whether the vacuum is on the dock."""

    _attr_translation_key = "docked"

    def __init__(self, coordinator: NarwalCoordinator) -> None:
        """Initialize the docked sensor."""
        super().__init__(coordinator)
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_docked"

    @property
    def is_on(self) -> bool | None:
        """Return True if the vacuum is on the dock."""
        state = self.coordinator.data
        if state is None:
            return None
        return state.is_docked


class NarwalBinarySensor(NarwalEntity, BinarySensorEntity):
    """A description-driven Narwal binary sensor (fault / station consumables)."""

    entity_description: NarwalBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: NarwalCoordinator,
        description: NarwalBinarySensorEntityDescription,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """Return the sensor value (None = unavailable)."""
        state = self.coordinator.data
        if state is None:
            return None
        return self.entity_description.value_fn(state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Optional per-sensor attributes (e.g. fault code detail)."""
        state = self.coordinator.data
        if state is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(state)


class NarwalDockBinarySensor(NarwalDockEntity, BinarySensorEntity):
    """A description-driven Narwal binary sensor assigned to the dock device."""

    entity_description: NarwalBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: NarwalCoordinator,
        description: NarwalBinarySensorEntityDescription,
    ) -> None:
        """Initialize the dock binary sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """Return the sensor value (None = unavailable)."""
        state = self.coordinator.data
        if state is None:
            return None
        return self.entity_description.value_fn(state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Optional per-sensor attributes."""
        state = self.coordinator.data
        if state is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(state)
