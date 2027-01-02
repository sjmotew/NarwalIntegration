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


# base_status of a Freo 20 stuck mid-clean (#212): field 1 empty, the fault is
# carried by the paused clean task in field 48.
_STUCK_FREO20 = {
    "1": {},
    "3": {"1": 5, "2": 1, "6": 7, "14": 1},
    "47": 2,
    "48": {
        "1": [
            {
                "1": 1,
                "2": {"1": 2, "2": 36765745, "3": "机器人被抱起悬空"},
                "5": {"1": {"1": 4, "2": 2}},
            },
            {"2": {}, "10": {}},
        ]
    },
}


def test_pause_fault_in_field_48_turns_the_error_sensor_on() -> None:
    """A paused task with a fault code in field 48 raises the error sensor (#212)."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status(_STUCK_FREO20)
    assert s.has_error is False  # field 1 stayed empty; commands are not blocked
    assert desc.value_fn(s) is True
    attrs = desc.attrs_fn(s)
    assert attrs["codes"] == [0x02310031]
    assert attrs["codes_hex"] == ["0x02310031"]
    assert attrs["detail"] == "机器人被抱起悬空"
    assert attrs["source"] == "paused_task"
    assert attrs["level"] == 2
    assert "pause_reason" not in attrs
    assert "code=36765745" in attrs["help_url"]


def test_pause_fault_clears_when_field_48_drops_it() -> None:
    """Resuming or ending the task drops the fault, and the sensor goes off."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status(_STUCK_FREO20)
    assert desc.value_fn(s) is True
    s.update_from_base_status({"1": {}, "3": {"1": 4}, "48": {"1": [{"2": {}, "10": {}}]}})
    assert desc.value_fn(s) is False
    s.update_from_base_status(_STUCK_FREO20)
    s.update_from_base_status({"2": 0})  # field 48 omitted entirely
    assert desc.value_fn(s) is False
    assert s.pause_fault_code == 0


@pytest.mark.parametrize("level", [1, 3])
def test_user_pause_and_dock_drying_pause_are_not_faults(level: int) -> None:
    """Level 1 (user pause, Flow) and 3 (dust-bag drying paused, #128) stay quiet."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status(
        {"1": {}, "48": {"1": {"1": 1, "2": {"1": level, "2": 36765745}, "10": {}}}}
    )
    assert desc.value_fn(s) is False


def test_paused_task_without_a_code_is_not_a_fault() -> None:
    """A pause level with no identity code is a plain pause."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status({"1": {}, "48": {"1": {"1": 1, "2": {"1": 2}, "5": {}}}})
    assert desc.value_fn(s) is False


def test_field_1_fault_gets_hex_codes_and_source() -> None:
    """A field 1 fault keeps its attributes and gains the hex code (#166)."""
    desc = _DESCS["error"]
    s = NarwalState()
    s.update_from_base_status({"1": {"1": 36765697, "2": 2, "3": "Robot Perception System Error!"}})
    attrs = desc.attrs_fn(s)
    assert attrs["codes_hex"] == ["0x02310001"]
    assert attrs["source"] == "error_code"
    assert attrs["detail"] == "Robot Perception System Error!"
    assert s.has_error is True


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


def _consumable_wire(maintain: bytes = b"", replace: bytes = b"") -> bytes:
    """Encode {1: {1: <maintain field bytes>, 2: <replace field bytes>}}."""
    inner = maintain + replace
    return bytes([0x0A, len(inner)]) + inner


# Fields as the robot sends them: tag, then a packed list or a single varint.
_PACKED_MAINTAIN_8_10 = bytes([0x0A, 0x02, 0x08, 0x0A])  # bbp: {"1": 10}
_PACKED_REPLACE_20 = bytes([0x12, 0x01, 0x14])  # bbp: ""
_ENVELOPE_WIRE = (
    bytes([0x0A, 0x0F])
    + bytes([0x08, 0xE8, 0x07, 0x10, 0xE8, 0x07, 0x18, 0xE8, 0x07,
             0x28, 0xE8, 0x07, 0x30, 0xE8, 0x07])
    + bytes([0x10, 0xB0, 0xEA, 0x01])  # 2: 30000
    + bytes([0x1A, 0x03]) + b"v01"  # 3: firmware string
)


def test_packed_list_misread_as_message_is_read_from_the_wire() -> None:
    """The robot's bytes 08 0A are [8, 10]; bbp reads them as {"1": 10} (#199)."""
    maint = _DESCS["maintenance_required"]
    s = NarwalState()
    s.update_from_base_status({"2": 0})
    s.update_from_consumable_info(
        {"1": {"1": {"1": 10}, "2": ""}},
        _consumable_wire(_PACKED_MAINTAIN_8_10, _PACKED_REPLACE_20),
    )

    assert s.maintain_items == [8, 10]
    assert s.replace_items == [20]
    assert maint.attrs_fn(s)["items"] == ["side distance sensor", "anti-winding brush"]


def test_envelope_bytes_keep_previous_alerts() -> None:
    s = NarwalState()
    s.update_from_consumable_info({}, _consumable_wire(b"", _PACKED_REPLACE_20))
    s.update_from_consumable_info(_CONSUMABLE_ENVELOPE, _ENVELOPE_WIRE)
    assert s.replace_items == [20]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # bbp can read 15 01 02 03 04 as a fixed32 field; the wire says [21, 1, 2, 3, 4].
        (_consumable_wire(b"", bytes([0x12, 0x05, 0x15, 0x01, 0x02, 0x03, 0x04])),
         ([], [21, 1, 2, 3, 4])),
        (_consumable_wire(b"", bytes([0x10, 0x08])), ([], [8])),  # single scalar
        (_consumable_wire(bytes([0x0A, 0x02, 0x81, 0x01])), ([129], [])),  # 2-byte id
        (bytes([0x0A, 0x00]), ([], [])),  # {1: {}}: nothing due
        (_ENVELOPE_WIRE, None),
        (bytes([0x08, 0x03]), None),  # a result code, not a data answer
        (b"", None),
        (bytes([0x0A, 0x05, 0x12, 0x09, 0x01]), None),  # truncated
    ],
)
def test_consumable_lists_from_wire(raw, expected) -> None:
    from narwal_client.models import consumable_lists_from_wire

    assert consumable_lists_from_wire(raw) == expected


def test_result_code_answer_keeps_previous_alerts() -> None:
    """A result-code answer used to clear both lists; with the bytes it does not."""
    s = NarwalState()
    s.update_from_consumable_info({}, _consumable_wire(b"", _PACKED_REPLACE_20))
    s.update_from_consumable_info({"1": 3}, bytes([0x08, 0x03]))
    assert s.replace_items == [20]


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


# status/time_line_status pushes from a CX7 fault (#166, discussion #164): the job
# closing on the fault, a completed job, and one stopped from the app.
_TIMELINE_CLOSE_FAULT = bytes.fromhex(
    "0ae70108e5a2d18aaaa9eff3181006280732d201088180c41110021ac8010ae99499e8afafe7a0813a307830323331303030310ae7ad89e7baa73a4572726f7220e7baa7e588ab0ae59f9f3ae69cbae599a8e4baba2de6849fe79fa5e5ba94e794a80ae88a82e782b93ae4b8bbe68ea7e69dbf2070657263657074696f6e206e6f64650ae58e9fe59ba03a526f626f742050657263657074696f6e2053797374656d204572726f72210a5be5ba94e794a8e7b3bbe7bb9fe99499e8afafe79a84e58e9fe59ba05d3ae38090e6849fe79fa5e7b1bbe7b3bbe7bb9fe680a7e99499e8afafe3809138014003"
)
_TIMELINE_CLOSE_DONE = bytes.fromhex("0a1408e0c194b7a0ffeef31810062801320038014003")
_TIMELINE_CLOSE_APP = bytes.fromhex("0a1408e8c49ff69ffaeef31810062809320038014003")
_TIMELINE_MID_JOB = bytes.fromhex("0ae70108aecb8cbca8a9eff31810041a02081732d201088180c41110021ac8010ae99499e8afafe7a0813a307830323331303030310ae7ad89e7baa73a4572726f7220e7baa7e588ab0ae59f9f3ae69cbae599a8e4baba2de6849fe79fa5e5ba94e794a80ae88a82e782b93ae4b8bbe68ea7e69dbf2070657263657074696f6e206e6f64650ae58e9fe59ba03a526f626f742050657263657074696f6e2053797374656d204572726f72210a5be5ba94e794a8e7b3bbe7bb9fe99499e8afafe79a84e58e9fe59ba05d3ae38090e6849fe79fa5e7b1bbe7b3bbe7bb9fe680a7e99499e8afafe380914002")


def _timeline(state: NarwalState, payload: bytes) -> None:
    import blackboxprotobuf

    decoded, _ = blackboxprotobuf.decode_message(payload)
    state.update_from_timeline_status(decoded)


@pytest.mark.parametrize(
    ("payload", "reason", "label"),
    [
        (_TIMELINE_CLOSE_FAULT, 7, "fault"),
        (_TIMELINE_CLOSE_DONE, 1, "completed"),
        (_TIMELINE_CLOSE_APP, 9, "stopped_from_app"),
    ],
)
def test_timeline_close_reason_reaches_the_error_attributes(
    payload: bytes, reason: int, label: str
) -> None:
    s = NarwalState()
    s.update_from_base_status(_STUCK_FREO20)
    _timeline(s, payload)
    assert s.timeline_end_reason == reason
    assert _DESCS["error"].attrs_fn(s)["end_reason"] == label


def test_timeline_reason_clears_when_the_next_job_starts() -> None:
    s = NarwalState()
    s.update_from_base_status(_STUCK_FREO20)
    _timeline(s, _TIMELINE_CLOSE_FAULT)
    _timeline(s, _TIMELINE_MID_JOB)
    assert s.timeline_end_reason == 0
    assert "end_reason" not in _DESCS["error"].attrs_fn(s)
    s.update_from_timeline_status({})  # malformed push changes nothing
    s.update_from_timeline_status({"1": "x"})
    assert s.timeline_end_reason == 0


# Station tank faults of a Freo Z10 Ultra (CX4, fw v01.07.01.02) during a mop wash,
# reduced to the fields that matter here (#77).
def _tank_fault(code: int, **fields: object) -> dict[str, object]:
    return {
        "1": {},
        "3": {"1": 5, "2": 1, "6": 4},
        "23": 1,
        "24": 1,
        "48": {"1": {"1": 1, "2": {"1": 2, "2": code, "3": "tank fault"}, "5": {}}},
        **fields,
    }


_RESUMED = {"1": {}, "3": {"1": 5, "6": 4}, "23": 1, "24": 1, "48": {"1": {"5": {}}}}


@pytest.mark.parametrize("where", ["field_1", "field_48"])
@pytest.mark.parametrize(
    ("code", "sensor", "other"),
    [
        (0x01010034, "clean_water_tank", "sewage_tank"),  # name only, not recorded
        (0x01010035, "clean_water_tank", "sewage_tank"),  # name only, not recorded
        (0x01010036, "sewage_tank", "clean_water_tank"),
        (0x01010037, "clean_water_tank", "sewage_tank"),
    ],
)
def test_tank_fault_code_turns_its_sensor_on(
    code: int, sensor: str, other: str, where: str
) -> None:
    """Fields 23 and 24 read OK, the fault code alone names the tank (#77)."""
    s = NarwalState()
    if where == "field_1":
        s.update_from_base_status({"1": {"1": code, "2": 2}, "23": 1, "24": 1})
    else:
        s.update_from_base_status(_tank_fault(code))
    assert _DESCS[sensor].value_fn(s) is True
    assert _DESCS[other].value_fn(s) is False


def test_clean_water_fault_sequence_clears_with_field_48() -> None:
    """The recorded order: the sensor stays on until the paused task drops the fault."""
    code = 0x01010037
    fn = _DESCS["clean_water_tank"].value_fn
    s = NarwalState()
    s.update_from_base_status({"1": {}, "23": 2, "24": 1})
    assert fn(s) is True
    s.update_from_base_status({"1": {"1": code, "2": 2}, "23": 2, "24": 1})
    assert fn(s) is True
    s.update_from_base_status(_tank_fault(code, **{"1": {"1": code, "2": 2}}))
    assert fn(s) is True
    s.update_from_base_status(_tank_fault(code))  # only field 48 still reports it
    assert fn(s) is True
    s.update_from_base_status(_RESUMED)
    assert fn(s) is False


def test_sewage_sensor_stays_on_until_field_48_clears() -> None:
    """Field 24 recovers first; the sensor goes off when the job resumes."""
    code = 0x01010036
    fn = _DESCS["sewage_tank"].value_fn
    s = NarwalState()
    s.update_from_base_status(_tank_fault(code, **{"24": 2}))
    assert fn(s) is True
    s.update_from_base_status(_tank_fault(code))
    assert fn(s) is True
    s.update_from_base_status(_RESUMED)
    assert fn(s) is False


def test_other_faults_leave_the_tank_sensors_alone() -> None:
    """A lifted robot (#212) is not a tank problem, and an unreported tank stays unknown."""
    s = NarwalState()
    s.update_from_base_status(_STUCK_FREO20)
    assert _DESCS["clean_water_tank"].value_fn(s) is None
    assert _DESCS["sewage_tank"].value_fn(s) is None
    s.update_from_base_status({**_STUCK_FREO20, "23": 1, "24": 1})
    assert _DESCS["clean_water_tank"].value_fn(s) is False
    assert _DESCS["sewage_tank"].value_fn(s) is False
