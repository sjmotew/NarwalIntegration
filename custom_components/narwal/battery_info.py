"""Opt-in battery wear data, independent of the live charge level."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import PERCENTAGE, EntityCategory

from .entity import NarwalEntity

_LOGGER = logging.getLogger(__name__)


def battery_metrics(data: dict) -> dict[str, int]:
    """GetBatteryInfo fields, excluding the pack serial and electrical readings."""
    if data.get("10") or type(data.get("8")) is not int or not 1 <= data["8"] <= 100:
        return {}
    result = {"health": data["8"]}
    for field, attr in (
        ("1", "full_charge_capacity_mah"),
        ("2", "charge_cycles"),
        ("9", "rated_capacity_mah"),
    ):
        value = data.get(field)
        if type(value) is int and value >= (0 if field == "2" else 1):
            result[attr] = value
    return result


class BatteryHealthSensor(NarwalEntity, SensorEntity):
    """Poll only while enabled; never wake the robot for diagnostics."""

    _attr_translation_key = "battery_health"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.data['device_id']}_battery_health"
        self._metrics = {}
        self._supported = None
        self._next_read = 0.0

    @property
    def native_value(self):
        return self._metrics.get("health")

    @property
    def extra_state_attributes(self):
        return {key: value for key, value in self._metrics.items() if key != "health"}

    async def async_added_to_hass(self):
        from homeassistant.helpers.event import async_track_time_interval

        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._refresh, timedelta(minutes=10))
        )
        self.async_on_remove(
            self.coordinator.config_entry.async_create_background_task(
                self.hass, self._refresh(None), "narwal-battery-health"
            ).cancel
        )

    async def _refresh(self, _now):
        import time

        client = self.coordinator.client
        now = time.monotonic()
        if (
            self._supported is False
            or now < self._next_read
            or not client.connected
            or not client.robot_awake
        ):
            return
        self._next_read = now + 300
        try:
            if self._supported is None:
                flags = await client.get_feature_list()
                if not flags:
                    return
                # Scalar supportBatteryHealthInfo, or packed IDs in field 1 (#180).
                packed = flags.get(1)
                self._supported = flags.get(53) == 1 or (
                    53 not in flags and isinstance(packed, list) and 53 in packed
                )
            if not self._supported or not client.robot_awake:
                return
            self._next_read = now + 6 * 3600
            response = await client.send_command("info/battery_info", timeout=8)
            # Field 1 is capacity, NOT a command result.
            self._metrics = battery_metrics(response.data)
        except Exception as err:
            _LOGGER.debug("Battery read unavailable: %s", type(err).__name__)
            self._metrics = {}
        self.async_write_ha_state()
