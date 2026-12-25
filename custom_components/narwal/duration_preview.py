"""Small, in-memory sample set for pre-start estimates. No robot commands."""

from __future__ import annotations

from collections import OrderedDict, deque
from statistics import median
from time import monotonic


def signature(map_data, profiles):
    """Match the floor, room order and actual per-room dispatch parameters."""
    if not map_data or not map_data.map_id or not profiles:
        return None
    return (
        map_data.map_id,
        map_data.created_at,
        tuple(
            (room, p.work_mode, p.fan, p.water, p.mop_strength, p.passes, p.route)
            for room, p in profiles.items()
        ),
    )


class DurationPreview:
    """Learn from near-complete telemetry followed by a normal docked finish."""

    def __init__(self):
        self.samples = OrderedDict()
        self.pending = None
        self.seconds = None
        self.started = 0.0
        self.last_packet = None

    def begin(self, state, profiles):
        self.pending = signature(state.map_data, profiles)
        self.started = monotonic()
        self.seconds = None
        self.last_packet = state.raw_base_status

    def observe(self, state, *, changed: bool, active: bool):
        key = self.pending
        if key is None:
            return
        elapsed = monotonic() - self.started
        floor = state.map_data
        if (
            changed
            or state.has_error
            or state.is_paused
            or elapsed > 86400
            or not floor
            or key[:2] != (floor.map_id, floor.created_at)
        ):
            self.pending = None
            return
        packet = state.raw_base_status
        fresh = packet is not self.last_packet
        self.last_packet = packet
        if active:
            progress = state.task_progress_percent
            seconds = state.cleaning_time
            if (
                progress is not None
                and 95 <= progress <= 100
                and seconds >= 60
                and seconds <= elapsed + 30
                and state.cleaning_area > 0
            ):
                self.seconds = round(seconds * 100 / progress)
            return
        self.pending = None
        if not (fresh and packet.get("15") == 1 and state.is_docked and self.seconds):
            return
        values = self.samples.setdefault(key, deque(maxlen=5))
        values.append(self.seconds)
        self.samples.move_to_end(key)
        if len(self.samples) > 32:
            self.samples.popitem(last=False)

    def estimate(self, map_data, profiles):
        values = self.samples.get(signature(map_data, profiles), ())
        return {
            "estimated_seconds": round(median(values)) if values else None,
            "sample_count": len(values),
        }
