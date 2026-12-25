"""Test measured previews, including refusal to reuse stale results."""

from types import SimpleNamespace

import pytest

import tests.ha_stubs

tests.ha_stubs.install()
from custom_components.narwal.duration_preview import DurationPreview  # noqa: E402
from narwal_client.client import RoomCleanSettings  # noqa: E402
from tests.test_vacuum_send_command import _vacuum  # noqa: E402


def sample(model, seconds, fail=None):
    state = SimpleNamespace(
        map_data=SimpleNamespace(map_id=1, created_at=22),
        is_docked=False,
        has_error=False,
        is_paused=False,
        raw_base_status={"15": 1},
        cleaning_time=seconds,
        cleaning_area=10,
        task_progress_percent=100,
    )
    profiles = {4: RoomCleanSettings(), 1: RoomCleanSettings()}
    model.begin(state, profiles)
    model.started -= seconds
    state.is_paused = fail == "paused"
    state.has_error = fail == "error"
    if fail == "map":
        state.map_data.created_at = 30
    if fail == "early":
        state.task_progress_percent = 35
    model.observe(state, changed=fail == "changed", active=True)
    state.is_docked = True
    if fail != "stale":
        state.raw_base_status = {"15": 2 if fail == "aborted" else 1}
    model.observe(state, changed=False, active=False)
    return state.map_data, profiles


@pytest.mark.parametrize("fail", ["paused", "error", "map", "early", "changed", "stale", "aborted"])
def test_exclude(fail):
    model = DurationPreview()
    sample(model, 320, fail)
    assert not model.samples


def test_match_and_median():
    model = DurationPreview()
    for seconds in (300, 400, 1200):
        floor, profiles = sample(model, seconds)
    assert model.estimate(floor, profiles) == {"estimated_seconds": 400, "sample_count": 3}
    assert model.estimate(floor, dict(reversed(profiles.items())))["sample_count"] == 0
    profiles[1].passes = 2
    assert model.estimate(floor, profiles)["estimated_seconds"] is None


async def test_action_is_local():
    vac = _vacuum()
    c = vac.coordinator
    c.duration_preview = DurationPreview()
    floor, profiles = sample(c.duration_preview, 420)
    floor.rooms = [SimpleNamespace(room_id=k) for k in profiles]
    c.data = SimpleNamespace(map_data=floor)
    c.selected_clean_room_ids_for.return_value = list(profiles)
    c.room_clean_settings_for_rooms.return_value = profiles
    assert (await vac.async_estimate_cleaning_duration())["estimated_seconds"] == 420
    c.client.send_command.assert_not_awaited()


def test_wall_duration_includes_unmetered_phases(monkeypatch):
    from custom_components.narwal import duration_preview

    clock = [100.0]
    monkeypatch.setattr(duration_preview, "monotonic", lambda: clock[0])
    model = DurationPreview()
    floor = SimpleNamespace(map_id=1, created_at=22)
    profiles = {1: RoomCleanSettings()}
    state = SimpleNamespace(
        map_data=floor,
        has_error=False,
        is_paused=False,
        raw_base_status={"15": 1},
        is_docked=False,
        task_progress_percent=99,
        cleaning_time=5028,
        cleaning_area=10,
    )
    model.begin(state, profiles)
    clock[0] += 5535
    model.observe(state, changed=False, active=True)
    clock[0] += 476
    state.is_docked = True
    model.observe(state, changed=False, active=False)
    assert not model.samples
    clock[0] += 12
    state.raw_base_status = {"15": 1}
    model.observe(state, changed=False, active=False)
    model.observe(state, changed=False, active=False)
    assert model.estimate(floor, profiles) == {"estimated_seconds": 6011, "sample_count": 1}


@pytest.mark.parametrize("reason", ["late", "restart", "aborted"])
def test_delayed_result_is_bounded(reason):
    model = DurationPreview()
    floor, profiles = sample(model, 321, "stale")
    state = SimpleNamespace(
        map_data=floor,
        has_error=False,
        is_paused=False,
        raw_base_status={"15": 2 if reason == "aborted" else 1},
        is_docked=True,
    )
    if reason == "late":
        model.started -= 91
    model.observe(state, changed=False, active=reason == "restart")
    state.raw_base_status = {"15": 1}
    model.observe(state, changed=False, active=False)
    assert model.estimate(floor, profiles)["sample_count"] == 0
