"""The CX7's task list (base_status field 46) names its drying task (#171)."""

from __future__ import annotations

from typing import Any

import pytest

import tests.ha_stubs

tests.ha_stubs.install()

import narwal_client.client as client_module  # noqa: E402
from custom_components.narwal.coordinator import (  # noqa: E402
    can_edit_pending_clean_settings,
)
from custom_components.narwal.dock_tasks import (  # noqa: E402
    can_start_dock_task,
    can_start_robot_clean,
    can_stop_dock_task,
)
from narwal_client.client import NarwalClient  # noqa: E402
from narwal_client.const import (  # noqa: E402
    TOPIC_CMD_FORCE_END,
    TOPIC_CMD_GET_BASE_STATUS,
    CommandResult,
)
from narwal_client.models import (  # noqa: E402
    DOCK_TASK_DRY_DOCK_BAG,
    DOCK_TASK_DRY_DUST_BIN,
    DOCK_TASK_DRY_MOP,
    DOCK_TASK_KEYS,
    CommandResponse,
    NarwalState,
)

# Shapes as reported on #171 by @mjsarfatti and @pdb0102.
IDLE = {"3": {"1": 1, "3": 6}, "11": 2, "46": {"1": {"2": {"1": 1}}}}
DOCK_BAG = {
    "3": {"1": 19, "18": 4},
    "11": 2,
    "46": {"1": {"1": 144, "2": {"1": 25}}},
}
ROBOT_BIN = {
    "3": {"1": 14, "12": 6},
    "11": 2,
    "46": {"1": {"1": 25, "2": {"1": 24}}},
}
ROBOT_BIN_AND_MOP = {
    "3": {"1": 14, "12": 4},
    "11": 2,
    "46": {
        "1": [
            {"1": 7, "2": {"1": 24}},
            {"1": 8, "2": [{"1": 9}, {"1": 21}]},
        ]
    },
}


def _cx7(*statuses: dict[str, Any]) -> NarwalState:
    state = NarwalState(reads_dock_task_list=True)
    for status in statuses:
        state.update_from_base_status(status)
    return state


@pytest.mark.parametrize(
    ("status", "task"),
    [(DOCK_BAG, DOCK_TASK_DRY_DOCK_BAG), (ROBOT_BIN, DOCK_TASK_DRY_DUST_BIN)],
    ids=["dock bag", "robot bin"],
)
def test_listed_drying_task_is_on_and_leaves_a_clean_available(status, task) -> None:
    state = _cx7(IDLE, status)

    assert state.active_dock_task_keys == (task,)
    assert can_stop_dock_task(state, task)
    assert not any(can_start_dock_task(state, other) for other in DOCK_TASK_KEYS)
    assert can_start_robot_clean(state)
    assert can_edit_pending_clean_settings(state)


def test_listed_task_replaces_the_reservation_of_a_start_from_home_assistant() -> None:
    state = _cx7(IDLE)
    state.assume_dock_task(DOCK_TASK_DRY_DOCK_BAG)

    state.update_from_base_status(DOCK_BAG)

    assert state.assumed_active_dock_task is None
    assert can_stop_dock_task(state, DOCK_TASK_DRY_DOCK_BAG)
    assert can_edit_pending_clean_settings(state)


def test_two_listed_tasks_are_both_on() -> None:
    state = _cx7(ROBOT_BIN_AND_MOP)

    assert state.active_dock_task_keys == (DOCK_TASK_DRY_MOP, DOCK_TASK_DRY_DUST_BIN)


def test_entries_the_decoder_split_across_keys_are_read() -> None:
    status = {
        **DOCK_BAG,
        "46": {"1": {"2": {"1": 24}}, "1-1": {"2": {"1": 25}, "3": 1}},
    }

    state = _cx7(status)

    assert state.reported_dock_drying_tasks == {
        DOCK_TASK_DRY_DUST_BIN,
        DOCK_TASK_DRY_DOCK_BAG,
    }


def test_a_drying_entry_with_a_stage_is_read_by_its_kind() -> None:
    status = {**DOCK_BAG, "46": {"1": {"2": [{"1": 25}, {"1": 2}]}}}

    state = _cx7(status)

    assert state.active_dock_task_keys == (DOCK_TASK_DRY_DOCK_BAG,)


@pytest.mark.parametrize(
    "later",
    [IDLE, {"3": {"1": 1, "3": 6}, "11": 2}],
    ids=["idle entry", "no field 46"],
)
def test_a_full_status_without_the_task_clears_it(later) -> None:
    state = _cx7(DOCK_BAG, later)

    assert state.active_dock_task_keys == ()
    assert can_start_dock_task(state, DOCK_TASK_DRY_MOP)


def test_a_packet_without_dock_status_keeps_the_list() -> None:
    state = _cx7(DOCK_BAG, {"2": 1120403456})

    assert state.active_dock_task_keys == (DOCK_TASK_DRY_DOCK_BAG,)


def test_a_list_that_is_no_longer_refreshed_expires() -> None:
    state = _cx7(DOCK_BAG)
    state.listed_drying_tasks_time -= 181

    assert state.active_dock_task_keys == ()


def test_the_robot_bin_is_not_drying_off_the_dock() -> None:
    state = _cx7({**ROBOT_BIN_AND_MOP, "3": {"1": 4}, "11": 1, "47": 2})

    assert DOCK_TASK_DRY_DUST_BIN not in state.active_dock_task_keys


def test_other_models_ignore_the_list() -> None:
    state = NarwalState()

    state.update_from_base_status(ROBOT_BIN)

    assert state.active_dock_task_keys == ()


@pytest.mark.parametrize(
    ("prefix", "reads"),
    [("/hEA7OEshlx", True), ("/QoEsI5qYXO", False), (None, False)],
)
def test_only_the_cx7_client_reads_the_list(prefix, reads) -> None:
    client = NarwalClient("192.0.2.1", topic_prefix=prefix)

    assert client.state.reads_dock_task_list is reads


async def test_a_cx7_discovered_after_construction_reads_the_list(monkeypatch) -> None:
    client = NarwalClient("192.0.2.1")

    async def send_command(topic, payload=b"", **kwargs):
        return CommandResponse(
            result_code=CommandResult.SUCCESS, data={"1": b"hEA7OEshlx"}
        )

    monkeypatch.setattr(client, "send_command", send_command)
    await client.get_device_info()
    client.state.update_from_base_status(DOCK_BAG)

    assert client.state.active_dock_task_keys == (DOCK_TASK_DRY_DOCK_BAG,)


@pytest.mark.parametrize("robot_ends_it", [True, False], ids=["ended", "still listed"])
async def test_stop_trusts_the_list_read_back(monkeypatch, robot_ends_it) -> None:
    monkeypatch.setattr(client_module, "_DOCK_TASK_REFRESH_DELAY", 0)
    client = NarwalClient(
        "192.0.2.1", topic_prefix="/hEA7OEshlx", supports_broadcasts=False
    )
    client.state.update_from_base_status(DOCK_BAG)
    robot = {"status": DOCK_BAG}
    sent: list[tuple[str, bytes]] = []

    async def send_command(topic, payload=b"", **kwargs):
        sent.append((topic, payload))
        if topic == TOPIC_CMD_FORCE_END and robot_ends_it:
            robot["status"] = IDLE
        data = {"1": 1}
        if topic == TOPIC_CMD_GET_BASE_STATUS:
            data["2"] = robot["status"]
        return CommandResponse(result_code=CommandResult.SUCCESS, data=data)

    monkeypatch.setattr(client, "send_command", send_command)

    response = await client.stop_dock_task(DOCK_TASK_DRY_DOCK_BAG)

    assert response.accepted
    assert (TOPIC_CMD_FORCE_END, b"\x08\x01") in sent
    expected = () if robot_ends_it else (DOCK_TASK_DRY_DOCK_BAG,)
    assert client.state.active_dock_task_keys == expected


async def test_an_accepted_stop_without_a_read_back_clears_the_task(
    monkeypatch,
) -> None:
    monkeypatch.setattr(client_module, "_DOCK_TASK_REFRESH_DELAY", 0)
    client = NarwalClient(
        "192.0.2.1", topic_prefix="/hEA7OEshlx", supports_broadcasts=False
    )
    client.state.update_from_base_status(DOCK_BAG)
    stopped = False

    async def send_command(topic, payload=b"", **kwargs):
        nonlocal stopped
        if topic == TOPIC_CMD_FORCE_END:
            stopped = True
        elif stopped:
            return CommandResponse(result_code=CommandResult.NOT_READY, data={})
        return CommandResponse(
            result_code=CommandResult.SUCCESS, data={"1": 1, "2": DOCK_BAG}
        )

    monkeypatch.setattr(client, "send_command", send_command)

    await client.stop_dock_task(DOCK_TASK_DRY_DOCK_BAG)

    assert client.state.active_dock_task_keys == ()
