"""App setting entities through real Home Assistant: read, write, confirm."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.narwal.const import DOMAIN
from custom_components.narwal.narwal_client.const import CommandResult
from custom_components.narwal.narwal_client.models import CommandResponse
from custom_components.narwal.robot_settings import SELECT_SETTINGS, SWITCH_SETTINGS

from .conftest import DEVICE_ID


def _robot(config: dict, apply: bool = True) -> AsyncMock:
    """A robot that answers config/get with ``config`` and applies child lock."""

    async def send_command(topic, payload=b"", timeout=None):
        if topic == "config/get":
            return CommandResponse(
                result_code=CommandResult.SUCCESS, data={"1": 1, "2": dict(config)}
            )
        if topic == "config/set":
            if apply and payload == bytes.fromhex("4001"):
                config["7"] = 1
            elif apply and payload == bytes.fromhex("4000"):
                config.pop("7", None)
            return CommandResponse(result_code=CommandResult.SUCCESS, data={"1": 1})
        return CommandResponse(result_code=CommandResult.SUCCESS, data={})

    return AsyncMock(side_effect=send_command)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    registry = er.async_get(hass)
    entry.add_to_hass(hass)
    for setting in ("child_lock",):
        registry.async_get_or_create(
            "switch", DOMAIN, f"{DEVICE_ID}_setting_{setting}",
            config_entry=entry, suggested_object_id=f"narwal_flow_{setting}",
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_settings_entities_are_disabled_by_default(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot: dict
) -> None:
    with patch(
        "custom_components.narwal.coordinator.NarwalClient.send_command",
        new=_robot({"1": 100}),
    ):
        flow_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(flow_entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)
    for platform, settings in (("switch", SWITCH_SETTINGS), ("select", SELECT_SETTINGS)):
        for setting in settings:
            entity_id = registry.async_get_entity_id(
                platform, DOMAIN, f"{DEVICE_ID}_setting_{setting}"
            )
            assert entity_id is not None, setting
            assert registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_child_lock_switch_writes_and_confirms(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot: dict
) -> None:
    config: dict = {"1": 100}
    robot = _robot(config)
    with (
        patch("custom_components.narwal.coordinator.NarwalClient.send_command", new=robot),
        patch("custom_components.narwal.coordinator.NarwalClient.wake", new=AsyncMock()),
        patch("custom_components.narwal.coordinator.SETTING_READ_BACK_DELAY", 0),
    ):
        await _setup(hass, flow_entry)
        entity_id = "switch.narwal_flow_child_lock"
        assert hass.states.get(entity_id).state == "off"
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity_id}, blocking=True
        )
        assert config["7"] == 1
        assert hass.states.get(entity_id).state == "on"
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
        assert "7" not in config
        assert hass.states.get(entity_id).state == "off"


async def test_ignored_write_raises(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot: dict
) -> None:
    """config/set answered 1 but nothing changed: the read-back catches it."""
    with (
        patch(
            "custom_components.narwal.coordinator.NarwalClient.send_command",
            new=_robot({"1": 100}, apply=False),
        ),
        patch("custom_components.narwal.coordinator.NarwalClient.wake", new=AsyncMock()),
        patch("custom_components.narwal.coordinator.SETTING_READ_BACK_DELAY", 0),
    ):
        await _setup(hass, flow_entry)
        with pytest.raises(HomeAssistantError, match="did not apply"):
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": "switch.narwal_flow_child_lock"},
                blocking=True,
            )
