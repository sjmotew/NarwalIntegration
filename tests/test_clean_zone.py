"""Offline tests for rectangular world-grid tasks."""
from unittest.mock import AsyncMock

import blackboxprotobuf
import pytest

from narwal_client.client import NarwalClient, RoomCleanSettings, validate_zones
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
    client.state.map_data = MapData(map_id=77)
    await client.start_zone(*args)
    client.state.working_status = WorkingStatus.DOCKED
    client.state.dock_presence = 6
    client.state.dock_field11 = 2
    client.state.map_data = None
    await client.start_zone(*args)
    client.send_command.assert_not_called()
    client.state.map_data = MapData(map_id=77)
    await client.start_zone(*args)
    client.send_command.assert_awaited_once()
