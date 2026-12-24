"""Carpets, forbidden zones and the map/operation and config/set payloads that edit them.

Field numbers come from the Narwal Android app 2.13.90 (see docs/PROTOCOL.md §8.1 and §8.2).
Everything here is pure: parsing decoded ``map/get_map`` and ``config/get`` payloads and
encoding request bodies. Sending is the client's job.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any


class CarpetCleanOption(IntEnum):
    """How the robot treats a carpet (``CarpetCleanOption`` in the app)."""

    ACROSS = 1  # lift the mop and cross it without cleaning ("Cross the carpet without cleaning")
    PRESSURE = 2  # clean it (the app's "Clean")
    IGNORE = 3
    AVOID = 4


class ForbiddenZoneType(IntEnum):
    """What a forbidden zone blocks (``ForbiddenArea.ForbiddenType``)."""

    VACUUM = 1
    MOP = 2
    VACUUM_AND_MOP = 3


class ForbiddenZoneOperation(IntEnum):
    """``ForbiddenAreaOperation.Operation``."""

    SET = 1
    DELETE = 2


class CarpetOperationType(IntEnum):
    """``CarpetOperation.Operation``."""

    CLEAN_OPTION = 0
    ADD = 1
    SET = 2
    DELETE = 3


# SetConfig.Request / GetConfig.Response.Config field for the robot-wide carpet option.
CONFIG_FIELD_CARPET_CLEAN_OPTION = 15
CONFIG_FIELD_CARPET_CUSTOM_ENABLED = 16

# StaticMapPayload fields (map/get_map field 2.x).
MAP_FIELD_VERSION = "2"
MAP_FIELD_FORBIDDENS = "9"
MAP_FIELD_CARPETS = "26"
MAP_FIELD_EDIT_VERSION = "33"

# map/operation and map/get_editable_map reply fields.
REPLY_FIELD_MAP = "2"
REPLY_FIELD_EDIT_VERSION = "3"
REPLY_FIELD_ERROR_CODE = "4"  # MapOperation.Response only
ERROR_UNMATCHED_EDIT_VERSION = 1

# MapOperationPayload oneof members.
_OP_FORBIDDEN = "4"
_OP_CARPET = "6"

MAX_FORBIDDEN_ZONE_ID = 0x7FFFFFFF


@dataclass(frozen=True)
class CarpetInfo:
    """One carpet from map field 2.26, outline in world grid cells."""

    carpet_id: int
    polygon: tuple[tuple[int, int], ...]
    clean_option: int | None = None
    source: int | None = None
    full_room: bool = False

    @property
    def bounds(self) -> tuple[int, int, int, int] | None:
        """Return ``(x_min, y_min, x_max, y_max)`` in world cells."""
        if not self.polygon:
            return None
        xs = [p[0] for p in self.polygon]
        ys = [p[1] for p in self.polygon]
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class ForbiddenZoneInfo:
    """One forbidden zone from map field 2.9, outline in world grid cells."""

    zone_id: int
    polygon: tuple[tuple[float, float], ...]
    zone_type: int | None = None
    room_id: int | None = None
    mode: int | None = None

    @property
    def bounds(self) -> tuple[float, float, float, float] | None:
        """Return ``(x_min, y_min, x_max, y_max)`` in world cells."""
        if not self.polygon:
            return None
        xs = [p[0] for p in self.polygon]
        ys = [p[1] for p in self.polygon]
        return min(xs), min(ys), max(xs), max(ys)


@dataclass
class MapEditState:
    """What a map edit needs from the held map."""

    map_version: int = 0
    edit_version: int = 0
    carpets: list[CarpetInfo] = field(default_factory=list)
    forbidden_zones: list[ForbiddenZoneInfo] = field(default_factory=list)


def _as_list(value: Any) -> list[Any]:
    """Return a repeated protobuf field as a list (one entry decodes as a dict)."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _float32(value: Any) -> float | None:
    """Read a float32 that the decoder may hand back as its uint32 bit pattern."""
    if isinstance(value, float):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return struct.unpack("<f", struct.pack("<I", value & 0xFFFFFFFF))[0]
    return None


def parse_carpets(value: Any) -> list[CarpetInfo]:
    """Parse map field 2.26; skip entries without a usable id."""
    carpets: list[CarpetInfo] = []
    for entry in _as_list(value):
        if not isinstance(entry, dict):
            continue
        carpet_id = _int_or_none(entry.get("1"))
        if carpet_id is None:
            continue
        points: list[tuple[int, int]] = []
        for point in _as_list(entry.get("2")):
            if not isinstance(point, dict):
                continue
            x = _int_or_none(point.get("1", 0))
            y = _int_or_none(point.get("2", 0))
            if x is not None and y is not None:
                points.append((x, y))
        carpets.append(
            CarpetInfo(
                carpet_id=carpet_id,
                polygon=tuple(points),
                clean_option=_int_or_none(entry.get("4")),
                source=_int_or_none(entry.get("5")),
                full_room=bool(entry.get("9")),
            )
        )
    return carpets


def parse_forbidden_zones(value: Any) -> list[ForbiddenZoneInfo]:
    """Parse map field 2.9; skip entries without a usable id."""
    zones: list[ForbiddenZoneInfo] = []
    for entry in _as_list(value):
        if not isinstance(entry, dict):
            continue
        zone_id = _int_or_none(entry.get("3"))
        if zone_id is None:
            continue
        points: list[tuple[float, float]] = []
        for point in _as_list(entry.get("1")):
            if not isinstance(point, dict):
                continue
            x = _float32(point.get("1", 0))
            y = _float32(point.get("2", 0))
            if x is not None and y is not None:
                points.append((x, y))
        zones.append(
            ForbiddenZoneInfo(
                zone_id=zone_id,
                polygon=tuple(points),
                zone_type=_int_or_none(entry.get("2")),
                room_id=_int_or_none(entry.get("4")),
                mode=_int_or_none(entry.get("5")),
            )
        )
    return zones


def parse_map_edit_state(payload: dict[str, Any]) -> MapEditState:
    """Read versions, carpets and forbidden zones from a ``get_map`` field-2 payload."""
    return MapEditState(
        map_version=_int_or_none(payload.get(MAP_FIELD_VERSION)) or 0,
        edit_version=_int_or_none(payload.get(MAP_FIELD_EDIT_VERSION)) or 0,
        carpets=parse_carpets(payload.get(MAP_FIELD_CARPETS)),
        forbidden_zones=parse_forbidden_zones(payload.get(MAP_FIELD_FORBIDDENS)),
    )


def parse_carpet_clean_option(decoded: dict[str, Any]) -> int | None:
    """Return the robot-wide carpet option from a decoded ``config/get`` reply."""
    config = decoded.get("2")
    if not isinstance(config, dict):
        return None
    return _int_or_none(config.get(str(CONFIG_FIELD_CARPET_CLEAN_OPTION)))


def parse_edit_version(decoded: dict[str, Any]) -> int | None:
    """Return the edit version from a ``get_editable_map`` or ``map/operation`` reply.

    ``map/get_map`` field 2.33 can lag behind it; the robot checks edits against this one.
    """
    return _int_or_none(decoded.get(REPLY_FIELD_EDIT_VERSION))


def is_edit_version_mismatch(decoded: dict[str, Any]) -> bool:
    """Return True when a ``map/operation`` reply refused a stale edit version."""
    return decoded.get(REPLY_FIELD_ERROR_CODE) == ERROR_UNMATCHED_EDIT_VERSION


def next_forbidden_zone_id(zones: Iterable[ForbiddenZoneInfo]) -> int:
    """Return an id no held zone uses."""
    used = [zone.zone_id for zone in zones]
    return (max(used) + 1) if used else 1


def rectangle_polygon(
    x1: float, y1: float, x2: float, y2: float
) -> tuple[tuple[float, float], ...]:
    """Return a rectangle as four corners in the order the app stores them."""
    x_min, x_max = sorted((float(x1), float(x2)))
    y_min, y_max = sorted((float(y1), float(y2)))
    if x_max - x_min <= 0 or y_max - y_min <= 0:
        raise ValueError("A forbidden zone needs a width and a height")
    return ((x_min, y_max), (x_max, y_max), (x_max, y_min), (x_min, y_min))


# --- encoding -------------------------------------------------------------


def _varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _key(field_number: int, wire_type: int) -> bytes:
    return _varint((field_number << 3) | wire_type)


def _int_field(field_number: int, value: int) -> bytes:
    return _key(field_number, 0) + _varint(int(value))


def _float_field(field_number: int, value: float) -> bytes:
    return _key(field_number, 5) + struct.pack("<f", float(value))


def _message_field(field_number: int, body: bytes) -> bytes:
    return _key(field_number, 2) + _varint(len(body)) + body


def build_get_editable_map(map_id: int) -> bytes:
    """Return a ``map/get_editable_map`` body; without a map id the robot refuses."""
    return _int_field(1, map_id)


def build_carpet_option_config(option: CarpetCleanOption | int) -> bytes:
    """Return a ``config/set`` body that sets only the robot-wide carpet option."""
    option = CarpetCleanOption(option)
    return _int_field(CONFIG_FIELD_CARPET_CLEAN_OPTION, option)


def forbidden_zone_operation(
    operation: ForbiddenZoneOperation,
    zone_id: int,
    polygon: Sequence[tuple[float, float]] = (),
    zone_type: ForbiddenZoneType | int = ForbiddenZoneType.VACUUM_AND_MOP,
) -> bytes:
    """Return one ``MapOperationPayload`` that sets or deletes a forbidden zone."""
    if not 1 <= zone_id <= MAX_FORBIDDEN_ZONE_ID:
        raise ValueError("Forbidden zone id out of range")
    area = b""
    for x, y in polygon:
        area += _message_field(1, _float_field(1, x) + _float_field(2, y))
    if operation is ForbiddenZoneOperation.SET:
        if len(polygon) < 3:
            raise ValueError("A forbidden zone needs at least three corners")
        area += _int_field(2, ForbiddenZoneType(zone_type))
    area += _int_field(3, zone_id)
    op = _int_field(1, operation) + _message_field(2, area)
    return _message_field(int(_OP_FORBIDDEN), op)


def carpet_option_operation(carpet_id: int, option: CarpetCleanOption | int) -> bytes:
    """Return one ``MapOperationPayload`` that sets one carpet's clean option."""
    body = _int_field(1, carpet_id) + _int_field(2, CarpetCleanOption(option))
    # Operation 0 (CLEAN_OPTION) is the proto default and is left out on the wire.
    return _message_field(int(_OP_CARPET), body)


def build_map_operation(
    map_id: int, map_version: int, edit_version: int, operations: Sequence[bytes]
) -> bytes:
    """Return a ``map/operation`` request body for the given operation payloads."""
    if not map_id:
        raise ValueError("No active map")
    if not operations:
        raise ValueError("No map operations")
    body = _int_field(1, map_id) + _int_field(2, map_version) + _int_field(3, edit_version)
    for operation in operations:
        # Each entry is already a MapOperationPayload member; wrap it as field 4.
        body += _message_field(4, operation)
    return body
