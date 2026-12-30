"""Home returns read from each clean mode's phase field (#142)."""

from __future__ import annotations

import pytest

from narwal_client.models import NarwalState, clean_mode_home_return


def _state(field3: dict, **extra) -> NarwalState:
    state = NarwalState()
    state.update_from_base_status({"3": field3, "11": 1, "47": 2, **extra})
    return state


# Flow v01.09.06.07, sweep-and-mop (3.1 = 5, phase in 3.6), maintainer capture in #142.
@pytest.mark.parametrize(
    ("field3", "returning"),
    [
        ({"1": 5, "6": 12}, False),  # self check, starting
        ({"1": 5, "6": 11}, False),  # departure
        ({"1": 5, "6": 7}, False),  # room clean
        ({"1": 5, "6": 4}, False),  # washing the mop mid-task
        ({"1": 5, "6": 2, "13": 1}, False),  # returning to wash: task goes on
        ({"1": 5, "6": 1, "10": 2}, True),  # recalled, travelling home
        ({"1": 5, "6": 1, "10": 1}, True),
        ({"1": 5, "6": 10}, True),  # final parking at the end of the task
    ],
)
def test_sweep_and_mop_phases(field3: dict, returning: bool) -> None:
    state = _state(field3)
    assert state.is_returning is returning
    assert state.is_returning_to_dock is returning


# Flow 2 v01.10.31.07, sweep-then-mop (3.1 = 4, phase in 3.7), live 2026-12-25.
@pytest.mark.parametrize(
    ("field3", "returning"),
    [
        ({"1": 4, "7": 9}, False),  # room mop
        ({"1": 4, "7": 2, "13": 1}, False),  # back to wash
        ({"1": 4, "7": 2, "13": 2}, False),  # parking to wash
        ({"1": 4, "7": 4}, False),  # auto wash
        ({"1": 4, "7": 16, "10": 1}, True),  # auto recall
        ({"1": 4, "7": 12}, True),  # final parking
    ],
)
def test_sweep_then_mop_phases(field3: dict, returning: bool) -> None:
    assert _state(field3).is_returning is returning


def test_recall_phase_alone_is_not_enough() -> None:
    """A recall phase without 3.10 in the same packet keeps the old behaviour."""
    assert not clean_mode_home_return({"1": 5, "6": 1})
    assert not _state({"1": 5, "6": 1}).is_returning


def test_legacy_sweep_then_mop_flag_still_needs_parking() -> None:
    """Old FW 3.7 = 1 with 3.10 = 2 is the existing live-validated return."""
    assert _state({"1": 4, "7": 1, "10": 2}).is_returning


@pytest.mark.parametrize("mode", [1, 7, 14, 19, 99])
def test_no_phase_field_no_return(mode: int) -> None:
    assert not clean_mode_home_return({"1": mode, "6": 10, "10": 2})


def test_non_int_phase_is_ignored() -> None:
    assert not clean_mode_home_return({"1": 5, "6": "10"})
    assert not clean_mode_home_return({"1": 5, "6": True})


def test_return_clears_when_the_next_packet_cleans_again() -> None:
    state = _state({"1": 5, "6": 10})
    assert state.is_returning
    state.update_from_base_status({"3": {"1": 5, "6": 7}, "11": 1, "47": 2})
    assert not state.is_returning


@pytest.mark.parametrize("evidence_only", [False, True])
def test_contact_ends_return_without_task_packet(evidence_only: bool) -> None:
    state = NarwalState()
    state.update_from_base_status({"3": {"1": 4, "7": 1, "10": 2}})
    update = (
        state.update_dock_evidence_from_base_status
        if evidence_only
        else state.update_from_base_status
    )
    update({"11": 1, "47": 2})
    assert state.is_returning
    update({"11": 2, "47": 1})
    assert not state.is_returning
    state.update_from_base_status({"47": 1})
    assert not state.is_returning
