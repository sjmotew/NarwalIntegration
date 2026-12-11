"""Base entity for Narwal vacuum integration."""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, configured_model_name
from .coordinator import NarwalCoordinator


def narwal_robot_device_info(coordinator: NarwalCoordinator) -> DeviceInfo:
    """Return device info for the robot vacuum."""
    device_id = coordinator.config_entry.data["device_id"]
    return DeviceInfo(
        identifiers={(DOMAIN, device_id)},
        manufacturer=MANUFACTURER,
        model=configured_model_name(coordinator.config_entry.data),
        sw_version=coordinator.client.state.firmware_version or None,
        name=coordinator.config_entry.title,
    )


def narwal_dock_device_info(coordinator: NarwalCoordinator) -> DeviceInfo:
    """Return device info for the robot dock/base station."""
    device_id = coordinator.config_entry.data["device_id"]
    return DeviceInfo(
        identifiers={(DOMAIN, f"{device_id}_dock")},
        manufacturer=MANUFACTURER,
        model=f"{configured_model_name(coordinator.config_entry.data)} Dock",
        sw_version=coordinator.client.state.firmware_version or None,
        translation_key="dock",
        translation_placeholders={"name": coordinator.config_entry.title},
        via_device=(DOMAIN, device_id),
    )


class NarwalEntity(CoordinatorEntity[NarwalCoordinator]):
    """Base class for Narwal entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: NarwalCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_device_info = narwal_robot_device_info(coordinator)

    @property
    def available(self) -> bool:
        """Return True if the entity is available."""
        return self.coordinator.last_update_success


class NarwalDockEntity(NarwalEntity):
    """Base class for Narwal dock/base-station entities."""

    def __init__(self, coordinator: NarwalCoordinator) -> None:
        """Initialize the dock entity."""
        super().__init__(coordinator)
        self._attr_device_info = narwal_dock_device_info(coordinator)


class NarwalRobotSettingEntity(NarwalEntity):
    """An app setting read with config/get and written with config/set.

    Mapped on a Narwal Flow (AX12) only, so disabled by default.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: NarwalCoordinator, setting: str) -> None:
        """Initialize the setting entity."""
        super().__init__(coordinator)
        self.setting = setting
        self._attr_translation_key = setting
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_setting_{setting}"

    @property
    def available(self) -> bool:
        """Available once the robot has answered config/get with this setting."""
        return super().available and self.setting in self.coordinator.robot_settings

    @property
    def setting_value(self) -> Any:
        """The decoded value, e.g. ``on`` or ``smart``."""
        return self.coordinator.robot_settings.get(self.setting)
