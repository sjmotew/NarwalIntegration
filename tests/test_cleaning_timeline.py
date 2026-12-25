"""Synthetic full timeline; no household identifiers or timestamps."""

import pytest

import tests.ha_stubs

tests.ha_stubs.install()
from custom_components.narwal.timeline import cleaning_timeline  # noqa: E402
from narwal_client.client import NarwalClient  # noqa: E402
from narwal_client.models import CommandResponse  # noqa: E402
from tests.test_vacuum_send_command import _vacuum  # noqa: E402

number = NarwalClient._encode_varint_field
msg = NarwalClient._encode_bytes_field


def node(key, event, mode=2, kind=1, room=1):
    zone = number(1, kind) + number(2, room) + number(4, mode)
    sub = number(1, event) + msg(2, zone)
    return msg(
        1,
        number(1, 1700000000000000000 + key * 10**9) + number(2, 4) + msg(3, sub) + number(8, key),
    )


def reply(*nodes):
    return number(1, 1) + msg(2, b"".join(nodes))


def test_passes():
    first = node(1, 2)
    result = cleaning_timeline(reply(first, first, node(2, 1, 3), node(3, 2, kind=2)))
    assert result["current_room_id"] == 1
    assert result["room_passes"] == {"1": {"vacuum": 1, "mop": 0, "vacuum_and_mop": 0}}
    assert not result["end"]
    end = msg(1, number(1, 1700000010000000000) + number(2, 6) + number(5, 2))
    result = cleaning_timeline(reply(first, node(2, 2, 3), node(3, 2, 4), end))
    assert result["end"] and result["result"] == 2
    assert result["room_passes"]["1"] == {"vacuum": 1, "mop": 1, "vacuum_and_mop": 1}


def test_shared_node_key_does_not_hide_later_pass():
    other = node(2, 2).replace(number(8, 2), number(8, 1))
    assert cleaning_timeline(reply(node(1, 2), other))["room_passes"]["1"]["vacuum"] == 2


def test_bounded():
    snapshot = cleaning_timeline(reply(*(node(k, 2) for k in range(110))))
    assert snapshot["truncated"] and len(snapshot["events"]) == 100
    assert snapshot["room_passes"]["1"]["vacuum"] == 110
    assert cleaning_timeline(reply())["events"] == []


@pytest.mark.parametrize("data", [b"", bytes([8, 2]), bytes([8, 1, 18, 8]), reply(msg(1, b""))])
def test_bad(data):
    with pytest.raises(ValueError):
        cleaning_timeline(data)


@pytest.mark.parametrize(
    "data",
    [
        bytes.fromhex("08 01 10 01"),  # timeline
        reply(number(1, 1)),  # repeated node
        reply(msg(1, number(1, 1700000000000000000) + number(3, 1))),  # clean
        reply(msg(1, number(1, 1700000000000000000) + msg(3, number(2, 1)))),  # zone
        reply(node(1, 2)) + number(2, 1),  # malformed alongside a valid timeline
    ],
)
def test_wrong_message_wire_type(data):
    with pytest.raises(ValueError, match="invalid timeline message field"):
        cleaning_timeline(data)


def test_empty_snapshot_and_unknown_fields():
    assert cleaning_timeline(number(1, 1))["events"] == []
    assert cleaning_timeline(reply() + number(99, 1))["events"] == []


async def test_read_only():
    vac = _vacuum(CommandResponse(raw_payload=reply(node(1, 1))))
    assert (await vac.async_get_cleaning_timeline())["current_room_id"] == 1
    vac.coordinator.client.send_command.assert_awaited_once_with(
        "info/get_clean_time_line", bytes([8, 3]), timeout=8.0
    )
