"""The dock's link to the robot device: via_device_id where HA has it, via_device otherwise (#192)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import tests.ha_stubs

tests.ha_stubs.install()

from custom_components.narwal import entity as entity_module  # noqa: E402
from custom_components.narwal.entity import narwal_dock_device_info  # noqa: E402


def _coordinator() -> SimpleNamespace:
    return SimpleNamespace(
        hass=MagicMock(),
        config_entry=SimpleNamespace(
            entry_id="entry-1",
            title="Flow",
            data={"device_id": "dev1", "product_key": "k"},
        ),
        client=SimpleNamespace(state=SimpleNamespace(firmware_version="v1")),
    )


def test_links_by_registry_id_when_home_assistant_has_the_helper(monkeypatch) -> None:
    helper = MagicMock(return_value="robot-registry-id")
    monkeypatch.setattr(
        entity_module.dr, "async_get_device_id_by_identifier", helper, raising=False
    )
    info = narwal_dock_device_info(_coordinator())
    assert info["via_device_id"] == "robot-registry-id"
    assert "via_device" not in info
    helper.assert_called_once()
    assert helper.call_args.args[1] == ("narwal", "dev1")
    assert helper.call_args.kwargs == {"config_entry_id": "entry-1"}


def test_falls_back_to_the_identifier_on_older_home_assistant(monkeypatch) -> None:
    monkeypatch.delattr(
        entity_module.dr, "async_get_device_id_by_identifier", raising=False
    )
    info = narwal_dock_device_info(_coordinator())
    assert info["via_device"] == ("narwal", "dev1")
    assert "via_device_id" not in info


def test_falls_back_when_the_robot_device_is_not_registered_yet(monkeypatch) -> None:
    monkeypatch.setattr(
        entity_module.dr,
        "async_get_device_id_by_identifier",
        MagicMock(side_effect=ValueError("no device")),
        raising=False,
    )
    info = narwal_dock_device_info(_coordinator())
    assert info["via_device"] == ("narwal", "dev1")
    assert "via_device_id" not in info
