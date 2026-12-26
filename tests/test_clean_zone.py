"""Offline tests for rectangular world-grid tasks."""
from unittest.mock import AsyncMock

import blackboxprotobuf
import pytest

from narwal_client.client import NarwalClient, NarwalCommandError, RoomCleanSettings, validate_zones
from narwal_client.const import WorkingStatus
from narwal_client.models import CommandResponse, MapData


@pytest.mark.parametrize("zones", [
    [], [[0, 0, 1, 5]], [[True, 1, 3, 5]], [[1, 2, 3]],
    [[0, 0, 500, 500]], [[0, 0, 4, 4]] * 9, [[0, 0, 4, 4.5]],
])
def test_invalid_zones(zones):
    with pytest.raises(ValueError):
        validate_zones(zones)


def test_zone_wire_format():
    client = NarwalClient("127.0.0.1")
    payload = client._build_zone_clean_payload(
        [[2, 2, -2, -2], [4, 4, 10, 10]], 77, RoomCleanSettings()
    )
    task = blackboxprotobuf.decode_message(payload)[0]["1"]
    assert task["1"] == 77
    first, second = task["2"]
    assert first["1"]["1"] == 2
    assert second["1"]["2"] == second["3"] == 2
    assert first["1"]["3"][0] == {"1": -2, "2": 2}
    assert [p["1"] for p in first["1"]["4"]] == [-1, 0, 1, 1, 0, -1]
    assert first["2"] == second["2"]


@pytest.mark.asyncio
async def test_zone_requires_dock_and_map():
    client = NarwalClient("127.0.0.1")
    client.send_command = AsyncMock(return_value=CommandResponse(result_code=0))
    args = ([[0, 0, 6, 6]], RoomCleanSettings())
    client.fetch_map = AsyncMock(side_effect=lambda: client.state.map_data)
    client.state.map_data = MapData(map_id=77, width=10, height=10)
    await client.start_zone(*args)
    client.state.working_status = WorkingStatus.DOCKED
    client.state.dock_presence = 6
    client.state.dock_field11 = 2
    client.state.map_data = None
    await client.start_zone(*args)
    client.send_command.assert_not_called()
    client.state.map_data = MapData(map_id=77, width=10, height=10)
    await client.start_zone(*args)
    client.send_command.assert_awaited_once()


def _docked_client():
    client = NarwalClient("127.0.0.1")
    client.state.working_status = WorkingStatus.DOCKED
    client.state.dock_presence = 6
    client.state.dock_field11 = 2
    client.state.map_data = MapData(map_id=77, width=10, height=10)
    client.fetch_map = AsyncMock(return_value=MapData(map_id=88, width=10, height=10))
    client.send_command = AsyncMock(return_value=CommandResponse(result_code=0))
    return client


@pytest.mark.asyncio
async def test_zone_uses_fresh_floor():
    client = _docked_client()
    prepare = AsyncMock(return_value=True)
    await client.start_zone([[0, 0, 6, 6]], RoomCleanSettings(), prepare=prepare)
    prepare.assert_awaited_once()
    payload = client.send_command.await_args.kwargs["payload"]
    assert blackboxprotobuf.decode_message(payload)[0]["1"]["1"] == 88


@pytest.mark.asyncio
async def test_zone_map_failure_never_stops_dock_or_uses_cache():
    client = _docked_client()
    client.fetch_map.side_effect = NarwalCommandError("unavailable")
    prepare = AsyncMock(return_value=True)
    result = await client.start_zone([[0, 0, 6, 6]], RoomCleanSettings(), prepare=prepare)
    assert not result.accepted
    prepare.assert_not_awaited()
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_zone_oversized_payload_never_stops_dock(monkeypatch):
    client = _docked_client()
    monkeypatch.setattr(client, "_build_zone_clean_payload", lambda *args: bytes(60001))
    prepare = AsyncMock(return_value=True)
    with pytest.raises(ValueError, match="too large"):
        await client.start_zone([[0, 0, 6, 6]], RoomCleanSettings(), prepare=prepare)
    prepare.assert_not_awaited()
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_zone_floor_changed_during_preparation():
    client = _docked_client()

    async def prepare():
        client.state.map_data = MapData(map_id=99)
        return True

    result = await client.start_zone([[0, 0, 6, 6]], RoomCleanSettings(), prepare=prepare)
    assert not result.accepted
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_zone_same_id_remapped_during_preparation():
    client = _docked_client()

    async def prepare():
        client.state.map_data = MapData(map_id=88, created_at=123, width=10, height=10)
        return True

    result = await client.start_zone([[0, 0, 6, 6]], RoomCleanSettings(), prepare=prepare)
    assert not result.accepted
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("rect", [
    [-6, 10, 0, 12], [-5, 9, 0, 12], [5, 12, 0, 10], [0, 15, -5, 10],
    [200, 200, 210, 210],
])
async def test_zone_checks_every_corner_before_dock_preparation(rect):
    client = _docked_client()
    client.fetch_map.return_value = MapData(
        map_id=88, origin_x=-5, origin_y=10, width=10, height=5
    )
    prepare = AsyncMock(return_value=True)
    with pytest.raises(ValueError, match="outside"):
        await client.start_zone([[4, 14, -5, 10], rect], RoomCleanSettings(), prepare=prepare)
    prepare.assert_not_awaited()
    client.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_zone_accepts_edge_cells_in_reverse_order():
    client = _docked_client()
    client.fetch_map.return_value = MapData(
        map_id=88, origin_x=-5, origin_y=10, width=10, height=5
    )
    result = await client.start_zone([[4, 14, -5, 10]], RoomCleanSettings())
    assert result.accepted


@pytest.mark.asyncio
async def test_zone_requires_known_dimensions():
    client = _docked_client()
    client.fetch_map.return_value = MapData(map_id=88)
    prepare = AsyncMock(return_value=True)
    with pytest.raises(ValueError, match="dimensions"):
        await client.start_zone([[0, 0, 6, 6]], RoomCleanSettings(), prepare=prepare)
    prepare.assert_not_awaited()
    client.send_command.assert_not_awaited()
