"""When the dock's drying tasks finish, as timestamps.

Dust-bin and dock-bag drying report elapsed and target seconds in
``status/working_status``; the client keeps them as dock task timers. The automatic
mop drying after a mopping clean does not appear there on a Flow 2, so its end is
asked from the robot with ``supply/get_dry_mop_remain_time``, as the app does.

As in the app, that read is only sent while the robot itself reports mop drying
(``RobotTaskStatus.washAndDryStatus`` = DRY, base status 3.12 = 4, which the client
exposes as ``is_drying_mop``). The docked Flow 2 answers then without a wake burst.
An idle docked robot and a model that never reports mop drying are never asked,
so no model list is needed and the read cannot keep an idle robot awake.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .coordinator import NarwalCoordinator
from .entity import NarwalDockEntity
from .narwal_client import NarwalCommandError, NarwalConnectionError
from .narwal_client.models import DOCK_TASK_DRY_DOCK_BAG, DOCK_TASK_DRY_DUST_BIN

_LOGGER = logging.getLogger(__name__)

# While the robot reports mop drying, ask every few minutes; close enough for an end.
MOP_DRYING_SCAN_INTERVAL = timedelta(minutes=3)


def _end_time(remaining: int | None, previous: datetime | None) -> datetime | None:
    """Return ``now + remaining`` to the minute, keeping a stable value.

    The end time is only moved when it drifts by more than a minute, so the
    state does not change on every update while the countdown runs.
    """
    if not remaining or remaining <= 0:
        return None
    end = (dt_util.utcnow() + timedelta(seconds=remaining)).replace(second=0, microsecond=0)
    if previous is not None and abs((end - previous).total_seconds()) <= 60:
        return previous
    return end


class NarwalDockTimerEndSensor(NarwalDockEntity, SensorEntity):
    """End of a dock drying task that reports its own timer."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: NarwalCoordinator, task: str, icon: str) -> None:
        super().__init__(coordinator)
        self._task = task
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_{task}_end"
        self._attr_translation_key = f"{task}_end"
        self._attr_icon = icon
        self._end: datetime | None = None
        self._unsub_expiry = None

    def _handle_coordinator_update(self) -> None:
        """Work out the end time once per update, then write the state."""
        state = self.coordinator.data
        timer = state.dock_task_timer(self._task) if state is not None else None
        if timer is not None:
            # ``remaining`` is the countdown of the last packet; take off the time
            # since it arrived, or the end moves later whenever packets pause.
            age = max(0.0, time.monotonic() - timer.observed_at)
            self._end = _end_time(max(0, int(timer.remaining - age)), self._end)
        elif state is not None and (
            state.has_recent_dock_drying_status
            or self._task not in state.dock_drying_tasks
        ):
            # Fresh timer fields without this task, or the task was cleared
            # (an accepted stop): it has ended.
            self._end = None
        # Otherwise only the timer's freshness lapsed between dock packets; keep
        # the last end instead of flapping to unknown until the next packet.
        self._schedule_expiry()
        super()._handle_coordinator_update()

    def _schedule_expiry(self) -> None:
        if self._unsub_expiry is not None:
            self._unsub_expiry()
            self._unsub_expiry = None
        if self._end is None or self.hass is None:
            return
        delay = (self._end - dt_util.utcnow()).total_seconds()
        if delay > 0:
            self._unsub_expiry = async_call_later(self.hass, delay + 1, self._expire)

    def _expire(self, _now: datetime) -> None:
        self._unsub_expiry = None
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub_expiry is not None:
            self._unsub_expiry()
            self._unsub_expiry = None
        await super().async_will_remove_from_hass()

    @property
    def native_value(self) -> datetime | None:
        if self._end is not None and self._end <= dt_util.utcnow():
            return None
        return self._end


class NarwalMopDryingEndSensor(NarwalDockEntity, SensorEntity):
    """End of the mop drying, asked from the robot every few minutes."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "dry_mop_end"
    _attr_icon = "mdi:fan-clock"

    def __init__(self, coordinator: NarwalCoordinator) -> None:
        super().__init__(coordinator)
        device_id = coordinator.config_entry.data["device_id"]
        self._attr_unique_id = f"{device_id}_dry_mop_end"
        self._end: datetime | None = None

    @property
    def should_poll(self) -> bool:
        """Poll: the mop drying is not pushed. CoordinatorEntity returns False."""
        return True

    @property
    def native_value(self) -> datetime | None:
        if self._end is not None and self._end <= dt_util.utcnow():
            return None
        return self._end

    def _handle_coordinator_update(self) -> None:
        """Drop the end time as soon as the robot no longer reports mop drying."""
        state = self.coordinator.data
        if state is not None and not state.is_drying_mop:
            self._end = None
        super()._handle_coordinator_update()

    def _should_read(self) -> bool:
        """Ask only while the robot reports mop drying, as the app does."""
        state = self.coordinator.data
        return (
            state is not None
            and state.is_drying_mop
            and self.coordinator.client.connected
        )

    async def async_update(self) -> None:
        if not self._should_read():
            return
        try:
            remaining = await self.coordinator.client.get_dry_mop_remain_time()
        except (NarwalCommandError, NarwalConnectionError, TimeoutError) as err:
            _LOGGER.debug("Mop drying time could not be read: %s", err)
            return
        if remaining is None:
            return
        self._end = _end_time(remaining, self._end)
        self.async_write_ha_state()


def drying_sensors(coordinator: NarwalCoordinator) -> list[SensorEntity]:
    """Return the three drying end-time sensors."""
    return [
        NarwalMopDryingEndSensor(coordinator),
        NarwalDockTimerEndSensor(coordinator, DOCK_TASK_DRY_DUST_BIN, "mdi:delete-clock"),
        NarwalDockTimerEndSensor(coordinator, DOCK_TASK_DRY_DOCK_BAG, "mdi:shield-sun-outline"),
    ]
