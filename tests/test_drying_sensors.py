"""Drying end-time sensors and the mop drying read."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

import tests.ha_stubs

tests.ha_stubs.install()

from custom_components.narwal import drying_sensors as ds  # noqa: E402
from narwal_client.models import CommandResponse  # noqa: E402


def test_end_time_is_stable_within_a_minute() -> None:
    first = ds._end_time(3600, None)
    assert first is not None
    assert ds._end_time(3590, first) == first
    assert ds._end_time(0, first) is None
    assert ds._end_time(None, first) is None
    later = ds._end_time(3600 + 600, first)
    assert later - first >= timedelta(minutes=9)


def _coordinator() -> MagicMock:
    coordinator = MagicMock()
    coordinator.config_entry.data = {"device_id": "abc"}
    return coordinator


def _timer_sensor(coordinator: MagicMock) -> ds.NarwalDockTimerEndSensor:
    sensor = ds.NarwalDockTimerEndSensor(coordinator, "dry_dust_bin", "mdi:x")
    sensor.hass = None
    return sensor


def test_dock_timer_sensor_reads_the_task_timer() -> None:
    coordinator = _coordinator()
    timer = MagicMock(remaining=1800, observed_at=ds.time.monotonic())
    coordinator.data.dock_task_timer.return_value = timer
    sensor = _timer_sensor(coordinator)
    sensor._handle_coordinator_update()
    assert sensor.native_value is not None
    # Fresh timer fields without the task: it ended.
    coordinator.data.dock_task_timer.return_value = None
    coordinator.data.has_recent_dock_drying_status = True
    sensor._handle_coordinator_update()
    assert sensor.native_value is None


def test_dock_timer_sensor_clears_on_an_explicit_stop() -> None:
    """An accepted stop removes the task timer; the end must go at once."""
    from narwal_client.models import NarwalState

    state = NarwalState()
    state.set_dock_drying_task("dry_dock_bag", 0, 3600, ("12", "13"))
    state.dock_drying_status_time = ds.time.monotonic()
    coordinator = _coordinator()
    coordinator.data = state
    sensor = ds.NarwalDockTimerEndSensor(coordinator, "dry_dock_bag", "mdi:x")
    sensor.hass = None
    sensor._handle_coordinator_update()
    assert sensor.native_value is not None
    state.clear_dock_drying_task("dry_dock_bag")  # stop accepted, freshness cleared
    sensor._handle_coordinator_update()
    assert sensor.native_value is None


def test_dock_timer_sensor_keeps_its_end_between_packets() -> None:
    """Stale timer fields between dock packets must not flap the sensor to unknown."""
    coordinator = _coordinator()
    coordinator.data.dock_task_timer.return_value = MagicMock(
        remaining=1800, observed_at=ds.time.monotonic()
    )
    sensor = _timer_sensor(coordinator)
    sensor._handle_coordinator_update()
    end = sensor.native_value
    coordinator.data.dock_task_timer.return_value = None
    coordinator.data.has_recent_dock_drying_status = False
    coordinator.data.dock_drying_tasks = {"dry_dust_bin": object()}  # stale, not cleared
    sensor._handle_coordinator_update()
    assert sensor.native_value == end


def test_dock_timer_sensor_expires_without_an_update() -> None:
    coordinator = _coordinator()
    sensor = _timer_sensor(coordinator)
    sensor._end = ds.dt_util.utcnow() - timedelta(seconds=1)
    assert sensor.native_value is None


def _mop_sensor(*, docked=True, awake=True, reply=4519) -> ds.NarwalMopDryingEndSensor:
    coordinator = _coordinator()
    coordinator.client.connected = True
    coordinator.client.robot_awake = awake
    coordinator.data.is_docked = docked
    coordinator.data.assumed_dock_task = ""
    coordinator.client.get_dry_mop_remain_time = AsyncMock(return_value=reply)
    sensor = ds.NarwalMopDryingEndSensor(coordinator)
    sensor.async_write_ha_state = MagicMock()
    return sensor


async def test_idle_docked_robot_is_never_asked() -> None:
    sensor = _mop_sensor()
    sensor._handle_coordinator_update()
    await sensor.async_update()
    sensor.coordinator.client.get_dry_mop_remain_time.assert_not_awaited()


async def test_mop_sensor_reads_after_a_clean_until_zero() -> None:
    sensor = _mop_sensor(docked=False)
    sensor._handle_coordinator_update()  # cleaning arms the read
    await sensor.async_update()  # not docked yet: no read
    sensor.coordinator.client.get_dry_mop_remain_time.assert_not_awaited()
    sensor.coordinator.data.is_docked = True
    sensor._handle_coordinator_update()
    await sensor.async_update()
    assert sensor.native_value is not None
    sensor.coordinator.client.get_dry_mop_remain_time = AsyncMock(return_value=0)
    await sensor.async_update()
    assert sensor.native_value is None
    sensor.coordinator.client.get_dry_mop_remain_time = AsyncMock(return_value=99)
    await sensor.async_update()  # drying over: disarmed, not asked again
    sensor.coordinator.client.get_dry_mop_remain_time.assert_not_awaited()


async def test_mop_sensor_never_wakes_the_robot() -> None:
    sensor = _mop_sensor(awake=False)
    sensor.coordinator.data.assumed_dock_task = "dry_mop"
    sensor._handle_coordinator_update()
    await sensor.async_update()
    sensor.coordinator.client.get_dry_mop_remain_time.assert_not_awaited()


async def test_refusal_stops_the_reads() -> None:
    sensor = _mop_sensor(reply=None)
    sensor.coordinator.data.assumed_dock_task = "dry_mop"
    sensor._handle_coordinator_update()
    await sensor.async_update()
    await sensor.async_update()
    assert sensor.coordinator.client.get_dry_mop_remain_time.await_count == 1


async def test_mop_read_window_ends(monkeypatch) -> None:
    sensor = _mop_sensor()
    sensor.coordinator.data.assumed_dock_task = "dry_mop"
    sensor._handle_coordinator_update()
    sensor._docked_since -= ds.MOP_DRYING_WINDOW + 1
    await sensor.async_update()
    sensor.coordinator.client.get_dry_mop_remain_time.assert_not_awaited()


def test_mop_sensor_only_on_confirmed_models() -> None:
    from custom_components.narwal.const import MOP_DRY_TIME_PRODUCT_KEYS

    coordinator = _coordinator()
    flow2 = ds.drying_sensors(coordinator, "iSuVlI1If2")
    assert "iSuVlI1If2" in MOP_DRY_TIME_PRODUCT_KEYS
    assert any(isinstance(s, ds.NarwalMopDryingEndSensor) for s in flow2)
    cx7 = ds.drying_sensors(coordinator, "hEA7OEshlx")
    assert not any(isinstance(s, ds.NarwalMopDryingEndSensor) for s in cx7)
    assert len(cx7) == 2


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (CommandResponse(result_code=0, data={"2": 4519}), 4519),  # Flow 2: "10a723"
        (CommandResponse(result_code=1, data={}), 0),
        (CommandResponse(result_code=0, data={}), 0),  # empty body: proto3 omits 0
        (CommandResponse(result_code=2, data={}), None),
        (CommandResponse(result_code=0, data={"2": True}), None),
    ],
)
async def test_client_reads_remain_time(reply, expected) -> None:
    from narwal_client.client import NarwalClient

    client = NarwalClient("127.0.0.1")
    client.send_command = AsyncMock(return_value=reply)
    assert await client.get_dry_mop_remain_time() == expected
    assert client.send_command.await_args.args[0] == "supply/get_dry_mop_remain_time"


def test_mop_sensor_is_polled() -> None:
    """CoordinatorEntity.should_poll is False; the mop sensor must override it."""
    assert ds.NarwalMopDryingEndSensor.should_poll.fget(MagicMock()) is True
    assert "should_poll" in ds.NarwalMopDryingEndSensor.__dict__


def test_timer_end_does_not_drift_while_packets_pause(monkeypatch) -> None:
    coordinator = _coordinator()
    timer = MagicMock(remaining=1800, observed_at=1000.0)
    coordinator.data.dock_task_timer.return_value = timer
    sensor = ds.NarwalDockTimerEndSensor(coordinator, "dry_dock_bag", "mdi:x")
    monkeypatch.setattr(ds.time, "monotonic", lambda: 1000.0)
    first = sensor.native_value
    # Ten minutes without a new packet: same remaining, but the end must not move.
    monkeypatch.setattr(ds.time, "monotonic", lambda: 1600.0)
    real_now = ds.dt_util.utcnow
    monkeypatch.setattr(ds.dt_util, "utcnow", lambda: real_now() + timedelta(minutes=10))
    assert sensor.native_value == first
