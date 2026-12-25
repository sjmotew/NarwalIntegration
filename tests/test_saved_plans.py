import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import tests.ha_stubs

tests.ha_stubs.install()
from custom_components.narwal import saved_plans as plans  # noqa: E402
from narwal_client.client import NarwalClient  # noqa: E402

i = NarwalClient._encode_varint_field
msg = NarwalClient._encode_bytes_field


def reply(pid=140, mid=2):
    return SimpleNamespace(
        raw_payload=i(1, 1) + msg(2, i(1, pid) + i(2, mid) + msg(5, "Café".encode()))
    )


def test_list():
    raw = reply().raw_payload
    assert plans.parse_plans(raw)[0]["name"] == "Café"
    assert plans.parse_plans(i(1, 1)) == []
    for bad in (b"", i(1, 2), raw + raw[2:], reply(0).raw_payload):
        with pytest.raises(ValueError):
            plans.parse_plans(bad)


@pytest.mark.parametrize("case", ["ok", "map", "missing", "wrong", "busy", "reject", "timeout"])
async def test_guard(monkeypatch, case):
    c = MagicMock()
    c.async_refresh_action_status = AsyncMock(return_value=True)
    c.async_clear_map_display_cache = AsyncMock()
    cl = c.client
    cl._robot_start_lock = asyncio.Lock()
    cl._start_blocked.return_value = case == "busy"
    cl.state.active_dock_task_keys = ()
    cl.state.map_data = SimpleNamespace(map_id=2, created_at=1)
    cl.fetch_map = AsyncMock(
        return_value=SimpleNamespace(map_id=2, created_at=2 if case == "map" else 1)
    )
    cl._encode_varint_field = i
    cl.send_command = AsyncMock(
        side_effect=[
            reply(141 if case == "missing" else 140),
            reply(141 if case == "wrong" else 140),
            TimeoutError() if case == "timeout" else SimpleNamespace(success=case != "reject"),
        ]
    )
    monkeypatch.setattr(plans, "can_start_cleaning", lambda _: True)
    if case == "ok":
        await plans.start_confirmed_plan(c, 140, 2)
        cl.state.assume_robot_clean.assert_called_once()
        c.record_accepted_clean_start.assert_called_once_with({})
    else:
        with pytest.raises(TimeoutError if case == "timeout" else plans.HomeAssistantError):
            await plans.start_confirmed_plan(c, 140, 2)
        cl.state.assume_robot_clean.assert_not_called()
    starts = [a for a in cl.send_command.await_args_list if a.args[0] == "clean/plan/start"]
    assert len(starts) == int(case in ("ok", "timeout", "reject"))
    if starts:
        assert starts[0].kwargs["payload"] == bytes.fromhex("088c011002")


def test_invalid_ids():
    from custom_components.narwal.vacuum import _positive_plan_number, vol

    assert _positive_plan_number(12) == 12
    for value in (True, 1.5, 0, -1, 2**31, "1"):
        with pytest.raises(vol.Invalid):
            _positive_plan_number(value)
