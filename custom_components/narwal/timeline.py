"""Decode the local GetCleanTimeLine response without bbpb type guessing."""

from __future__ import annotations

from datetime import UTC, datetime

from .narwal_client.models import _wire_fields


def _numbers(data: bytes) -> dict[int, int]:
    return {n: v for n, wire, v in _wire_fields(data) if wire == 0 and isinstance(v, int)}


def _messages(data: bytes, field: int) -> list[bytes]:
    parts = []
    for n, wire, value in _wire_fields(data):
        if n != field:
            continue
        if wire != 2 or not isinstance(value, bytes):
            raise ValueError("invalid timeline message field")
        parts.append(value)
    return parts


def _one(data: bytes, field: int) -> bytes:
    parts = _messages(data, field)
    if len(parts) > 1:
        raise ValueError("ambiguous timeline")
    return parts[0] if parts else b""


def cleaning_timeline(raw: bytes) -> dict:
    """TIME_LINE_PARAM_ALL. Count room finishes, never transitions or rectangles."""
    if _numbers(raw).get(1) != 1:
        raise ValueError("no successful timeline response")
    events = []
    seen = set()
    counts = {}
    current = None
    for node in _messages(_one(raw, 2), 1):
        header = _numbers(node)
        ns = header.get(1, 0)
        if not 1_500_000_000 <= ns // 10**9 < 4_102_444_800:
            raise ValueError("invalid timeline timestamp")
        task = header.get(2)
        clean = _one(node, 3)
        event = _numbers(clean).get(1)
        zone = _numbers(_one(clean, 2))
        room = zone.get(2) if zone.get(1) == 1 else None
        mode = zone.get(4)
        identity = (ns, header.get(8), task, event, zone.get(1), zone.get(2), mode)
        if identity in seen:
            continue
        seen.add(identity)
        if room and task == 4 and event in (1, 2):
            if event == 1:
                current = room
            else:
                if current == room:
                    current = None
                action = {2: "vacuum", 3: "mop", 4: "vacuum_and_mop"}.get(mode)
                if action:
                    row = counts.setdefault(str(room), {"vacuum": 0, "mop": 0, "vacuum_and_mop": 0})
                    row[action] += 1
        if task == 6:
            current = None
        events.append(
            {
                "at": datetime.fromtimestamp(ns // 10**9, UTC).isoformat(),
                "primary": task,
                "event": event,
                "room_id": room,
                "mode": mode,
                "result": header.get(5),
            }
        )
    last = events[-1] if events else {}
    finished = last.get("primary") == 6
    return {
        "start": events[0]["at"] if events else None,
        "end": last["at"] if finished else None,
        "result": last.get("result") if finished else None,
        "current_room_id": current,
        "room_passes": counts,
        "events": events[-100:],
        "truncated": len(events) > 100,
    }
