"""App settings: config/get decoding and config/set payloads (robot_settings.py)."""

from __future__ import annotations

import pytest

import tests.ha_stubs  # noqa: E402

tests.ha_stubs.install()

from custom_components.narwal import robot_settings as rs  # noqa: E402

# config/get field 2 as a Narwal Flow (AX12, v01.02.16.01) answered it.
CONFIG = {
    "1": 100,
    "4": {"2": 79200, "3": 28800},
    "12": 3,
    "13": 2,
    "15": 2,
    "18": {"1": 1, "2": 2},
    "21": 4,
    "27": 1,
    "28": 1,
    "29": {"4": {"1": 1, "2": 3}},
    "34": 1,
    "41": 3,
    "46": 2,
    "47": 1,
}


def test_decode_names_values_and_absent_fields() -> None:
    settings = rs.decode_robot_settings(CONFIG)
    assert settings["voice_volume"] == 100
    assert settings["do_not_disturb"] == "off"  # 4.1 absent
    assert settings["child_lock"] == "off"
    assert settings["mop_drying"] == "smart"
    assert settings["rewash_area"] == "medium"
    assert settings["rewash_strategy"] == "by_area"
    assert settings["dock_button_mode"] == "vacuum_and_mop"
    assert settings["auto_empty"] == "on"
    assert settings["auto_empty_frequency"] == "smart"
    assert settings["auto_empty_level"] == "strong"  # 30 absent
    assert settings["freo_suction"] == "strong"
    assert settings["freo_coverage"] == "smart"  # 29.2 absent
    assert settings["intensive_corner_cleaning"] == "off"
    assert settings["prioritize_carpet"] == "on"
    assert settings["carpet_focus"] == "off"


def test_decode_keeps_unknown_values_visible() -> None:
    assert rs.decode_robot_settings({"12": 9})["mop_drying"] == "unknown_9"


@pytest.mark.parametrize(
    ("name", "value", "message", "hex_"),
    [
        ("child_lock", "on", {8: 1}, "4001"),
        ("child_lock", "off", {8: 0}, "4000"),
        ("mop_drying", "quiet", {13: 1}, "6801"),
        ("prioritize_carpet", "off", {45: 1}, "e80201"),
        ("voice_volume", 90, {1: 90}, "085a"),
        ("rewash_strategy", "smart_zone", {18: {1: 2}}, "92010208" "02"),
        ("freo_suction", "quiet", {29: {4: {1: 1, 2: 1}}}, "ea0106220408011001"),
        ("freo_suction", "smart", {29: {4: {1: 0}}}, "ea010422020800"),
        (
            "do_not_disturb",
            "on",
            {5: {1: 1, 2: 79200, 3: 28800}},
            "2a0a080110e0ea041880e101",
        ),
    ],
)
def test_set_payloads(name: str, value, message, hex_: str) -> None:
    built = rs.build_set_payload(name, value, CONFIG)
    assert built == message
    assert rs.encode_message(built).hex() == hex_


@pytest.mark.parametrize(
    ("name", "value"),
    [("child_lock", "maybe"), ("voice_volume", 101), ("time_zone", "x"), ("freo_suction", "max")],
)
def test_bad_writes_raise(name: str, value) -> None:
    with pytest.raises(ValueError):
        rs.build_set_payload(name, value, CONFIG)


def test_every_entity_setting_has_options_or_is_a_switch() -> None:
    for name in rs.SELECT_SETTINGS:
        assert rs.options_for(name)
        for option in rs.options_for(name):
            rs.build_set_payload(name, option, CONFIG)
    for name in rs.SWITCH_SETTINGS:
        rs.build_set_payload(name, "on", CONFIG)
        rs.build_set_payload(name, "off", CONFIG)
