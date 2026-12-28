"""Vacuum entity for Narwal robot vacuum."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import voluptuous as vol
from homeassistant.components.vacuum import (
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.exceptions import HomeAssistantError

try:
    from homeassistant.components.vacuum import Segment
except ImportError:
    Segment = None  # HA < 2026.3 — room cleaning unavailable
from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity

from . import NarwalConfigEntry
from .const import (
    SERVICE_GET_TOPIC_RESPONSE,
    SERVICE_GO_TO_POINT,
    SERVICE_STOP_GO_TO_POINT,
    UNVERSIONED_FAN_SPEED_MAP,
    fan_speed_label_map_for,
    fan_speed_list_for,
    fan_speed_map_for,
    live_fan_speed_list_for,
    normalize_fan_level_for_model,
)
from .coordinator import (
    ACTIVE_MAP_FETCH_ERRORS,
    NarwalCoordinator,
    can_edit_pending_clean_settings,
    can_locate_robot,
    can_pause_cleaning,
    can_prepare_clean_start,
    can_resume_cleaning,
    can_return_home,
    can_start_cleaning,
    can_stop_cleaning,
    clean_setting_applies_to_mode,
    is_live_clean_setting_available,
)
from .dock_tasks import ROBOT_RETURN_COMPATIBLE_DOCK_TASKS, is_clean_session_context
from .entity import NarwalEntity
from .narwal_client import (
    CommandResponse,
    CommandResult,
    FanLevel,
    NarwalCommandError,
    NarwalConnectionError,
    WorkingStatus,
)
from .narwal_client.const import (
    ACTIVE_CLEANING_STATUSES,
    COMMAND_RESPONSE_TIMEOUT,
    POINT_NAVI_EXPLORE_HIGH,
    POINT_NAVI_EXPLORE_LOW,
    POINT_NAVI_EXPLORE_MID,
    TOPIC_CMD_ACTIVE_ROBOT,
    TOPIC_CMD_AMBIENT_LIGHT_CTRL,
    TOPIC_CMD_CANCEL,
    TOPIC_CMD_CLEAN_TASK,
    TOPIC_CMD_DRY_DUST_BAG,
    TOPIC_CMD_DRY_MOP,
    TOPIC_CMD_DRY_STATION_BAG,
    TOPIC_CMD_DUST_GATHERING,
    TOPIC_CMD_EASY_CLEAN,
    TOPIC_CMD_FORCE_END,
    TOPIC_CMD_GET_CURRENT_TASK,
    TOPIC_CMD_NOTIFY_APP_EVENT,
    TOPIC_CMD_PAUSE,
    TOPIC_CMD_PLAN_START,
    TOPIC_CMD_POINT_NAVI,
    TOPIC_CMD_RECALL,
    TOPIC_CMD_RESUME,
    TOPIC_CMD_SET_FAN_LEVEL,
    TOPIC_CMD_SET_MOP_HUMIDITY,
    TOPIC_CMD_WASH_MOP,
    TOPIC_CMD_WASH_MOP_BY_ROBOT_STATUS,
    UNACKNOWLEDGED_TOPICS,
    fan_level_for_live_command,
)

_LOGGER = logging.getLogger(__name__)

#: Seconds before an unanswered saved-map list is asked for again.
SAVED_MAPS_RETRY_INTERVAL = 300.0
#: Seconds an "another floor" answer holds; the mapped map may be deleted later.
SAVED_MAPS_RECHECK_INTERVAL = 3600.0

_RAW_TOPIC = re.compile(r"[a-z0-9_]+(?:/[a-z0-9_]+)*")
_SEND_COMMAND_PARAMS = frozenset({"payload_hex", "timeout"})
_RAW_TIMEOUT_MIN = 1.0
# The longest timeout the client gives its own requests (map/get_map,
# consumable/get_consumable_info, map/get_all_reduced_maps and the developer
# image reads use 15 s), so a raw request to one of those can wait as long.
_RAW_TIMEOUT_MAX = 15.0

# Topics the integration sends itself to change cleaning, task or dock state.
# A raw copy would skip the bookkeeping the native action does (assumed clean,
# map cache, pending settings), so entities would go stale. Each is refused
# and the error names what to use instead.
_NATIVE_TOPICS: dict[str, str] = {
    TOPIC_CMD_PLAN_START: "vacuum.start or narwal.clean_rooms",
    TOPIC_CMD_CLEAN_TASK: "vacuum.start or narwal.clean_rooms",
    TOPIC_CMD_EASY_CLEAN: "vacuum.start or narwal.clean_rooms",
    TOPIC_CMD_PAUSE: "vacuum.pause",
    TOPIC_CMD_RESUME: "vacuum.start",
    TOPIC_CMD_FORCE_END: "vacuum.stop, or turn off the dock task switch",
    TOPIC_CMD_CANCEL: "vacuum.stop",
    TOPIC_CMD_RECALL: "vacuum.return_to_base",
    TOPIC_CMD_WASH_MOP: "the Wash mop switch",
    TOPIC_CMD_WASH_MOP_BY_ROBOT_STATUS: "the Wash mop switch",
    TOPIC_CMD_DRY_MOP: "the Dry mop switch",
    TOPIC_CMD_DRY_DUST_BAG: "the Dry and disinfect dust bin switch",
    TOPIC_CMD_DRY_STATION_BAG: "the Dry and disinfect dock bag switch",
    TOPIC_CMD_DUST_GATHERING: "the Empty dustbin switch",
    TOPIC_CMD_SET_FAN_LEVEL: "vacuum.set_fan_speed",
    TOPIC_CMD_SET_MOP_HUMIDITY: "the Mopping humidity select",
    TOPIC_CMD_AMBIENT_LIGHT_CTRL: "the Dock light entity",
    TOPIC_CMD_POINT_NAVI: "narwal.go_to_point",
}
# The integration's wake burst and topic subscription. A raw copy can end the
# subscription without the client knowing, so status updates stop (#73).
_SESSION_TOPICS = frozenset({TOPIC_CMD_ACTIVE_ROBOT, TOPIC_CMD_NOTIFY_APP_EVENT})
# Any other clean/ or task/ topic is refused too, except these known reads
# through narwal.get_topic_response. vacuum.send_command gets none.
_NATIVE_TOPIC_PREFIXES = ("clean/", "task/")
_RAW_READ_ALLOWED_TOPICS = frozenset({TOPIC_CMD_GET_CURRENT_TASK})

ATTR_TOPIC = "topic"
ATTR_PAYLOAD_HEX = "payload_hex"
ATTR_TIMEOUT = "timeout"

# Types only; _parse_raw_request does the real checks for both actions, so
# vacuum.send_command and narwal.get_topic_response reject the same input.
GO_TO_POINT_EXPLORE_OPTIONS = {
    "low": POINT_NAVI_EXPLORE_LOW,
    "mid": POINT_NAVI_EXPLORE_MID,
    "high": POINT_NAVI_EXPLORE_HIGH,
}

GO_TO_POINT_SCHEMA = {
    vol.Required("x"): vol.Any(int, float),
    vol.Required("y"): vol.Any(int, float),
    vol.Optional("explore", default="high"): vol.In(list(GO_TO_POINT_EXPLORE_OPTIONS)),
}

GET_TOPIC_RESPONSE_SCHEMA = {
    vol.Required(ATTR_TOPIC): cv.string,
    vol.Optional(ATTR_PAYLOAD_HEX): cv.string,
    vol.Optional(ATTR_TIMEOUT): vol.Any(int, float),
}


@dataclass(frozen=True)
class FanSettingRestoreData(ExtraStoredData):
    """Persist pending suction by its stable robot value."""

    value: int
    version: int = 1
    #: The rooms of the saved area mapping and the maps that have shown them.
    mapped_segments: frozenset[tuple[str, str]] = frozenset()
    mapped_map_ids: frozenset[int] = frozenset()

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        data: dict[str, Any] = {"version": self.version, "value": self.value}
        if self.mapped_map_ids:
            data["mapped_segments"] = sorted(map(list, self.mapped_segments))
            data["mapped_map_ids"] = sorted(self.mapped_map_ids)
        return data


def _restored_mapping(
    data: dict[str, Any],
) -> tuple[frozenset[tuple[str, str]], frozenset[int]]:
    """Return the stored mapping rooms and map ids, or nothing if malformed."""
    try:
        segments = frozenset(
            (str(room_id), str(name)) for room_id, name in data["mapped_segments"]
        )
        map_ids = frozenset(int(map_id) for map_id in data["mapped_map_ids"])
    except (KeyError, TypeError, ValueError):
        return frozenset(), frozenset()
    return segments, map_ids


WORKING_STATUS_TO_ACTIVITY: dict[WorkingStatus, VacuumActivity] = {
    WorkingStatus.DOCKED: VacuumActivity.DOCKED,
    WorkingStatus.CHARGED: VacuumActivity.DOCKED,
    WorkingStatus.DOCKED_V2: VacuumActivity.DOCKED,
    WorkingStatus.STANDBY: VacuumActivity.IDLE,
    WorkingStatus.CLEANING_V2: VacuumActivity.CLEANING,
    WorkingStatus.CLEANING: VacuumActivity.CLEANING,
    WorkingStatus.CLEANING_ALT: VacuumActivity.CLEANING,
    WorkingStatus.CUSTOM_CLEANING: VacuumActivity.CLEANING,
    # Mapping/exploration is active robot work.
    WorkingStatus.REMAPPING: VacuumActivity.CLEANING,
    WorkingStatus.TASK_COMPLETED: VacuumActivity.RETURNING,
    WorkingStatus.ERROR: VacuumActivity.ERROR,
    # Going to a point is neither cleaning nor returning; HA has no "moving".
    WorkingStatus.TELECONTROL: VacuumActivity.IDLE,
}
def _result_name(result_code: int | CommandResult) -> str:
    """Return a readable Narwal command result name."""
    if result_code == 0:
        return "ACCEPTED"
    try:
        return CommandResult(result_code).name
    except ValueError:
        return f"UNKNOWN({result_code})"


def _raise_if_command_failed(response: Any, action: str) -> None:
    """Raise a Home Assistant service error for rejected robot commands."""
    if response.accepted:
        return
    raise HomeAssistantError(
        f"Narwal {action} failed: {_result_name(response.result_code)}"
    )


def _task_status(state: Any) -> str:
    """Return a compact active-task status for dashboards and automations."""
    is_cleaning_state = (
        state.working_status in ACTIVE_CLEANING_STATUSES
        or state.has_assumed_robot_clean
        or state.has_recent_active_working_status
        or state.has_paused_clean_task_context
    )
    if state.working_status == WorkingStatus.ERROR or getattr(state, "has_error", False):
        return "error"
    if state.is_paused and is_cleaning_state:
        return "paused"
    if state.working_status == WorkingStatus.REMAPPING:
        return "remapping"
    if state.is_returning or (
        state.working_status == WorkingStatus.TASK_COMPLETED
        and not state.has_current_dock_presence_signal
    ):
        return "returning"
    if state.is_cleaning or state.has_assumed_robot_clean:
        return "cleaning"
    if state.working_status == WorkingStatus.TELECONTROL:
        return "going_to_point"
    if state.is_station_active:
        return "station_active"
    if state.is_docked:
        return "docked"
    if state.working_status == WorkingStatus.STANDBY:
        return "idle"
    return "unknown"


def _is_dock_side(state: Any) -> bool:
    """Return true when robot telemetry says it is physically dock-side."""
    return state.is_docked


def _has_active_cleaning_metrics(state: Any) -> bool:
    """Return true while live clean-progress details are current."""
    return (
        state.is_cleaning
        or state.has_assumed_robot_clean
        or state.has_recent_active_working_status
        or state.has_paused_clean_task_context
    )


def _has_dock_stop_context(state: Any) -> bool:
    """Return true when dock-side work must be considered before generic stop."""
    return (
        state.is_station_active
        or state.has_unmapped_active_dock_task
        or bool(state.active_dock_task_keys)
    )


def _can_stop_vacuum(state: Any) -> bool:
    """Return true when the aggregate vacuum stop command is safe to expose."""
    compatible_metric_clean = (
        state.has_recent_active_working_status
        and not state.has_unmapped_active_dock_task
        and set(state.active_dock_task_keys)
        <= ROBOT_RETURN_COMPATIBLE_DOCK_TASKS
    )
    if (
        _has_dock_stop_context(state)
        and not _has_live_robot_stop_context(state)
        and not compatible_metric_clean
    ):
        return False
    return can_stop_cleaning(state)


def _can_accept_return_home(state: Any) -> bool:
    """Return true when return-home can act or is an idle dock no-op."""
    return can_return_home(state) or (
        state.is_docked
        and not _has_dock_stop_context(state)
        and not _has_live_robot_stop_context(state)
    )


def _has_live_robot_stop_context(state: Any) -> bool:
    """Return true when robot telemetry identifies live stoppable work."""
    return (
        state.working_status in ACTIVE_CLEANING_STATUSES
        or state.working_status == WorkingStatus.REMAPPING
        or state.has_assumed_robot_clean
        or state.has_paused_clean_task_context
        or state.is_returning
    )


def _status_summary(state: Any) -> str:
    """Return one concise status line for HA tile state content."""
    status = _task_status(state)
    if status in {"error", "paused", "remapping", "returning"}:
        return status.replace("_", " ").title()
    active_cleaning_metrics = _has_active_cleaning_metrics(state)
    parts: list[str] = []

    if active_cleaning_metrics and state.current_room_name:
        parts.append(state.current_room_name)
    if active_cleaning_metrics and state.task_progress_percent is not None:
        parts.append(f"{state.task_progress_percent}%")
    if parts:
        return " - ".join(parts)

    return status.replace("_", " ").title()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NarwalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Narwal vacuum entity."""
    coordinator = entry.runtime_data
    async_add_entities([NarwalVacuum(coordinator)])

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_GET_TOPIC_RESPONSE,
        GET_TOPIC_RESPONSE_SCHEMA,
        "async_get_topic_response",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        SERVICE_GO_TO_POINT,
        GO_TO_POINT_SCHEMA,
        "async_go_to_point",
    )
    platform.async_register_entity_service(
        SERVICE_STOP_GO_TO_POINT,
        None,
        "async_stop_go_to_point",
    )


class NarwalVacuum(NarwalEntity, RestoreEntity, StateVacuumEntity):
    """Representation of a Narwal robot vacuum."""

    _attr_translation_key = "vacuum"

    # Which maps the area mapping belongs to; see _check_segment_changes.
    _mapped_segments: frozenset[tuple[str, str]] = frozenset()
    _mapped_map_ids: frozenset[int] = frozenset()
    # The mismatch the saved-map list was last asked about.
    _saved_maps_key: tuple | None = None
    _saved_maps_retry_at: float = 0.0
    _saved_maps_task: asyncio.Task[None] | None = None

    def __init__(self, coordinator: NarwalCoordinator) -> None:
        """Initialize the vacuum entity."""
        super().__init__(coordinator)
        self._attr_unique_id = coordinator.config_entry.data["device_id"]
        self._last_reported_segment_signature = None

    async def async_added_to_hass(self) -> None:
        """Restore the pending fan speed into clean_settings (persists across restarts)."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        extra = await self.async_get_last_extra_data()
        if extra is not None:
            data = extra.as_dict()
            self._mapped_segments, self._mapped_map_ids = _restored_mapping(data)
            raw_value = data.get("value")
            values = {int(value): value for value in FanLevel}
            if (
                data.get("version") == 1
                and isinstance(raw_value, int)
                and not isinstance(raw_value, bool)
                and raw_value in values
            ):
                self.coordinator.clean_settings.fan = normalize_fan_level_for_model(
                    self.coordinator.config_entry.data,
                    values[raw_value],
                )
                return
        if last is None or "fan_speed" not in last.attributes:
            return
        fan = last.attributes.get("fan_speed")
        if fan is None:
            self.coordinator.clean_settings.fan = FanLevel.UNSPECIFIED
            return
        if fan in UNVERSIONED_FAN_SPEED_MAP:
            self.coordinator.clean_settings.fan = normalize_fan_level_for_model(
                self.coordinator.config_entry.data,
                UNVERSIONED_FAN_SPEED_MAP[fan],
            )

    @property
    def _trusts_state(self) -> bool:
        """Return True when the robot's reported state tracks what it is doing.

        Non-broadcasting models answer polls, but the fields the capability
        predicates read lag the robot badly. Measured on a Freo Z Ultra (CX7)
        on fw v01.13.11.02:

        * While the robot physically drove back to its dock, `base_status`
          field 3 stayed `{1: 19, 18: 1}` across 40s of polling — it never
          reported CLEANING or RETURNING. The Flow's sub-fields for paused
          (3.2), returning (3.7) and dock sub-state (3.10/3.12) are absent.
        * `is_docked` read True throughout, including while the robot was
          away, so `async_return_to_base` treats a recall as an idle-dock
          no-op.
        * In that state every capability predicate returned False —
          `can_start_cleaning`, `can_prepare_clean_start`, `can_return_home`,
          `_can_accept_return_home`, `can_pause_cleaning`, `_can_stop_vacuum`
          and `can_locate_robot` — so the entity advertised `STATE` alone and
          the robot could not be driven from Home Assistant at all.

        The state does eventually settle (it later read STANDBY, where several
        of those predicates return True again), so the failure is intermittent
        rather than permanent — which makes it worse to debug, not better: the
        buttons come and go.

        Throughout, the robot itself accepted the commands the predicates were
        refusing. It rejects what it genuinely cannot do, with
        NOT_APPLICABLE / CONFLICT / NOT_READY, so on these models let the robot
        arbitrate instead of a snapshot that trails it.

        This relaxes local vetoes only; the robot's capabilities are unchanged
        and fully addressable. `map/get_map` answers normally on the same CX7
        (map_id 1, rooms 1-3), and a `clean/start_clean` CleanTask naming a
        single room in vacuum-only mode was accepted and read back verbatim
        from `clean/current_clean_task/get`. Room selection and work mode work
        here exactly as on a broadcasting model.
        """
        return self.coordinator.client.supports_broadcasts

    @property
    def supported_features(self) -> VacuumEntityFeature:
        """Return currently usable native Home Assistant vacuum features."""
        features = VacuumEntityFeature.STATE
        if not self.available:
            return features
        # Raw commands are the robot's to accept or refuse, whatever the state.
        features |= VacuumEntityFeature.SEND_COMMAND
        state = self.coordinator.data
        if state is None:
            return features

        if not self._trusts_state:
            # State cannot narrow this down; advertise what the robot accepts.
            features |= (
                VacuumEntityFeature.START
                | VacuumEntityFeature.STOP
                | VacuumEntityFeature.PAUSE
                | VacuumEntityFeature.RETURN_HOME
                | VacuumEntityFeature.LOCATE
                | VacuumEntityFeature.FAN_SPEED
            )
            if (
                Segment is not None
                and getattr(self.coordinator, "_room_profile_store_loaded", True)
                and self._known_room_ids(state)
            ):
                features |= VacuumEntityFeature.CLEAN_AREA
            return features

        if can_resume_cleaning(state) or self._can_start_selected_rooms(state):
            features |= VacuumEntityFeature.START
        if _can_stop_vacuum(state):
            features |= VacuumEntityFeature.STOP
        if can_pause_cleaning(state):
            features |= VacuumEntityFeature.PAUSE
        if _can_accept_return_home(state):
            features |= VacuumEntityFeature.RETURN_HOME
        if can_locate_robot(state):
            features |= VacuumEntityFeature.LOCATE
        if self._fan_speed_available(state):
            features |= VacuumEntityFeature.FAN_SPEED
        if (
            Segment is not None
            and can_prepare_clean_start(state)
            and getattr(self.coordinator, "_room_profile_store_loaded", True)
        ):
            features |= VacuumEntityFeature.CLEAN_AREA
        return features

    def _can_start_selected_rooms(self, state: Any) -> bool:
        """Return True when native START can use the current room selection."""
        if not can_prepare_clean_start(state):
            return False
        if not getattr(self.coordinator, "_room_selection_store_loaded", True):
            return False
        if not getattr(self.coordinator, "_room_profile_store_loaded", True):
            return False
        room_ids = self._known_room_ids(state)
        if room_ids is None:
            # async_start can still fetch the map before dispatch.
            return True
        if not room_ids:
            return False
        selected_room_ids = self.coordinator.selected_clean_room_ids_for(room_ids)
        return bool(selected_room_ids)

    @staticmethod
    def _known_room_ids(state: Any) -> list[int] | None:
        """Return currently cached cleanable room IDs."""
        map_data = getattr(state, "map_data", None)
        if map_data is None:
            return None
        return [room.room_id for room in map_data.rooms if room.room_id > 0]

    def _fan_speed_available(self, state: Any) -> bool:
        """Return True when HA should expose the native fan speed control."""
        setup_available = (
            can_edit_pending_clean_settings(state)
            and not self.coordinator.has_selected_clean_rooms()
        )
        live_available = super().available and is_live_clean_setting_available(state)
        setup_applies = clean_setting_applies_to_mode(
            "fan",
            self.coordinator.clean_settings.work_mode,
        )
        live_applies = clean_setting_applies_to_mode(
            "fan",
            self.coordinator.clean_setting_applicability_mode(live=True),
        )
        return (setup_available and setup_applies) or (
            live_available and live_applies
        )

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Return pending suction independently of its displayed active value."""
        return FanSettingRestoreData(
            value=int(self.coordinator.clean_settings.fan),
            mapped_segments=self._mapped_segments,
            mapped_map_ids=self._mapped_map_ids,
        )

    @property
    def activity(self) -> VacuumActivity:
        """Return the current vacuum activity."""
        state = self.coordinator.data
        if state is None:
            return VacuumActivity.IDLE
        is_cleaning_state = (
            state.working_status in ACTIVE_CLEANING_STATUSES
            or state.has_assumed_robot_clean
            or state.has_recent_active_working_status
            or state.has_paused_clean_task_context
        )
        if state.working_status == WorkingStatus.ERROR or getattr(state, "has_error", False):
            return VacuumActivity.ERROR
        # is_paused (field 3.2) stays stale after docking — only trust
        # during cleaning states. Paused takes priority over returning
        # since the robot physically stops when paused mid-return.
        if state.is_paused and is_cleaning_state:
            return VacuumActivity.PAUSED
        # Check returning before cleaning — robot keeps working_status=CLEANING
        # while navigating back to dock (field 3.7=1 indicates returning)
        if state.is_returning:
            return VacuumActivity.RETURNING
        if state.is_cleaning or state.has_assumed_robot_clean:
            return VacuumActivity.CLEANING
        if _is_dock_side(state):
            return VacuumActivity.DOCKED
        activity = WORKING_STATUS_TO_ACTIVITY.get(state.working_status)
        if activity == VacuumActivity.DOCKED:
            return VacuumActivity.IDLE
        if activity is not None:
            return activity
        if (
            state.working_status == WorkingStatus.UNKNOWN
            and state.has_explicit_off_dock_signal
        ):
            # New firmware may report an unknown status while the physical
            # telemetry still proves the robot is away from its dock.
            return VacuumActivity.CLEANING
        return VacuumActivity.IDLE

    @property
    def fan_speed(self) -> str | None:
        """Return the selected fan speed.

        The robot does not broadcast the active fan level, so this reflects the
        pending value held in coordinator.clean_settings (applied at the next clean
        and, while cleaning, written live via set_fan_speed).
        """
        fan = self.coordinator.active_clean_setting("fan")
        if fan is None and is_live_clean_setting_available(self.coordinator.data):
            return None
        if fan is None:
            fan = self.coordinator.clean_settings.fan
        return fan_speed_label_map_for(self.coordinator.config_entry.data).get(fan)

    @property
    def fan_speed_list(self) -> list[str]:
        """Return options supported by the current command path."""
        options = fan_speed_list_for(self.coordinator.config_entry.data)
        state = self.coordinator.data
        if state is None or not is_live_clean_setting_available(state):
            return options
        return live_fan_speed_list_for(
            self.coordinator.config_entry.data,
            self._active_fan_level,
        )

    @property
    def _active_fan_level(self) -> FanLevel | None:
        """Return the active suction when the current task identifies it."""
        active_fan = self.coordinator.active_clean_setting("fan")
        if active_fan is not None:
            try:
                return FanLevel(active_fan)
            except (TypeError, ValueError):
                pass
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return task context for dashboard cards and automations."""
        state = self.coordinator.data
        if state is None:
            return None

        attributes: dict[str, Any] = {
            "task_status": _task_status(state),
            "status_summary": _status_summary(state),
        }
        active_cleaning_metrics = _has_active_cleaning_metrics(state)
        if active_cleaning_metrics and state.task_progress_percent is not None:
            attributes["progress"] = state.task_progress_percent
        if active_cleaning_metrics and state.current_room_name:
            attributes["current_room"] = state.current_room_name
        return attributes

    # Timeout for action commands (start/stop/return) — robot may need
    # time to load map, plan route, etc., especially after waking.
    _ACTION_TIMEOUT = 10.0

    async def _ensure_awake(self) -> None:
        """Wake the robot if it is not broadcasting.

        Sends a wake burst and waits for broadcasts. If the robot doesn't
        respond, the command is still attempted — it may work even without
        a wake confirmation (e.g., shallow sleep).
        """
        client = self.coordinator.client
        if not client.robot_awake:
            _LOGGER.debug("Robot not awake — sending wake burst")
            await client.wake(timeout=10.0)

    async def _validate_clean_start(self) -> None:
        """Refresh dock state and clear safe dock blockers before clean start."""
        if not await self.coordinator.async_prepare_clean_start():
            raise HomeAssistantError("Narwal clean cannot be started right now")

    async def async_start(self) -> None:
        """Start or resume cleaning."""
        room_ids: list[int] = []
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            if not await self.coordinator.async_refresh_action_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            state = self.coordinator.client.state
            if can_resume_cleaning(state):
                resp = await self.coordinator.client.resume(timeout=self._ACTION_TIMEOUT)
                _raise_if_command_failed(resp, "resume")
                return
            if getattr(self.coordinator, "_room_profile_store_loaded", True) is False:
                raise HomeAssistantError("Narwal room profiles are not restored yet")
            # The HA vacuum start command uses integration-owned room selections:
            # selected rooms when any are on, otherwise all rooms.
            all_room_ids = await self._all_room_ids()
            if not all_room_ids:
                raise HomeAssistantError("Narwal room map is not available")
            map_id = self.coordinator.room_settings_map_id(
                self.coordinator.client.state.map_data
            )
            if map_id is None and self.coordinator.selected_clean_rooms:
                raise HomeAssistantError("Narwal room selection is not available")
            room_ids = self.coordinator.selected_clean_room_ids_for(
                all_room_ids,
                map_id=map_id,
            )
            if not room_ids:
                raise HomeAssistantError("Narwal room selection is not available")
            settings = self.coordinator.clean_settings
            room_settings = self.coordinator.room_clean_settings_for_rooms(
                room_ids,
                map_id=map_id,
            )
            await self._validate_clean_start()
            if self._trusts_state and not can_start_cleaning(
                self.coordinator.client.state
            ):
                raise HomeAssistantError("Narwal clean cannot be started right now")
            resp = await self.coordinator.client.start_rooms(
                room_ids,
                work_mode=settings.work_mode,
                fan=settings.fan,
                water=settings.water,
                mop_strength=settings.mop_strength,
                passes=settings.passes,
                route=settings.route,
                room_settings=room_settings,
            )
            if resp.accepted:
                self.coordinator.record_accepted_clean_start(room_settings)
                self.coordinator.client.state.assume_robot_clean()
                await self.coordinator.async_clear_map_display_cache()
                self.coordinator.async_set_updated_data(self.coordinator.client.state)
        _LOGGER.info(
            "Room-aware start: code=%s, success=%s, rooms=%s",
            resp.result_code, resp.success, room_ids,
        )
        if not resp.accepted:
            _LOGGER.warning(
                "Start command was rejected: %s (code=%s)",
                _result_name(resp.result_code),
                resp.result_code,
            )
            raise HomeAssistantError(
                f"Narwal start command failed: {_result_name(resp.result_code)}"
            )
        self.async_write_ha_state()

    async def _all_room_ids(self) -> list[int]:
        """Return every room from an authoritative map refresh."""
        try:
            await self.coordinator.client.get_map()
        except Exception as err:
            raise HomeAssistantError("Narwal map could not be refreshed") from err
        state = self.coordinator.client.state
        if state and state.map_data:
            return [r.room_id for r in state.map_data.rooms if r.room_id > 0]
        return []

    async def async_stop(self, **kwargs) -> None:
        """Stop robot-side cleaning without affecting dock-only work."""
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            refreshed = await self.coordinator.async_refresh_action_status()
            if not refreshed:
                raise HomeAssistantError("Narwal status could not be refreshed")
            state = self.coordinator.client.state
            if self._trusts_state and not _can_stop_vacuum(state):
                raise HomeAssistantError("Narwal has no active robot task to stop")
            resp = await self.coordinator.client.stop()
        _LOGGER.info("Stop response: code=%s, success=%s", resp.result_code, resp.success)
        _raise_if_command_failed(resp, "stop")

    async def async_pause(self) -> None:
        """Pause cleaning."""
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            if not await self.coordinator.async_refresh_action_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            state = self.coordinator.client.state
            if self._trusts_state and not can_pause_cleaning(state):
                raise HomeAssistantError("Narwal clean cannot be paused right now")
            resp = await self.coordinator.client.pause()
        _LOGGER.info("Pause response: code=%s, success=%s", resp.result_code, resp.success)
        _raise_if_command_failed(resp, "pause")

    async def async_return_to_base(self, **kwargs) -> None:
        """Return to the dock."""
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            if not await self.coordinator.async_refresh_action_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            state = self.coordinator.client.state
            if self._trusts_state:
                if state.is_docked and _can_accept_return_home(state):
                    return
                if not can_return_home(state):
                    raise HomeAssistantError(
                        "Narwal cannot return to the dock right now"
                    )
            resp = await self.coordinator.client.return_to_base(timeout=self._ACTION_TIMEOUT)
        _LOGGER.info(
            "Return-to-base response: code=%s, success=%s",
            resp.result_code, resp.success,
        )
        if not resp.accepted:
            _LOGGER.warning(
                "Return-to-base did not succeed: %s (code=%s)",
                _result_name(resp.result_code),
                resp.result_code,
            )
        _raise_if_command_failed(resp, "return to dock")
        self.async_write_ha_state()

    async def async_locate(self, **kwargs) -> None:
        """Locate the vacuum — robot says 'Robot is here'."""
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            if not await self.coordinator.async_refresh_action_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            state = self.coordinator.client.state
            if self._trusts_state and not can_locate_robot(state):
                raise HomeAssistantError("Narwal locate cannot be used right now")
            resp = await self.coordinator.client.locate()
        _raise_if_command_failed(resp, "locate")

    async def async_send_command(
        self,
        command: str,
        params: dict[str, Any] | list[Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Write one raw command topic to the robot (``vacuum.send_command``).

        ``command`` is the short topic, e.g. ``config/set`` or ``region/set``,
        without the product key and device ID. ``params`` may hold
        ``payload_hex`` (the protobuf request body, empty by default) and
        ``timeout`` in seconds. Field 1 of the reply is the result code; a
        refused command raises. Reads go through ``narwal.get_topic_response``.
        """
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise HomeAssistantError(
                "Narwal send_command: params must be a mapping (payload_hex, timeout)"
            )
        unknown = sorted(
            str(key) for key in params if key not in _SEND_COMMAND_PARAMS
        )
        if unknown:
            raise HomeAssistantError(
                f"Narwal send_command: unknown params {', '.join(unknown)}"
            )
        topic, payload, timeout = self._parse_raw_request(
            "send_command",
            command,
            params.get(ATTR_PAYLOAD_HEX, ""),
            params.get(ATTR_TIMEOUT, COMMAND_RESPONSE_TIMEOUT),
            read=False,
        )
        resp = await self._async_send_raw("send_command", topic, payload, timeout)
        # A non-int field 1 is data, not a result code; checked first because
        # the client turns a string such as '2' into result code 2.
        field1 = (resp.data or {}).get("1")
        if field1 is not None and (
            isinstance(field1, bool) or not isinstance(field1, int)
        ):
            raise HomeAssistantError(
                f"Narwal send_command: the robot answered {topic} with data "
                f"({len(resp.raw_payload or b'')} B) rather than a result code. "
                "The command was sent and should not be sent again; "
                "narwal.get_topic_response is the action for reading a topic"
            )
        _raise_if_command_failed(resp, f"command {topic}")

    async def async_go_to_point(self, x: float, y: float, explore: str = "high") -> None:
        """Drive to a map point, like tapping the map in the app's video view.

        ``x``/``y`` are map grid units, the frame of the camera's ``rooms``
        polygons and ``vacuum_position``; the client adds the map origin.
        The app only offers this on robots that report video streaming, so
        the action does the same.
        """
        client = self.coordinator.client
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            try:
                supported = await client.supports_point_navigation()
            except (NarwalCommandError, NarwalConnectionError) as err:
                raise HomeAssistantError(
                    f"Narwal go to point: feature list unavailable: {err}"
                ) from err
            if not supported:
                raise HomeAssistantError(
                    "Narwal go to point: this robot does not offer it in the app"
                )
            if not await self.coordinator.async_refresh_action_status():
                raise HomeAssistantError("Narwal status could not be refreshed")
            try:
                resp = await client.go_to_point(
                    float(x), float(y), explore_mode=GO_TO_POINT_EXPLORE_OPTIONS[explore]
                )
            except (ValueError, NarwalCommandError, NarwalConnectionError) as err:
                raise HomeAssistantError(f"Narwal go to point: {err}") from err
        _LOGGER.info("Go-to-point response: code=%s (%s, %s)", resp.result_code, x, y)
        _raise_if_command_failed(resp, "go to point")

    async def async_stop_go_to_point(self) -> None:
        """End a go-to-point trip; the robot stops where it is."""
        async with self.coordinator.dock_action_lock:
            await self._ensure_awake()
            resp = await self.coordinator.client.stop_point_navigation()
        _raise_if_command_failed(resp, "stop go to point")

    async def async_get_topic_response(
        self,
        topic: str,
        payload_hex: str = "",
        timeout: float = COMMAND_RESPONSE_TIMEOUT,
    ) -> ServiceResponse:
        """Read one raw topic and return the robot's reply (``narwal.get_topic_response``).

        Field 1 of a read reply can be data rather than a result code, so the
        reply is never judged: a refusal comes back as its bytes (``0802`` is
        NOT_APPLICABLE) for the caller to decode.

        The action cannot tell a read from a write, so it holds the dock
        action lock while sending, like ``vacuum.send_command``.
        """
        topic, payload, timeout = self._parse_raw_request(
            "get_topic_response", topic, payload_hex, timeout, read=True
        )
        resp = await self._async_send_raw("get_topic_response", topic, payload, timeout)
        raw = resp.raw_payload or b""
        return {"response_hex": raw.hex(), "response_bytes": len(raw)}

    def _parse_raw_request(
        self,
        action: str,
        topic: Any,
        payload_hex: Any,
        timeout: Any,
        *,
        read: bool,
    ) -> tuple[str, bytes, float]:
        """Validate a raw topic request shared by both raw-command actions.

        ``read`` is true for ``narwal.get_topic_response``, which may also send
        the reads in ``_RAW_READ_ALLOWED_TOPICS`` under ``clean/`` and ``task/``.
        """
        short_topic = (topic if isinstance(topic, str) else "").strip().strip("/")
        if not _RAW_TOPIC.fullmatch(short_topic):
            raise HomeAssistantError(f"Narwal {action}: invalid topic {topic!r}")
        if short_topic in UNACKNOWLEDGED_TOPICS:
            # Responses are matched by send order; an unanswered request would
            # make the next commands time out until its slot expires (#108).
            raise HomeAssistantError(
                f"Narwal {action}: {short_topic} is never answered by the robot"
            )
        if short_topic in _NATIVE_TOPICS:
            raise HomeAssistantError(
                f"Narwal {action}: {short_topic} is sent by the integration "
                f"itself; use {_NATIVE_TOPICS[short_topic]} instead"
            )
        if short_topic in _SESSION_TOPICS:
            raise HomeAssistantError(
                f"Narwal {action}: {short_topic} keeps the integration's own "
                "connection awake and subscribed; sending it raw can stop "
                "status updates"
            )
        if short_topic.startswith(_NATIVE_TOPIC_PREFIXES) and not (
            read and short_topic in _RAW_READ_ALLOWED_TOPICS
        ):
            raise HomeAssistantError(
                f"Narwal {action}: {short_topic} is refused; clean/ and task/ "
                "topics change cleaning state, use the vacuum actions instead"
            )
        # An all-digit hex body from a template arrives as an int (native
        # template types); take it back as text. bool is an int subclass.
        if isinstance(payload_hex, int) and not isinstance(payload_hex, bool):
            payload_hex = str(payload_hex)
        if not isinstance(payload_hex, str):
            raise HomeAssistantError(
                f"Narwal {action}: payload_hex must be a quoted hex string"
            )
        try:
            payload = bytes.fromhex(payload_hex)
        except ValueError as err:
            raise HomeAssistantError(
                f"Narwal {action}: payload_hex is not valid hex"
            ) from err
        # bool is an int subclass: float(True) would pass as a 1 s timeout.
        if isinstance(timeout, bool):
            raise HomeAssistantError(f"Narwal {action}: timeout must be a number")
        try:
            seconds = float(timeout)
        except (TypeError, ValueError) as err:
            raise HomeAssistantError(
                f"Narwal {action}: timeout must be a number"
            ) from err
        # Capped: every request holds the dock action lock and the client's
        # command lock while it waits, so a topic the robot ignores delays
        # other commands for up to this long. After a timeout the request
        # keeps its reply place for LATE_RESPONSE_GRACE more, so a reply in
        # that window is dropped and the next command can time out too.
        if not _RAW_TIMEOUT_MIN <= seconds <= _RAW_TIMEOUT_MAX:
            raise HomeAssistantError(
                f"Narwal {action}: timeout must be "
                f"{_RAW_TIMEOUT_MIN:g}-{_RAW_TIMEOUT_MAX:g} s"
            )
        return short_topic, payload, seconds

    async def _async_send_raw(
        self, action: str, topic: str, payload: bytes, timeout: float
    ) -> CommandResponse:
        """Wake the robot, then send one raw topic under the dock action lock.

        The action cannot tell a read from a write. So every raw request holds
        the dock action lock while it is sent and answered, and cannot land
        between another action's state check and its command. The wake is done
        first, outside the lock, as narwal.clean_rooms does. So a request to a
        sleeping robot does not make stop or return wait for the wake. Other
        actions wait at most the request's timeout, which the client's
        one-command-at-a-time lock imposes anyway.

        Replies carry no topic and are matched by send order. A request that
        times out keeps its place in that order for ``LATE_RESPONSE_GRACE``,
        like any client command, so a late answer is dropped and not taken
        for the next command's reply. The cost: if the robot ignored the
        topic, the next command's reply in that window is dropped instead
        and that command times out.
        """
        try:
            await self._ensure_awake()
            async with self.coordinator.dock_action_lock:
                resp = await self.coordinator.client.send_command(
                    topic, payload, timeout=timeout
                )
        except (NarwalCommandError, NarwalConnectionError) as err:
            raise HomeAssistantError(f"Narwal {action} {topic}: {err}") from err
        _LOGGER.debug(
            "%s %s (%d B) -> result %s, %d B reply",
            action,
            topic,
            len(payload),
            resp.result_code,
            len(resp.raw_payload or b""),
        )
        return resp

    async def async_set_fan_speed(self, fan_speed: str, **kwargs) -> None:
        """Set the fan speed.

        Stores it as whole-floor pending suction when no rooms are selected;
        while cleaning, it also writes the active task live.
        """
        fan_speed_map = fan_speed_map_for(self.coordinator.config_entry.data)
        level = fan_speed_map.get(fan_speed)
        if level is None:
            raise HomeAssistantError(f"Unsupported Narwal fan speed: {fan_speed}")
        state = self.coordinator.data
        has_selected_rooms = self.coordinator.has_selected_clean_rooms()
        setup_available = (
            can_edit_pending_clean_settings(state)
            and not has_selected_rooms
        )
        live_available = super().available and is_live_clean_setting_available(state)
        setup_applies = clean_setting_applies_to_mode(
            "fan",
            self.coordinator.clean_settings.work_mode,
        )
        live_applies = clean_setting_applies_to_mode(
            "fan",
            self.coordinator.clean_setting_applicability_mode(live=True),
        )
        if not (
            (setup_available and setup_applies)
            or (live_available and live_applies)
        ):
            if not setup_applies and not live_applies:
                raise HomeAssistantError(
                    "Narwal fan speed is not available in mop-only mode"
                )
            raise HomeAssistantError("Narwal fan speed cannot be changed right now")
        if live_available and not live_applies:
            raise HomeAssistantError(
                "Narwal fan speed is not available in mop-only mode"
            )
        pending_level = level
        if live_available:
            if level == FanLevel.SUPER:
                if level == self._active_fan_level:
                    return
                level = fan_level_for_live_command(level)
            resp = await self.coordinator.client.set_fan_speed(level)
            _raise_if_command_failed(resp, "set fan speed")
            self.coordinator.set_active_clean_setting("fan", level)
        if not has_selected_rooms:
            self.coordinator.clean_settings.fan = pending_level
        self.async_write_ha_state()
        self.coordinator.async_update_listeners()

    # --- Segment API (HA 2026.3 room-specific cleaning) ---

    async def async_get_segments(self) -> list:
        """Return cleanable room segments from map data.

        Maps RoomInfo from get_map to HA Segment objects.
        Room names match the Narwal app exactly (RoomInfo.display_name).
        Falls back to HA-cached last_seen_segments when map data is not yet
        loaded (robot asleep at startup), so clean_area works without waking
        the robot first.
        Returns [] when HA < 2026.3 (Segment class unavailable).
        """
        if Segment is None:
            return []
        state = self.coordinator.data
        if state is None or state.map_data is None:
            # Robot sleeping — return cached segments so clean_area still works
            last = getattr(self, "last_seen_segments", None)
            return list(last) if last else []
        return [
            Segment(
                id=str(room.room_id),
                name=room.display_name,
                group="Rooms" if room.category == 1 else "Utility" if room.category == 2 else None,
            )
            for room in state.map_data.rooms
            if room.room_id > 0
        ]

    async def async_clean_segments(
        self, segment_ids: list[str], **kwargs: Any
    ) -> None:
        """Clean specific rooms by segment IDs.

        Converts string segment IDs back to integer room IDs and sends
        a room-specific clean command to the robot.
        """
        if getattr(self.coordinator, "_room_profile_store_loaded", True) is False:
            raise HomeAssistantError("Narwal room profiles are not restored yet")
        await self._ensure_awake()
        try:
            room_ids = list(dict.fromkeys(int(sid) for sid in segment_ids))
        except (TypeError, ValueError) as err:
            raise HomeAssistantError("Narwal segment IDs must be numeric") from err
        if not room_ids:
            raise HomeAssistantError("Narwal segment IDs must not be empty")
        if any(room_id <= 0 for room_id in room_ids):
            raise HomeAssistantError("Narwal segment IDs must be positive")

        async with self.coordinator.dock_action_lock:
            state = self.coordinator.client.state
            cached_map = state.map_data
            cached_ids = {
                room.room_id
                for room in getattr(cached_map, "rooms", ())
                if room.room_id > 0
            }
            # A floor switch in the app since the last refresh is caught only when
            # a requested room is missing; restored HA segments never count as a map.
            use_cached_map = (
                not self._trusts_state
                and cached_map is not None
                and bool(cached_map.map_id)
                and all(room_id in cached_ids for room_id in room_ids)
            )
            if not use_cached_map:
                try:
                    await self.coordinator.client.get_map()
                except Exception as err:
                    raise HomeAssistantError("Narwal map could not be refreshed") from err
            known_ids = {
                room.room_id
                for room in getattr(getattr(state, "map_data", None), "rooms", ())
                if room.room_id > 0
            }
            if not known_ids:
                raise HomeAssistantError("Narwal map is not available")
            unknown_ids = [room_id for room_id in room_ids if room_id not in known_ids]
            if unknown_ids:
                raise HomeAssistantError(
                    "Unknown Narwal room ID: "
                    f"{', '.join(str(room_id) for room_id in unknown_ids)}"
                )
            map_room_ids = [room.room_id for room in state.map_data.rooms if room.room_id > 0]
            ordered_map_room_ids = self.coordinator.ordered_clean_room_ids_for(map_room_ids)
            selected_room_ids = set(room_ids)
            room_ids = [room_id for room_id in ordered_map_room_ids if room_id in selected_room_ids]
            settings = self.coordinator.clean_settings
            room_settings = self.coordinator.room_clean_settings_for_rooms(room_ids)
            await self._validate_clean_start()
            _LOGGER.info(
                "Starting room-specific clean: rooms=%s mode=%s fan=%s water=%s "
                "mop_strength=%s passes=%s route=%s",
                room_ids, settings.work_mode.name, settings.fan.name,
                settings.water.name, settings.mop_strength.name, settings.passes,
                settings.route.name,
            )
            resp = await self.coordinator.client.start_rooms(
                room_ids,
                work_mode=settings.work_mode,
                fan=settings.fan,
                water=settings.water,
                mop_strength=settings.mop_strength,
                passes=settings.passes,
                route=settings.route,
                room_settings=room_settings,
            )
            if resp.accepted:
                self.coordinator.record_accepted_clean_start(room_settings)
                self.coordinator.client.state.assume_robot_clean()
                await self.coordinator.async_clear_map_display_cache()
                self.coordinator.async_set_updated_data(self.coordinator.client.state)
        result_name = _result_name(resp.result_code)
        _LOGGER.info(
            "Room clean response: %s (code=%s), rooms=%s",
            result_name, resp.result_code, room_ids,
        )
        if not resp.accepted:
            _LOGGER.warning(
                "Room clean failed: %s (code=%s), rooms=%s. "
                "CONFLICT means robot is busy (cleaning, returning, or docked cycle in progress). "
                "NOT_APPLICABLE means robot cannot clean right now. "
                "Try again after the robot is idle on the dock.",
                result_name, resp.result_code, room_ids,
            )
            raise HomeAssistantError(
                f"Narwal room clean failed: {result_name}"
            )
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._check_segment_changes()
        super()._handle_coordinator_update()

    def _check_segment_changes(self) -> None:
        """Detect segment changes and raise repair issue if needed.

        Compares current room data against last_seen_segments (managed by HA).
        If rooms have changed (added, removed, or renamed), creates a repair
        issue so the user can update their segment-to-area mappings.

        The mapping belongs to one floor, and confirming the repair on another
        replaces it. So the ids of the maps that have shown the mapped rooms are
        remembered. Different rooms under another id are either a floor switched
        in the app or the mapped map saved under a new id, which only the
        robot's list of saved maps can tell apart. With nothing to compare (no
        map has matched yet) the repair is raised.
        """
        comparison = self._segment_comparison()
        if comparison is None:
            return
        last_set, current_set, map_id = comparison
        if last_set != self._mapped_segments:
            # The mapping was saved again: forget where the old one belonged.
            self._mapped_segments = last_set
            self._mapped_map_ids = frozenset()
        if current_set == last_set:
            if map_id:
                self._mapped_map_ids |= {map_id}
            self._last_reported_segment_signature = None
            self._saved_maps_key = None
            return
        if map_id and self._mapped_map_ids and map_id not in self._mapped_map_ids:
            self._request_saved_maps_check(comparison)
            return
        self._report_segment_change(last_set, current_set)

    def _segment_comparison(
        self,
    ) -> tuple[frozenset[tuple[str, str]], frozenset[tuple[str, str]], int] | None:
        """Return the mapped rooms, the held map's rooms and its id."""
        last = getattr(self, "last_seen_segments", None)
        if last is None:
            return None  # No mapping configured yet
        state = self.coordinator.data
        if state is None or state.map_data is None:
            return None
        current_set = frozenset(
            (str(r.room_id), r.display_name)
            for r in state.map_data.rooms
            if r.room_id > 0
        )
        last_set = frozenset((s.id, s.name) for s in last)
        return last_set, current_set, state.map_data.map_id

    def _report_segment_change(
        self,
        last_set: frozenset[tuple[str, str]],
        current_set: frozenset[tuple[str, str]],
    ) -> None:
        """Raise the repair once for one mismatch."""
        signature = (last_set, current_set)
        if signature == self._last_reported_segment_signature:
            return
        self._last_reported_segment_signature = signature
        _LOGGER.info(
            "Segment change detected: %d -> %d rooms",
            len(last_set), len(current_set),
        )
        self.async_create_segments_issue()

    def _request_saved_maps_check(self, comparison: tuple) -> None:
        """Ask once per mismatch whether the mapped map is still saved."""
        if self._saved_maps_task is not None and not self._saved_maps_task.done():
            return
        if (
            comparison == self._saved_maps_key
            and time.monotonic() < self._saved_maps_retry_at
        ):
            return
        if is_clean_session_context(self.coordinator.client.state):
            return  # No request into a task; a later update asks.
        self._saved_maps_key = comparison
        self._saved_maps_retry_at = float("inf")
        self._saved_maps_task = self.coordinator.config_entry.async_create_background_task(
            self.hass,
            self._async_check_saved_maps(comparison),
            "narwal_saved_maps_check",
        )

    async def _async_check_saved_maps(self, comparison: tuple) -> None:
        """Raise the repair only if no map the mapping belongs to is left."""
        mapped_ids = self._mapped_map_ids
        last_set, current_set, map_id = comparison
        try:
            saved_ids = await self.coordinator.client.fetch_saved_map_ids()
            if map_id not in saved_ids:
                raise NarwalCommandError("the active map is not in the saved list")
        except ACTIVE_MAP_FETCH_ERRORS as err:
            # Unknown is not "gone": the repair's default action drops a mapping.
            self._saved_maps_retry_at = time.monotonic() + SAVED_MAPS_RETRY_INTERVAL
            _LOGGER.info(
                "Rooms differ from the area mapping, but the saved maps could not "
                "be read (%s); asking again later",
                err,
            )
            return
        if self._segment_comparison() != comparison:
            self._saved_maps_key = None  # Outdated: ask again if it comes back.
            return
        if mapped_ids & saved_ids:
            self._saved_maps_retry_at = time.monotonic() + SAVED_MAPS_RECHECK_INTERVAL
            _LOGGER.debug(
                "Map %d is another floor; the area mapping is kept", map_id
            )
            return
        self._report_segment_change(last_set, current_set)
