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
    """Learn wall duration from accepted starts to confirmed normal docked finishes."""

    def __init__(self):
        self.samples = OrderedDict()
        self.pending = None
        self.near_complete = False
        self.docked_at = None
        self.started = 0.0
        self.last_packet = None

    def begin(self, state, profiles):
        self.pending = signature(state.map_data, profiles)
        self.started = monotonic()
        self.near_complete = False
        self.docked_at = None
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
            if self.docked_at is not None:
                # A new session or ambiguous hand-off cannot finish this sample.
                self.pending = None
                return
            progress = state.task_progress_percent
            if progress is not None and 95 <= progress <= 100 and state.cleaning_area > 0:
                self.near_complete = True
            return
        if not (state.is_docked and self.near_complete and elapsed >= 60):
            self.pending = None
            return
        # The elapsed counter may omit wash/return phases. Use the monotonic
        # interval, not progress extrapolation. A later result must not add
        # idle dock time. Never use a previous task's cached terminate_reason.
        if self.docked_at is None:
            self.docked_at = elapsed
        if elapsed - self.docked_at > 90:
            self.pending = None
            return
        if not fresh or "15" not in packet:
            return
        self.pending = None
        if packet["15"] != 1:
            return
        values = self.samples.setdefault(key, deque(maxlen=5))
        values.append(round(self.docked_at))
        self.samples.move_to_end(key)
        if len(self.samples) > 32:
            self.samples.popitem(last=False)

    def estimate(self, map_data, profiles):
        values = self.samples.get(signature(map_data, profiles), ())
        return {
            "estimated_seconds": round(median(values)) if values else None,
            "sample_count": len(values),
        }
