"""Robot app settings: decode ``config/get`` and build ``config/set`` writes.

The Narwal app's settings (voice volume, child lock, carpet, dock, Freo Mind
...) are not broadcast. ``config/get`` answers them all at once in field 2;
``config/set`` takes the same kind of message, but some settings sit one
field number higher on the way in. The robot's result code for config/set is
not reliable (it can answer 1 for a write it ignored), so every write is
confirmed by reading config/get back.

Mapped by changing one setting at a time in the app and reading before and
after, on a Narwal Flow (AX12) with firmware v01.02.16.01. Other models or
firmware may use other fields, which is why the entities are disabled by
default.
"""

from __future__ import annotations

from typing import Any

TOPIC_CMD_GET_CONFIG = "config/get"
TOPIC_CMD_SET_CONFIG = "config/set"
# Seconds between a config/set and the confirming config/get.
SETTING_READ_BACK_DELAY = 1.5

_ON_OFF = {1: "on"}
_DOCK_MODES = {2: "vacuum", 3: "mop", 4: "vacuum_and_mop", 5: "vacuum_then_mop"}
_CARPET_MODES = {1: "cross", 2: "clean", 3: "vacuum_and_mop", 4: "avoid"}
_REWASH_AREA = {1: "large", 2: "medium", 3: "small"}  # 30, 20, 15 m²
_FREO_REMOP = {1: "1", 2: "2", 3: "3"}
_FREO_COVERAGE = {1: "standard", 2: "intensive"}
_FREO_SUCTION = {1: "quiet", 2: "standard", 3: "strong", 4: "super_powerful"}
_FREO_HUMIDITY = {1: "low", 2: "standard", 3: "high"}

# name -> (path in config/get field 2, value map or None for the raw int,
#          value when the field is absent)
SETTINGS: dict[str, tuple[tuple[str, ...], dict[int, str] | None, str | None]] = {
    "voice_volume": (("1",), None, None),
    "do_not_disturb": (("4", "1"), _ON_OFF, "off"),
    "child_lock": (("7",), _ON_OFF, "off"),
    "no_stairs": (("10",), _ON_OFF, "off"),
    "mop_drying": (("12",), {1: "quiet", 2: "strong", 3: "smart"}, None),
    "rewash_area": (("13",), _REWASH_AREA, None),
    "new_carpet_mode": (("15",), _CARPET_MODES, None),
    "rewash_strategy": (("18", "1"), {1: "by_area", 2: "smart_zone"}, None),
    "dock_button_mode": (("21",), _DOCK_MODES, None),
    "pet_friendly_mode": (("22",), _ON_OFF, "off"),
    "auto_empty": (("27",), _ON_OFF, "off"),
    "auto_empty_frequency": (("28",), {1: "smart"}, "frequent"),
    "freo_remop_limit": (("29", "1", "2"), _FREO_REMOP, "smart"),
    "freo_coverage": (("29", "2", "2"), _FREO_COVERAGE, "smart"),
    "freo_suction": (("29", "4", "2"), _FREO_SUCTION, "smart"),
    "freo_mop_humidity": (("29", "5", "2"), _FREO_HUMIDITY, "smart"),
    "auto_empty_level": (("30",), {1: "quiet"}, "strong"),
    "dust_bin_disinfection": (("31",), _ON_OFF, "off"),
    "hot_water_mop_wash": (("32",), _ON_OFF, "off"),
    "intensive_large_soiled_areas": (("33",), _ON_OFF, "off"),
    "obstacle_avoidance": (("34",), {1: "smart", 2: "safety"}, None),
    "voice_assistant": (("36",), _ON_OFF, "off"),
    "auto_power_off": (("37",), _ON_OFF, "off"),
    "intensive_corner_cleaning": (("41",), {1: "on", 3: "off"}, None),
    "prioritize_carpet": (("46",), {1: "off", 2: "on"}, None),
    "carpet_focus": (("47",), {1: "off", 2: "on"}, None),
}

_ONOFF_W = {"on": 1, "off": 0}
# name -> (config/set field, {option: value})
_WRITES: dict[str, tuple[int, dict[str, int]]] = {
    "child_lock": (8, _ONOFF_W),
    "no_stairs": (11, _ONOFF_W),
    "mop_drying": (13, {"quiet": 1, "strong": 2, "smart": 3}),
    "rewash_area": (14, {v: k for k, v in _REWASH_AREA.items()}),
    "new_carpet_mode": (17, {v: k for k, v in _CARPET_MODES.items()}),
    "dock_button_mode": (21, {v: k for k, v in _DOCK_MODES.items()}),
    "pet_friendly_mode": (22, _ONOFF_W),
    "auto_empty": (27, _ONOFF_W),
    "auto_empty_frequency": (28, {"smart": 1, "frequent": 0}),
    "auto_empty_level": (30, {"quiet": 1, "strong": 0}),
    "dust_bin_disinfection": (31, _ONOFF_W),
    "hot_water_mop_wash": (32, _ONOFF_W),
    "intensive_large_soiled_areas": (33, _ONOFF_W),
    "obstacle_avoidance": (34, {"smart": 1, "safety": 2}),
    "voice_assistant": (36, _ONOFF_W),
    "auto_power_off": (37, _ONOFF_W),
    "intensive_corner_cleaning": (41, {"on": 1, "off": 3}),
    "prioritize_carpet": (45, {"on": 2, "off": 1}),
    "carpet_focus": (46, {"on": 2, "off": 1}),
}
# Freo Mind: config/set 29 = {sub: {1: 1, 2: value}}, or {sub: {1: 0}} for smart.
_FREO_WRITES: dict[str, tuple[int, dict[int, str]]] = {
    "freo_remop_limit": (1, _FREO_REMOP),
    "freo_coverage": (2, _FREO_COVERAGE),
    "freo_suction": (4, _FREO_SUCTION),
    "freo_mop_humidity": (5, _FREO_HUMIDITY),
}
_DND_DEFAULT = (79200, 28800)  # 22:00-08:00, the app's default window

SWITCH_SETTINGS: tuple[str, ...] = (
    "do_not_disturb",
    "child_lock",
    "no_stairs",
    "pet_friendly_mode",
    "auto_empty",
    "dust_bin_disinfection",
    "hot_water_mop_wash",
    "intensive_large_soiled_areas",
    "voice_assistant",
    "auto_power_off",
    "intensive_corner_cleaning",
    "prioritize_carpet",
    "carpet_focus",
)
SELECT_SETTINGS: tuple[str, ...] = (
    "mop_drying",
    "rewash_area",
    "rewash_strategy",
    "new_carpet_mode",
    "dock_button_mode",
    "auto_empty_frequency",
    "auto_empty_level",
    "obstacle_avoidance",
    "freo_remop_limit",
    "freo_coverage",
    "freo_suction",
    "freo_mop_humidity",
)


def options_for(name: str) -> list[str]:
    """Options a select for this setting offers, in app order."""
    if name in _FREO_WRITES:
        return ["smart", *_FREO_WRITES[name][1].values()]
    if name == "rewash_strategy":
        return ["by_area", "smart_zone"]
    return list(_WRITES[name][1])


def _get(config: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = config
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def decode_robot_settings(config: dict[str, Any]) -> dict[str, Any]:
    """Name the settings in config/get field 2. Unknown raw values pass through."""
    out: dict[str, Any] = {}
    for name, (path, mapping, absent) in SETTINGS.items():
        raw = _get(config, path)
        if raw is None:
            if absent is not None:
                out[name] = absent
            continue
        if mapping is None:
            out[name] = _as_int(raw)
        else:
            out[name] = mapping.get(_as_int(raw), f"unknown_{raw}")
    return out


def dnd_window(config: dict[str, Any]) -> tuple[int, int]:
    """Do Not Disturb start and end, seconds after midnight."""
    start = _as_int(_get(config, ("4", "2")))
    end = _as_int(_get(config, ("4", "3")))
    return (
        _DND_DEFAULT[0] if start is None else start,
        _DND_DEFAULT[1] if end is None else end,
    )


def build_set_payload(name: str, value: Any, config: dict[str, Any]) -> dict[int, Any]:
    """Return the config/set message for one setting; raises ValueError."""
    if name == "voice_volume":
        volume = _as_int(value)
        if volume is None or not 0 <= volume <= 100:
            raise ValueError("voice volume must be 0-100")
        return {1: volume}
    if name == "do_not_disturb":
        if value not in _ONOFF_W:
            raise ValueError(f"{name}: unknown option {value!r}")
        start, end = dnd_window(config)
        return {5: {1: _ONOFF_W[value], 2: start, 3: end}}
    if name == "rewash_strategy":
        mapping = {"by_area": 1, "smart_zone": 2}
        if value not in mapping:
            raise ValueError(f"{name}: unknown option {value!r}")
        return {18: {1: mapping[value]}}
    if name in _FREO_WRITES:
        sub, labels = _FREO_WRITES[name]
        if value == "smart":
            return {29: {sub: {1: 0}}}
        reverse = {label: raw for raw, label in labels.items()}
        if value not in reverse:
            raise ValueError(f"{name}: unknown option {value!r}")
        return {29: {sub: {1: 1, 2: reverse[value]}}}
    if name not in _WRITES:
        raise ValueError(f"{name} is not writable")
    field, mapping = _WRITES[name]
    if value not in mapping:
        raise ValueError(f"{name}: unknown option {value!r}")
    return {field: mapping[value]}


def _varint(value: int) -> bytes:
    if value < 0:
        value += 1 << 64
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def encode_message(message: dict[int, Any]) -> bytes:
    """Encode ``{field: int | dict}`` as protobuf, fields in numeric order."""
    out = bytearray()
    for field in sorted(message):
        value = message[field]
        if isinstance(value, dict):
            body = encode_message(value)
            out += _varint(field << 3 | 2) + _varint(len(body)) + body
        else:
            out += _varint(field << 3) + _varint(int(value))
    return bytes(out)
