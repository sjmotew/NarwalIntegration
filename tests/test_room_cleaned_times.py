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
