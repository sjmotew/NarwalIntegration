"""Select entity for the robot-wide carpet behaviour (``config/set`` field 15)."""

from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .coordinator import NarwalCoordinator
from .entity import NarwalEntity
from .narwal_client import NarwalCommandError, NarwalConnectionError
from .narwal_client.const import CommandResult
from .narwal_client.map_edit import CarpetCleanOption

_LOGGER = logging.getLogger(__name__)

CARPET_OPTIONS: dict[str, CarpetCleanOption] = {
    "cross": CarpetCleanOption.ACROSS,  # lift the mop, cross without cleaning
    "clean": CarpetCleanOption.PRESSURE,
    "ignore": CarpetCleanOption.IGNORE,
    "avoid": CarpetCleanOption.AVOID,
}
CARPET_OPTION_NAMES = {value: key for key, value in CARPET_OPTIONS.items()}


class NarwalCarpetHandlingSelect(NarwalEntity, SelectEntity):
    """How the robot treats carpets on every clean.

    The robot keeps this in its own settings; the entity reads it once it is added
    and after each change. A per-carpet option in the Narwal app wins over it only
    while "custom per carpet" is switched on there.
    """

    _attr_translation_key = "carpet_handling"
    _attr_icon = "mdi:rug"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(CARPET_OPTIONS)

    def __init__(self, coordinator: NarwalCoordinator) -> None:
        """Initialize the carpet select."""
        super().__init__(coordinator)
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_carpet_handling"
        self._attr_current_option = None

    async def async_added_to_hass(self) -> None:
        """Read the current option once the entity exists."""
        await super().async_added_to_hass()
        self.hass.async_create_task(self._async_read_option())

    async def _async_read_option(self) -> None:
        try:
            option = await self.coordinator.client.get_carpet_clean_option()
        except (NarwalCommandError, NarwalConnectionError, TimeoutError) as err:
            _LOGGER.debug("Carpet option could not be read: %s", err)
            return
        self._attr_current_option = CARPET_OPTION_NAMES.get(option)  # type: ignore[arg-type]
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        """Write the option to the robot and read it back."""
        if option not in CARPET_OPTIONS:
            raise HomeAssistantError(f"Unknown carpet option: {option}")
        client = self.coordinator.client
        if not client.robot_awake:
            await client.wake(timeout=10.0)
        response = await client.set_carpet_clean_option(CARPET_OPTIONS[option])
        if not response.accepted:
            try:
                result_name = CommandResult(response.result_code).name
            except ValueError:
                result_name = f"UNKNOWN({response.result_code})"
            raise HomeAssistantError(f"Narwal carpet option was refused: {result_name}")
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._async_read_option()
