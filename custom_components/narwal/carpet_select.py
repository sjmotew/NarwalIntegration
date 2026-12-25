"""Select entity for the robot-wide carpet behaviour (``config/set`` field 15)."""

from __future__ import annotations

import asyncio
import logging
import time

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

# Startup read: the robot may be asleep when HA starts, so wake it and retry.
READ_RETRY_DELAYS = (0.0, 5.0, 20.0)
# Re-read on coordinator updates so a change made in the app shows up. Only
# while the robot is awake anyway; the periodic re-read never wakes it.
REFRESH_INTERVAL = 600.0


class NarwalCarpetHandlingSelect(NarwalEntity, SelectEntity):
    """How the robot treats carpets on every clean.

    The robot keeps this in its own settings; the entity reads it when it is added
    (waking the robot, with retries), after each change, and again on coordinator
    updates while the robot is awake, at most every ``REFRESH_INTERVAL`` seconds.
    A per-carpet option in the Narwal app wins over it only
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
        self._last_read: float | None = None  # monotonic time of the last good read
        self._reading = False

    async def async_added_to_hass(self) -> None:
        """Read the current option once the entity exists."""
        await super().async_added_to_hass()
        self.hass.async_create_task(self._async_read_option(wake=True))

    def _handle_coordinator_update(self) -> None:
        """Re-read now and then so changes made in the Narwal app show up."""
        super()._handle_coordinator_update()
        if (
            not self._reading
            and self.coordinator.client.robot_awake
            and (
                self._last_read is None
                or time.monotonic() - self._last_read >= REFRESH_INTERVAL
            )
        ):
            self.hass.async_create_task(self._async_read_option())

    async def _async_read_option(self, wake: bool = False) -> None:
        """Read the option; with ``wake`` wake the robot and retry on failure."""
        if self._reading:
            return
        self._reading = True
        try:
            delays = READ_RETRY_DELAYS if wake else (0.0,)
            client = self.coordinator.client
            for attempt, delay in enumerate(delays):
                if delay:
                    await asyncio.sleep(delay)
                try:
                    if wake and not client.robot_awake:
                        await client.wake(timeout=10.0)
                    option = await client.get_carpet_clean_option()
                except (NarwalCommandError, NarwalConnectionError, TimeoutError) as err:
                    _LOGGER.debug(
                        "Carpet option could not be read (attempt %s): %s",
                        attempt + 1,
                        err,
                    )
                    continue
                self._last_read = time.monotonic()
                self._attr_current_option = CARPET_OPTION_NAMES.get(option)  # type: ignore[arg-type]
                self.async_write_ha_state()
                return
        finally:
            self._reading = False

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
