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
    timer = MagicMock(remaining=1800)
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
