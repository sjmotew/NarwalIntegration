"""Tests for working_status field 5 (RoomCleanedTimes)."""

from narwal_client.models import NarwalState


def test_parses_repeated_room_cleaned_times():
    state = NarwalState()
    state.update_from_working_status(
        {"5": [{"1": 1, "2": 1}, {"1": 4, "2": 1, "3": 1}], "3": 60}
    )
    assert state.room_cleaned_times == {
        1: {"sweep": 1, "mop": 0, "sweep_mop": 0, "second": 0},
        4: {"sweep": 1, "mop": 1, "sweep_mop": 0, "second": 0},
    }


def test_single_entry_and_missing_field_keep_previous():
    state = NarwalState()
    state.update_from_working_status({"5": {"1": 2, "4": 1}})
    assert state.room_cleaned_times[2]["sweep_mop"] == 1
    state.update_from_working_status({"3": 90})
    assert 2 in state.room_cleaned_times
    state.clear_task_details()
    assert state.room_cleaned_times == {}


def test_invalid_and_empty_reports():
    state = NarwalState()
    state.update_from_working_status({"5": [None, {"1": -1}, {"1": 4, "2": -1, "5": 2}]})
    assert state.room_cleaned_times == {4: {"sweep": 0, "mop": 0, "sweep_mop": 0, "second": 2}}
    state.update_from_working_status({"5": "bad"})
    assert 4 in state.room_cleaned_times
    state.update_from_working_status({"5": []})
    assert not state.room_cleaned_times


def _pending_clean():
    from narwal_client.models import WorkingStatus

    state = NarwalState()
    state.update_from_base_status({"3": {"1": int(WorkingStatus.DOCKED), "10": 1}, "11": 2})
    state.update_from_working_status({"3": 120, "5": {"1": 4, "2": 1}})
    assert not state.room_cleaned_times
    assert state.pending_active_working_status is not None
    return state


def test_external_start_restores_counts_only_after_confirmation():
    state = _pending_clean()
    state.update_from_working_status({"3": 121})
    assert state.is_cleaning
    assert state.room_cleaned_times[4]["sweep"] == 1


def test_latest_pending_snapshot_wins():
    state = _pending_clean()
    state.update_from_working_status({"5": {"1": 4, "2": 2}})
    assert not state.room_cleaned_times
    state.update_from_working_status({"3": 121})
    assert state.room_cleaned_times[4]["sweep"] == 2


def test_confirming_snapshot_including_explicit_empty_wins():
    for value in ([], {"1": 7, "3": 1}):
        state = _pending_clean()
        state.update_from_working_status({"3": 121, "5": value})
        assert set(state.room_cleaned_times) == ({7} if value else set())


def test_regressed_candidate_does_not_leak_counts():
    state = _pending_clean()
    state.update_from_working_status({"3": 10})
    assert state.pending_active_working_status is None
    state.update_from_working_status({"3": 11})
    state.update_from_working_status({"3": 12})
    assert state.is_cleaning
    assert not state.room_cleaned_times
