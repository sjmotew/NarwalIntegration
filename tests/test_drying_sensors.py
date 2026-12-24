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


def test_dock_timer_sensor_reads_the_task_timer() -> None:
    coordinator = _coordinator()
    timer = MagicMock(remaining=1800, observed_at=ds.time.monotonic())
    coordinator.data.dock_task_timer.return_value = timer
    sensor = ds.NarwalDockTimerEndSensor(coordinator, "dry_dust_bin", "mdi:x")
    assert sensor.native_value is not None
    coordinator.data.dock_task_timer.return_value = None
    assert sensor.native_value is None


async def test_mop_sensor_polls_the_robot() -> None:
    coordinator = _coordinator()
    coordinator.client.connected = True
    coordinator.client.get_dry_mop_remain_time = AsyncMock(return_value=4519)
    sensor = ds.NarwalMopDryingEndSensor(coordinator)
    sensor.async_write_ha_state = MagicMock()
    await sensor.async_update()
    assert sensor.native_value is not None
    coordinator.client.get_dry_mop_remain_time = AsyncMock(return_value=0)
    await sensor.async_update()
    assert sensor.native_value is None


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (CommandResponse(result_code=0, data={"2": 4519}), 4519),  # Flow 2: "10a723"
        (CommandResponse(result_code=1, data={}), 0),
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
