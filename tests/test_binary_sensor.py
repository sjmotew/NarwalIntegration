"""Tests for the station fault/consumable binary sensors (value_fn logic)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import tests.ha_stubs

tests.ha_stubs.install()

from custom_components.narwal.binary_sensor import (  # noqa: E402
    BINARY_SENSOR_DESCRIPTIONS,
    NarwalBinarySensor,
    NarwalDockBinarySensor,
)
from custom_components.narwal.sensor import (  # noqa: E402
    SENSOR_DESCRIPTIONS,
    NarwalDockSensor,
    NarwalSensor,
)
from narwal_client.models import NarwalState  # noqa: E402

_DESCS = {d.key: d for d in BINARY_SENSOR_DESCRIPTIONS}
_SENSOR_DESCS = {d.key: d for d in SENSOR_DESCRIPTIONS}


def _coordinator() -> MagicMock:
    """Return a minimal coordinator stub for entity device tests."""
    coordinator = MagicMock()
    coordinator.config_entry.data = {"device_id": "test_device", "model": "flow"}
    coordinator.config_entry.title = "Narwal Test"
    coordinator.client.state.firmware_version = "test"
    coordinator.data = NarwalState()
    coordinator.last_update_success = True
    return coordinator


def test_error_gated_on_base_status_seen() -> None:
    """Error is unavailable until a base_status arrives, then reflects has_error."""
    fn = _DESCS["error"].value_fn
    assert fn(NarwalState()) is None  # no base_status yet
    s = NarwalState()
    s.update_from_base_status({"1": {}})  # healthy
    assert fn(s) is False
    s.update_from_base_status({"1": {"1": 7}})  # fault
    assert fn(s) is True


def test_error_clears_when_field_absent() -> None:
    """A recovered robot omits field 1 entirely (empty repeated) — the fault must clear, not stick."""
    fn = _DESCS["error"].value_fn
    s = NarwalState()
    s.update_from_base_status({"1": {"1": 7}})  # fault
    assert fn(s) is True
    s.update_from_base_status({"2": 0})  # next status drops field 1
    assert fn(s) is False
    assert s.error_codes == []


def test_error_attributes_expose_code_detail() -> None:
    """The error sensor surfaces code/level/detail + a help link when faulted."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status({"1": {"1": 2105, "2": 3, "3": b"wheel stuck"}})
    attrs = desc.attrs_fn(s)
    assert attrs["codes"] == [2105]
    assert attrs["level"] == 3
    assert attrs["detail"] == "wheel stuck"
    assert "code=2105" in attrs["help_url"]


def test_no_help_url_when_healthy() -> None:
    """No help_url attribute when there's no active error code."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status({"1": {}})
    assert "help_url" not in desc.attrs_fn(s)


def test_consumable_alert_sensors() -> None:
    """Maintenance/replacement sensors reflect the alert lists + name attributes."""
    maint, repl = _DESCS["maintenance_required"], _DESCS["replacement_required"]
    s = NarwalState()
    assert maint.value_fn(s) is None  # no base_status yet
    s.update_from_base_status({"2": 0})  # robot reachable
    s.update_from_consumable_info({"1": {"1": [1], "2": [2, 8]}})
    assert maint.value_fn(s) is True
    assert maint.attrs_fn(s)["items"] == ["dust box"]
    assert repl.value_fn(s) is True
    assert repl.attrs_fn(s)["items"] == ["mop", "dust bag"]
    s.update_from_consumable_info({"1": {}})
    assert maint.value_fn(s) is False
    assert repl.value_fn(s) is False


def test_consumable_alert_sensors_ignore_unknown_ids() -> None:
    """An id outside the enum must not raise a problem, but stays visible.

    Some firmware answers consumable/get_consumable_info with a payload that is not
    an id list. On a Flow 2 (v01.09.09.05) field 1 carries five scalar fields all
    equal to 1000, which the parser reads as maintainItems=[1000] and
    replaceItems=[1000], lighting both sensors with items: ["1000"]. 1000 is in
    neither enum, so it cannot be a part, and an unrecognised value is not evidence
    of a fault.
    """
    maint, repl = _DESCS["maintenance_required"], _DESCS["replacement_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})  # robot reachable
    s.update_from_consumable_info({"1": {"1": 1000, "2": 1000}})

    assert s.maintain_items == [1000]  # the parse itself is unchanged
    assert s.replace_items == [1000]
    assert maint.value_fn(s) is False
    assert repl.value_fn(s) is False
    assert maint.attrs_fn(s)["items"] == []
    assert maint.attrs_fn(s)["unknown_ids"] == [1000]
    assert repl.attrs_fn(s)["unknown_ids"] == [1000]


def test_consumable_alert_sensors_mixed_known_and_unknown() -> None:
    """A real alert alongside an unknown id still raises, and names only the real one."""
    maint = _DESCS["maintenance_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})
    s.update_from_consumable_info({"1": {"1": [2, 1000], "2": []}})

    assert maint.value_fn(s) is True
    assert maint.attrs_fn(s)["items"] == ["dust filter"]
    assert maint.attrs_fn(s)["unknown_ids"] == [1000]


def test_consumable_alert_single_item_scalar_still_alerts() -> None:
    """A one-element repeated field arrives as a bare int; that must keep working."""
    repl = _DESCS["replacement_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})
    s.update_from_consumable_info({"1": {"1": [], "2": 8}})

    assert repl.value_fn(s) is True
    assert repl.attrs_fn(s)["items"] == ["dust bag"]
    assert repl.attrs_fn(s)["unknown_ids"] == []


# The envelope some firmware sends instead of the two id lists (#99, #199).
_CONSUMABLE_ENVELOPE = {
    "1": {"1": 1000, "2": 1000, "3": 1000, "5": 1000, "6": 1000},
    "2": 30000,
    "3": "v01.09.07.06",
}


def test_consumable_envelope_keeps_previous_alerts() -> None:
    """An envelope between two genuine answers must not clear a real alert (#199).

    A Flow (AX12, v01.09.07.06) alternates genuine answers with the envelope; each
    envelope overwrote the lists, so replacement_required flapped all day.
    """
    repl = _DESCS["replacement_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})
    s.update_from_consumable_info({"1": {"1": [], "2": 20}})
    assert repl.value_fn(s) is True

    s.update_from_consumable_info(_CONSUMABLE_ENVELOPE)

    assert s.replace_items == [20]
    assert repl.value_fn(s) is True
    assert repl.attrs_fn(s)["unknown_ids"] == []
    assert s.raw_consumable_info == _CONSUMABLE_ENVELOPE  # still visible in diagnostics


def test_consumable_envelope_first_leaves_lists_empty() -> None:
    """An envelope before any genuine answer raises nothing and reports no phantom id."""
    maint = _DESCS["maintenance_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})
    s.update_from_consumable_info(_CONSUMABLE_ENVELOPE)

    assert s.maintain_items == [] and s.replace_items == []
    assert maint.value_fn(s) is False
    assert maint.attrs_fn(s)["unknown_ids"] == []


def test_consumable_empty_answer_still_clears() -> None:
    """A genuine empty answer is not the envelope: it clears a resolved alert."""
    s = NarwalState()
    s.update_from_consumable_info({"1": {"1": [2], "2": [8]}})
    s.update_from_consumable_info({"1": {}})
    assert s.maintain_items == [] and s.replace_items == []


def test_packed_list_misread_as_message_is_decoded() -> None:
    """bbp reads the packed bytes 08 0A ([8, 10]) as the message {"1": 10} (#199)."""
    maint = _DESCS["maintenance_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})
    s.update_from_consumable_info({"1": {"1": {"1": 10}, "2": ""}})

    assert s.maintain_items == [8, 10]
    assert s.replace_items == [20]
    assert maint.attrs_fn(s)["items"] == ["side distance sensor", "anti-winding brush"]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ({"1": 10}, [8, 10]),
        ({"1": [10, 20]}, [8, 10, 8, 20]),  # bytes 08 0A 08 14
        ({"2": 300}, [16, 300]),  # multi-byte varint value
        ({"1": {"1": 5}}, []),  # a real nested message is not guessed at
        ({"1": "text"}, []),
        ({"1": -1}, []),
    ],
)
def test_enum_int_list_reencodes_misread_message(message, expected) -> None:
    from narwal_client.models import _enum_int_list

    assert _enum_int_list(message) == expected


def test_station_problem_sensors_belong_to_dock_device() -> None:
    """Station hardware problem sensors are grouped under the dock device."""
    dock_sensor = NarwalDockBinarySensor(_coordinator(), _DESCS["clean_water_tank"])
    robot_sensor = NarwalBinarySensor(_coordinator(), _DESCS["maintenance_required"])

    assert _DESCS["clean_water_tank"].dock_device
    assert dock_sensor._attr_unique_id == "test_device_clean_water_tank"
    assert dock_sensor._attr_device_info["identifiers"] == {
        ("narwal", "test_device_dock")
    }
    assert dock_sensor._attr_device_info["via_device"] == ("narwal", "test_device")
    assert not _DESCS["maintenance_required"].dock_device
    assert robot_sensor._attr_device_info["identifiers"] == {("narwal", "test_device")}


def test_station_value_sensors_belong_to_dock_device() -> None:
    """Station consumable value sensors are grouped under the dock device."""
    dock_sensor = NarwalDockSensor(_coordinator(), _SENSOR_DESCS["detergent_remaining"])
    robot_sensor = NarwalSensor(_coordinator(), _SENSOR_DESCS["battery"])

    assert _SENSOR_DESCS["detergent_remaining"].dock_device
    assert dock_sensor._attr_unique_id == "test_device_detergent_remaining"
    assert dock_sensor._attr_device_info["identifiers"] == {
        ("narwal", "test_device_dock")
    }
    assert dock_sensor._attr_device_info["via_device"] == ("narwal", "test_device")
    assert not _SENSOR_DESCS["battery"].dock_device
    assert robot_sensor._attr_device_info["identifiers"] == {("narwal", "test_device")}


def test_tank_problem_states() -> None:
    """Tank/bag sensors: None until reported, ok at value 1, problem at ≥2."""
    cw = _DESCS["clean_water_tank"].value_fn
    sb = _DESCS["station_bag"].value_fn
    assert cw(NarwalState()) is None  # not reported -> unavailable
    s = NarwalState()
    s.update_from_base_status({"23": 1, "39": 1})  # both ok
    assert cw(s) is False
    assert sb(s) is False
    s.update_from_base_status({"23": 2, "39": 3})  # EMPTY / SUGGEST_REPLACE
    assert cw(s) is True
    assert sb(s) is True


def test_unspecified_is_not_a_problem() -> None:
    """Value 0 (UNSPECIFIED) must not read as a problem."""
    fn = _DESCS["sewage_tank"].value_fn
    s = NarwalState()
    s.update_from_base_status({"24": 0})
    assert fn(s) is False
