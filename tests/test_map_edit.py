"""Carpets, forbidden zones and the map/operation and config/set bodies (PROTOCOL.md §8)."""

from __future__ import annotations

import struct

import blackboxprotobuf
import pytest

from narwal_client.map_edit import (
    CarpetCleanOption,
    ForbiddenZoneInfo,
    ForbiddenZoneOperation,
    ForbiddenZoneType,
    build_carpet_option_config,
    build_map_operation,
    carpet_option_operation,
    forbidden_zone_operation,
    next_forbidden_zone_id,
    parse_carpet_clean_option,
    parse_map_edit_state,
    rectangle_polygon,
)
from narwal_client.models import MapData


def _f32_bits(value: float) -> int:
    """A float32 as blackboxprotobuf hands back an untyped fixed32."""
    return struct.unpack("<I", struct.pack("<f", value))[0]


# Shape of a Flow 2 get_map field 2 (fw v01.10.31.07): one forbidden zone, two carpets.
FLOW2_MAP_PAYLOAD = {
    "1": 1,
    "2": 188,
    "4": 140,
    "5": 254,
    "6": {"1": -139, "2": 114, "3": -42, "4": 97},
    "9": {
        "1": [
            {"1": _f32_bits(-11.0), "2": _f32_bits(-34.0)},
            {"1": _f32_bits(-6.0), "2": _f32_bits(-34.0)},
            {"1": _f32_bits(-6.0), "2": _f32_bits(-48.0)},
            {"1": _f32_bits(-11.0), "2": _f32_bits(-48.0)},
        ],
        "2": 3,
        "3": 2,
    },
    "26": [
        {"1": 4, "2": [{"1": 21, "2": -91}, {"1": 48, "2": -91}, {"1": 48, "2": -52}], "4": 2},
        {"1": 2, "2": [{"1": 27, "2": 52}, {"1": 46, "2": 83}], "4": 2, "5": 1},
    ],
    "33": 110,
}


class TestParse:
    def test_versions_carpets_and_zones(self) -> None:
        state = parse_map_edit_state(FLOW2_MAP_PAYLOAD)
        assert state.map_version == 188
        assert state.edit_version == 110
        assert [c.carpet_id for c in state.carpets] == [4, 2]
        assert state.carpets[0].bounds == (21, -91, 48, -52)
        assert state.carpets[0].clean_option == CarpetCleanOption.PRESSURE
        assert state.carpets[1].source == 1
        [zone] = state.forbidden_zones
        assert zone.zone_id == 2
        assert zone.zone_type == ForbiddenZoneType.VACUUM_AND_MOP
        assert zone.bounds == (-11.0, -48.0, -6.0, -34.0)

    def test_map_data_carries_them(self) -> None:
        map_data = MapData.from_response({"2": FLOW2_MAP_PAYLOAD})
        assert map_data.map_version == 188
        assert map_data.edit_version == 110
        assert map_data.area == 110  # kept for diagnostics
        assert len(map_data.carpets) == 2
        assert len(map_data.forbidden_zones) == 1

    def test_missing_and_malformed_entries_are_skipped(self) -> None:
        state = parse_map_edit_state({"9": [{"2": 3}, "junk"], "26": {"2": []}})
        assert state.forbidden_zones == []
        assert state.carpets == []
        assert state.map_version == 0

    def test_carpet_option_from_config_get(self) -> None:
        assert parse_carpet_clean_option({"1": 1, "2": {"8": 1, "15": 2}}) == 2
        assert parse_carpet_clean_option({"1": 1}) is None
        assert parse_carpet_clean_option({"2": 7}) is None


class TestEncode:
    def test_config_body_sets_only_field_15(self) -> None:
        assert build_carpet_option_config(CarpetCleanOption.AVOID).hex() == "7804"
        assert build_carpet_option_config(2).hex() == "7802"
        with pytest.raises(ValueError):
            build_carpet_option_config(9)

    def test_forbidden_zone_set_round_trips(self) -> None:
        polygon = rectangle_polygon(29, -6, -7, -47)
        body = build_map_operation(
            1, 188, 110, [forbidden_zone_operation(ForbiddenZoneOperation.SET, 3, polygon)]
        )
        decoded, _ = blackboxprotobuf.decode_message(body)
        assert (decoded["1"], decoded["2"], decoded["3"]) == (1, 188, 110)
        op = decoded["4"]["4"]
        assert op["1"] == ForbiddenZoneOperation.SET
        area = op["2"]
        assert area["2"] == ForbiddenZoneType.VACUUM_AND_MOP
        assert area["3"] == 3
        corners = [
            (struct.unpack("<f", struct.pack("<I", p["1"]))[0],
             struct.unpack("<f", struct.pack("<I", p["2"]))[0])
            for p in area["1"]
        ]
        assert corners == [(-7.0, -6.0), (29.0, -6.0), (29.0, -47.0), (-7.0, -47.0)]

    def test_forbidden_zone_delete_carries_only_the_id(self) -> None:
        payload = forbidden_zone_operation(ForbiddenZoneOperation.DELETE, 2)
        decoded, _ = blackboxprotobuf.decode_message(payload)
        assert decoded["4"] == {"1": ForbiddenZoneOperation.DELETE, "2": {"3": 2}}

    def test_carpet_option_operation(self) -> None:
        decoded, _ = blackboxprotobuf.decode_message(
            carpet_option_operation(4, CarpetCleanOption.AVOID)
        )
        assert decoded["6"] == {"1": 4, "2": 4}

    def test_several_operations_are_repeated_field_4(self) -> None:
        body = build_map_operation(
            1, 0, 0, [carpet_option_operation(4, 4), carpet_option_operation(2, 4)]
        )
        decoded, _ = blackboxprotobuf.decode_message(body)
        assert [entry["6"]["1"] for entry in decoded["4"]] == [4, 2]

    @pytest.mark.parametrize(
        ("call", "args"),
        [
            (build_map_operation, (0, 1, 1, [b"\x00"])),
            (build_map_operation, (1, 1, 1, [])),
            (rectangle_polygon, (1, 1, 1, 5)),
            (forbidden_zone_operation, (ForbiddenZoneOperation.SET, 1, ())),
            (forbidden_zone_operation, (ForbiddenZoneOperation.DELETE, 0)),
        ],
    )
    def test_invalid_input_is_refused(self, call, args) -> None:
        with pytest.raises(ValueError):
            call(*args)


def test_next_zone_id() -> None:
    assert next_forbidden_zone_id([]) == 1
    zones = [ForbiddenZoneInfo(2, ()), ForbiddenZoneInfo(7, ())]
    assert next_forbidden_zone_id(zones) == 8


class TestClientEditMap:
    """edit_map: version from get_editable_map, one retry on a stale version."""

    def _client(self, replies):
        from unittest.mock import AsyncMock

        from narwal_client.client import NarwalClient
        from narwal_client.models import CommandResponse

        client = NarwalClient("127.0.0.1")
        sent: list[tuple[str, bytes]] = []
        queue = list(replies)

        async def send_command(topic, payload=b"", timeout=0.0):
            sent.append((topic, payload))
            code, data = queue.pop(0)
            return CommandResponse(result_code=code, data=data)

        client.send_command = AsyncMock(side_effect=send_command)
        return client, sent

    async def test_uses_editable_map_version_and_keeps_the_edited_map(self) -> None:
        edited = dict(FLOW2_MAP_PAYLOAD, **{"33": 123})
        client, sent = self._client(
            [
                (1, {"2": FLOW2_MAP_PAYLOAD}),  # get_map: 2.33 lags at 110
                (1, {"3": 122}),  # get_editable_map
                (1, {"2": edited, "3": 123}),  # map/operation
            ]
        )
        result = await client.edit_map([carpet_option_operation(4, 4)])
        topics = [topic for topic, _ in sent]
        assert topics == ["map/get_map", "map/get_editable_map", "map/operation"]
        assert sent[1][1].hex() == "0801"
        request, _ = blackboxprotobuf.decode_message(sent[2][1])
        assert (request["1"], request["2"], request["3"]) == (1, 188, 122)
        assert result.edit_version == 123
        assert client.state.map_data is result

    async def test_retries_once_with_the_version_the_robot_names(self) -> None:
        client, sent = self._client(
            [
                (1, {"2": FLOW2_MAP_PAYLOAD}),
                (1, {"3": 110}),
                (2, {"3": 122, "4": 1}),  # ERROR_CODE_UNMATCHED_EDIT_VERSION
                (1, {"2": FLOW2_MAP_PAYLOAD, "3": 123}),
            ]
        )
        await client.edit_map([carpet_option_operation(4, 4)])
        retry, _ = blackboxprotobuf.decode_message(sent[3][1])
        assert retry["3"] == 122

    async def test_other_refusals_raise(self) -> None:
        from narwal_client.client import NarwalCommandError

        client, _ = self._client(
            [(1, {"2": FLOW2_MAP_PAYLOAD}), (1, {"3": 122}), (2, {"3": 122, "4": 9})]
        )
        with pytest.raises(NarwalCommandError, match="error 9"):
            await client.edit_map([carpet_option_operation(4, 4)])

    async def test_refused_while_a_task_runs(self) -> None:
        from narwal_client.client import NarwalCommandError

        client, sent = self._client([])
        client.state.assume_robot_clean()
        with pytest.raises(NarwalCommandError, match="no task"):
            await client.edit_map([carpet_option_operation(4, 4)])
        assert sent == []
