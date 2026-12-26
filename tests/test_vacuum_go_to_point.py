"""narwal.go_to_point / narwal.stop_go_to_point on the vacuum entity."""

from __future__ import annotations

import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

import tests.ha_stubs

tests.ha_stubs.install()

from narwal_client.const import POINT_NAVI_EXPLORE_MID, CommandResult  # noqa: E402
from narwal_client.models import CommandResponse, NarwalState  # noqa: E402
from tests.test_vacuum_segments import _make_vacuum  # noqa: E402

_HomeAssistantError = sys.modules["homeassistant.exceptions"].HomeAssistantError


def _vacuum(*, supported: bool = True, result: int = CommandResult.SUCCESS):
    vac = _make_vacuum(NarwalState())
    vac.hass = MagicMock()
    vac.entity_id = "vacuum.narwal"
    client = vac.coordinator.client
    client.robot_awake = True
    client.supports_point_navigation = AsyncMock(return_value=supported)
    client.go_to_point = AsyncMock(return_value=CommandResponse(result_code=result))
    client.stop_point_navigation = AsyncMock(return_value=CommandResponse(result_code=result))
    vac.coordinator.async_refresh_action_status = AsyncMock(return_value=True)
    return vac


async def test_registers_both_actions(monkeypatch) -> None:
    vac = _vacuum()
    module = sys.modules[type(vac).__module__]
    platform = MagicMock()
    monkeypatch.setattr(
        module.entity_platform, "async_get_current_platform", MagicMock(return_value=platform)
    )
    entry = MagicMock()
    entry.runtime_data = vac.coordinator
    await module.async_setup_entry(MagicMock(), entry, MagicMock())
    platform.async_register_entity_service.assert_any_call(
        "go_to_point", module.GO_TO_POINT_SCHEMA, "async_go_to_point"
    )
    platform.async_register_entity_service.assert_any_call(
        "stop_go_to_point", None, "async_stop_go_to_point"
    )


async def test_go_to_point_forwards_point_and_explore_mode() -> None:
    vac = _vacuum()
    await vac.async_go_to_point(70.0, 190.0, explore="mid")
    vac.coordinator.client.go_to_point.assert_awaited_once_with(
        70.0, 190.0, explore_mode=POINT_NAVI_EXPLORE_MID
    )


async def test_go_to_point_refused_when_the_app_does_not_offer_it() -> None:
    vac = _vacuum(supported=False)
    with pytest.raises(_HomeAssistantError, match="does not offer"):
        await vac.async_go_to_point(70.0, 190.0)
    vac.coordinator.client.go_to_point.assert_not_awaited()


async def test_go_to_point_raises_on_refusal() -> None:
    vac = _vacuum(result=CommandResult.NOT_APPLICABLE)
    with pytest.raises(_HomeAssistantError, match="go to point"):
        await vac.async_go_to_point(70.0, 190.0)


async def test_go_to_point_reports_invalid_points() -> None:
    vac = _vacuum()
    vac.coordinator.client.go_to_point.side_effect = ValueError("Point lies outside the active map")
    with pytest.raises(_HomeAssistantError, match="outside"):
        await vac.async_go_to_point(-5.0, 190.0)


async def test_stop_go_to_point() -> None:
    vac = _vacuum()
    await vac.async_stop_go_to_point()
    vac.coordinator.client.stop_point_navigation.assert_awaited_once()


async def test_go_to_point_wraps_robot_errors() -> None:
    vac = _vacuum()
    # The entity catches the embedded client's error class.
    error = sys.modules[type(vac).__module__].NarwalCommandError
    vac.coordinator.client.supports_point_navigation.side_effect = error("timeout")
    with pytest.raises(_HomeAssistantError, match="feature list"):
        await vac.async_go_to_point(70.0, 190.0)


def test_trip_shows_as_going_to_point_and_idle() -> None:
    """Status 21 is a trip, not a clean: idle activity, going_to_point task."""
    from narwal_client.const import WorkingStatus

    state = NarwalState(working_status=WorkingStatus.TELECONTROL)
    vac = _make_vacuum(state)
    module = sys.modules[type(vac).__module__]
    assert module._task_status(state) == "going_to_point"
    assert vac.activity == module.VacuumActivity.IDLE
