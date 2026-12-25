"""Battery diagnostics: no serial, no wake or probing absent capabilities."""

from unittest.mock import AsyncMock, MagicMock

import tests.ha_stubs

tests.ha_stubs.install()
from custom_components.narwal.battery_info import BatteryHealthSensor, battery_metrics  # noqa: E402


def test_metrics():
    assert battery_metrics({"1": 6600, "2": 15, "3": "private", "8": 100}) == {
        "full_charge_capacity_mah": 6600,
        "charge_cycles": 15,
        "health": 100,
    }
    for bad in (None, -1, 0, 101, True, "100"):
        assert not battery_metrics({"8": bad})
    assert not battery_metrics({"8": 90, "10": 2})
    assert battery_metrics({"8": 90, "2": 0}) == {"health": 90, "charge_cycles": 0}


async def test_gate_and_throttle():
    coordinator = MagicMock()
    c = coordinator.client
    c.connected = True
    c.robot_awake = False
    c.get_feature_list = AsyncMock(return_value={53: 0})
    c.send_command = AsyncMock()
    sensor = BatteryHealthSensor(coordinator)
    await sensor._refresh(None)
    c.get_feature_list.assert_not_awaited()
    c.robot_awake = True
    await sensor._refresh(None)
    c.send_command.assert_not_awaited()
    c.get_feature_list.return_value = {53: 1}
    c.send_command.return_value.data = {"8": 93, "1": 6000, "3": "private"}
    sensor = BatteryHealthSensor(coordinator)
    sensor.async_write_ha_state = MagicMock()
    await sensor._refresh(None)
    await sensor._refresh(None)
    c.send_command.assert_awaited_once_with("info/battery_info", timeout=8)
    assert sensor.native_value == 93
    assert sensor.extra_state_attributes == {"full_charge_capacity_mah": 6000}
    c.wake.assert_not_called()
