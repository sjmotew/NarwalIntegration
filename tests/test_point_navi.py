"""Go to point: telecontrol/point_navi payload, guards, and the app's cancel."""

from __future__ import annotations

import struct
from unittest.mock import AsyncMock

import blackboxprotobuf
import pytest

from narwal_client.client import NarwalClient, _build_point_navi_payload
from narwal_client.const import (
    CANCEL_TASK_TYPE_NAVI,
    POINT_NAVI_EXPLORE_HIGH,
    POINT_NAVI_EXPLORE_LOW,
    TOPIC_CMD_CANCEL,
    TOPIC_CMD_POINT_NAVI,
    CommandResult,
    WorkingStatus,
)
from narwal_client.models import CommandResponse, MapData


def _float(raw: int) -> float:
    return struct.unpack("<f", struct.pack("<I", raw))[0]


def _client(working_status: WorkingStatus = WorkingStatus.DOCKED) -> NarwalClient:
    client = NarwalClient("127.0.0.1")
    client.state.working_status = working_status
    client.state.map_data = MapData(
        width=100, height=200, resolution=60, origin_x=10, origin_y=20,
        compressed_map=b"\x01",
    )
    client.send_command = AsyncMock(return_value=CommandResponse(result_code=1))
    client.fetch_map = AsyncMock(return_value=client.state.map_data)
    return client


def test_payload_matches_the_app_request() -> None:
    """points[0] = PoseData{location{x, y}, theta 0}, avoidCarpetMask 0, exploreMode."""
    decoded, typedef = blackboxprotobuf.decode_message(
        _build_point_navi_payload(70.5, 190.25, POINT_NAVI_EXPLORE_LOW)
    )
    assert decoded["2"] == 0
    assert decoded["4"] == POINT_NAVI_EXPLORE_LOW
    pose = decoded["5"]
    # Point.x/y and theta are float fields (fixed32), not doubles.
    assert typedef["5"]["message_typedef"]["1"]["message_typedef"]["1"]["type"] == "fixed32"
    assert _float(pose["1"]["1"]) == pytest.approx(70.5)
    assert _float(pose["1"]["2"]) == pytest.approx(190.25)
    assert _float(pose["2"]) == 0.0
    assert set(decoded) == {"2", "4", "5"}


@pytest.mark.asyncio
async def test_go_to_point_sends_point_navi_when_idle() -> None:
    client = _client()
    resp = await client.go_to_point(50.0, 100.0)
    assert resp.accepted
    topic = client.send_command.await_args.args[0]
    payload = client.send_command.await_args.kwargs["payload"]
    assert topic == TOPIC_CMD_POINT_NAVI
    decoded, _ = blackboxprotobuf.decode_message(payload)
    assert decoded["4"] == POINT_NAVI_EXPLORE_HIGH  # the app's value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [WorkingStatus.CLEANING, WorkingStatus.REMAPPING],
)
async def test_go_to_point_refused_during_work(status: WorkingStatus) -> None:
    """The app's judgeCanPointNavi refuses while a clean, pause or return runs."""
    client = _client(status)
    resp = await client.go_to_point(50.0, 100.0)
    assert resp.result_code == CommandResult.NOT_APPLICABLE
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("point", [(-1.0, 100.0), (50.0, 200.0), (100.0, 30.0)])
async def test_go_to_point_rejects_points_outside_the_map(point) -> None:
    client = _client()
    with pytest.raises(ValueError, match="outside"):
        await client.go_to_point(*point)
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_go_to_point_rejects_bad_input() -> None:
    client = _client()
    with pytest.raises(ValueError):
        await client.go_to_point(float("nan"), 10.0)
    with pytest.raises(ValueError):
        await client.go_to_point(50.0, 100.0, explore_mode=7)
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_sends_the_apps_navi_cancel() -> None:
    client = _client()
    await client.stop_point_navigation()
    client.send_command.assert_awaited_once_with(
        TOPIC_CMD_CANCEL, payload=bytes([0x08, CANCEL_TASK_TYPE_NAVI])
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("features", "expected"),
    [
        ({41: 1, 62: 1}, True),  # Flow 2: Agora streaming
        ({54: 1}, True),
        ({1: 1, 41: 1}, False),
        ({1: [3, 62, 80]}, True),  # packed feature ids
    ],
)
async def test_support_follows_the_video_streaming_features(features, expected) -> None:
    client = _client()
    client.get_feature_list = AsyncMock(return_value=features)
    assert await client.supports_point_navigation() is expected
    assert await client.supports_point_navigation() is expected
    client.get_feature_list.assert_awaited_once()


@pytest.mark.asyncio
async def test_go_to_point_allowed_off_dock_and_mid_trip() -> None:
    """The app sends a new target wherever the robot stands, also mid-trip."""
    for status in (WorkingStatus.STANDBY, WorkingStatus.TELECONTROL, WorkingStatus.UNKNOWN):
        client = _client(status)
        resp = await client.go_to_point(50.0, 100.0)
        assert resp.accepted, status


def test_heartbeat_held_back_for_the_whole_trip(monkeypatch) -> None:
    """Quiet from the accepted request until the robot is idle again."""
    import narwal_client.client as client_module

    now = [1000.0]
    monkeypatch.setattr(client_module.time, "monotonic", lambda: now[0])
    client = _client(WorkingStatus.DOCKED)
    assert not client._point_navi_quiet()
    client._point_navi_started = now[0]
    client._point_navi_seen = False

    # Leaving the dock: status 9 is unmapped (UNKNOWN); the start grace covers it.
    client.state.working_status = WorkingStatus.UNKNOWN
    now[0] += 10
    assert client._point_navi_quiet()
    client.state.working_status = WorkingStatus.TELECONTROL
    now[0] += 60
    assert client._point_navi_quiet()
    # Arrived: idle again, the heartbeat resumes and stays on.
    client.state.working_status = WorkingStatus.STANDBY
    assert not client._point_navi_quiet()
    client.state.working_status = WorkingStatus.TELECONTROL
    assert not client._point_navi_quiet()


def test_heartbeat_resumes_when_the_trip_never_starts(monkeypatch) -> None:
    import narwal_client.client as client_module

    now = [1000.0]
    monkeypatch.setattr(client_module.time, "monotonic", lambda: now[0])
    client = _client(WorkingStatus.DOCKED)
    client._point_navi_started = now[0]
    client._point_navi_seen = False
    now[0] += 31
    assert not client._point_navi_quiet()


def test_heartbeat_quiet_is_bounded(monkeypatch) -> None:
    import narwal_client.client as client_module

    now = [1000.0]
    monkeypatch.setattr(client_module.time, "monotonic", lambda: now[0])
    client = _client(WorkingStatus.TELECONTROL)
    client._point_navi_started = now[0]
    client._point_navi_seen = False
    now[0] += 601
    assert not client._point_navi_quiet()


@pytest.mark.asyncio
async def test_accepted_trip_starts_the_quiet_and_stop_ends_it() -> None:
    client = _client()
    await client.go_to_point(50.0, 100.0)
    assert client._point_navi_started is not None
    await client.stop_point_navigation()
    assert client._point_navi_started is None


@pytest.mark.asyncio
async def test_refused_trip_keeps_the_heartbeat() -> None:
    client = _client()
    client.send_command = AsyncMock(return_value=CommandResponse(result_code=2))
    await client.go_to_point(50.0, 100.0)
    assert client._point_navi_started is None


@pytest.mark.asyncio
async def test_go_to_point_converts_camera_grid_to_world() -> None:
    """Camera rooms/vacuum_position are world minus origin; the robot wants world."""
    client = _client()
    await client.go_to_point(50.0, 100.0)
    decoded, _ = blackboxprotobuf.decode_message(
        client.send_command.await_args.kwargs["payload"]
    )
    assert _float(decoded["5"]["1"]["1"]) == pytest.approx(60.0)
    assert _float(decoded["5"]["1"]["2"]) == pytest.approx(120.0)


@pytest.mark.asyncio
async def test_go_to_point_uses_the_freshly_fetched_floor() -> None:
    """A floor switched in the app must not leave the old bounds in use."""
    client = _client()
    new_floor = MapData(
        width=300, height=300, resolution=60, origin_x=-42, origin_y=-139,
        compressed_map=b"\x01",
    )
    held = client.state.map_data
    client.fetch_map = AsyncMock(return_value=new_floor)
    await client.go_to_point(250.0, 250.0)  # outside the cached 100x200 map
    client.fetch_map.assert_awaited_once()
    # The fresh map stays local: the coordinator's refresh adopts it, so the
    # saved trail of the previous floor is not dropped (review 5062052708).
    assert client.state.map_data is held
    decoded, _ = blackboxprotobuf.decode_message(
        client.send_command.await_args.kwargs["payload"]
    )
    assert _float(decoded["5"]["1"]["1"]) == pytest.approx(208.0)
    assert _float(decoded["5"]["1"]["2"]) == pytest.approx(111.0)


@pytest.mark.asyncio
async def test_heartbeat_is_held_back_while_the_request_is_in_flight() -> None:
    client = _client()
    seen: list[bool] = []

    async def _send(*_args, **_kwargs):
        seen.append(client._point_navi_quiet())
        return CommandResponse(result_code=1)

    client.send_command = AsyncMock(side_effect=_send)
    await client.go_to_point(50.0, 100.0)
    assert seen == [True]
    assert client._point_navi_started is not None


@pytest.mark.asyncio
async def test_heartbeat_hold_is_restored_when_the_robot_refuses() -> None:
    client = _client()
    client.send_command = AsyncMock(
        return_value=CommandResponse(result_code=CommandResult.NOT_APPLICABLE)
    )
    await client.go_to_point(50.0, 100.0)
    assert client._point_navi_started is None


@pytest.mark.asyncio
async def test_heartbeat_hold_is_restored_when_sending_fails() -> None:
    client = _client()
    client.send_command = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        await client.go_to_point(50.0, 100.0)
    assert client._point_navi_started is None


@pytest.mark.asyncio
async def test_rejected_point_keeps_the_held_map() -> None:
    """A point outside the fetched map must not replace the held map either."""
    client = _client()
    held = client.state.map_data
    client.fetch_map = AsyncMock(
        return_value=MapData(
            width=10, height=10, resolution=60, origin_x=0, origin_y=0,
            compressed_map=b"\x01",
        )
    )
    with pytest.raises(ValueError):
        await client.go_to_point(50.0, 50.0)
    assert client.state.map_data is held
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_go_to_point_refused_while_returning_after_a_clean() -> None:
    """Status 19 without dock presence is the return after a clean."""
    client = _client(WorkingStatus.TASK_COMPLETED)
    assert not client.state.has_current_dock_presence_signal
    resp = await client.go_to_point(50.0, 100.0)
    assert resp.result_code == CommandResult.NOT_APPLICABLE
    client.send_command.assert_not_awaited()
