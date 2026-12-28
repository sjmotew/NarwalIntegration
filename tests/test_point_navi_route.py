"""Planned go-to-point route: status/point_navi_plan_traj decoding and drawing."""

from __future__ import annotations

import io
import struct
import zlib

from PIL import Image

from narwal_client.map_renderer import (
    PLANNED_PATH_COLOR,
    render_base_map,
    render_overlay,
)
from narwal_client.models import parse_point_navi_plan


def _f(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def test_decodes_float_points_and_omitted_zeros() -> None:
    # Captured shape (Flow 2 v01.10.31.07): {1: [{1: x, 2: y}, ...]} as fixed32.
    plan = parse_point_navi_plan(
        {"1": [{"1": _f(0.04), "2": _f(0.24)}, {"2": _f(-4.1)}, {"1": _f(14.11), "2": _f(-4.1)}]}
    )
    assert plan[0] == (pytest_approx(0.04), pytest_approx(0.24))
    assert plan[1] == (0.0, pytest_approx(-4.1))
    assert plan[2] == (pytest_approx(14.11), pytest_approx(-4.1))


def test_single_point_and_garbage() -> None:
    assert parse_point_navi_plan({"1": {"1": _f(1.0), "2": _f(2.0)}}) == ((1.0, 2.0),)
    assert parse_point_navi_plan({}) == ()
    assert parse_point_navi_plan({"1": "x"}) == ()
    assert parse_point_navi_plan({"1": [{"1": "bad"}]}) == ()


def pytest_approx(value: float):
    import pytest

    return pytest.approx(value, abs=1e-4)


def _base():
    width = height = 40
    raw = b"".join(bytes([0x80, 0x02]) for _ in range(width * height))
    return render_base_map(zlib.compress(raw), width, height), height


def _pixels(png: bytes) -> list:
    return list(Image.open(io.BytesIO(png)).convert("RGB").getdata())


def test_route_is_drawn_only_when_given() -> None:
    base, height = _base()
    plain = _pixels(render_overlay(base, height))
    assert plain == _pixels(render_overlay(base, height, planned_path=[]))
    routed = _pixels(
        render_overlay(base, height, planned_path=[(5.0, 5.0), (30.0, 5.0), (30.0, 30.0)])
    )
    changed = [b for a, b in zip(plain, routed, strict=True) if a != b]
    assert len(changed) > 50
    assert PLANNED_PATH_COLOR[:3] in changed  # dashes and target dot


def test_camera_draws_the_route_only_during_a_trip() -> None:
    import tests.ha_stubs

    tests.ha_stubs.install()
    from custom_components.narwal.camera import _planned_path_grid
    from narwal_client.const import WorkingStatus
    from narwal_client.models import MapData, NarwalState

    static_map = MapData(width=100, height=200, origin_x=-42, origin_y=-139, compressed_map=b"\x01")
    state = NarwalState(working_status=WorkingStatus.TELECONTROL)
    state.point_navi_plan = ((0.0, 0.0), (36.0, 23.0))
    assert _planned_path_grid(state, static_map) == ((42.0, 139.0), (78.0, 162.0))

    state.working_status = WorkingStatus.STANDBY
    assert _planned_path_grid(state, static_map) == ()
    state.working_status = WorkingStatus.CLEANING
    assert _planned_path_grid(state, static_map) == ()


async def test_finished_trip_route_is_dropped_before_joystick() -> None:
    """A later joystick session also reports TELECONTROL; the old route must not return."""
    from unittest.mock import patch

    from narwal_client.client import NarwalClient
    from narwal_client.const import WorkingStatus
    from narwal_client.protocol import build_frame

    client = NarwalClient("127.0.0.1")
    client.state.working_status = WorkingStatus.TELECONTROL
    client.state.point_navi_plan = ((1.0, 2.0), (3.0, 4.0))
    client.state.working_status = WorkingStatus.STANDBY
    frame = build_frame(client._full_topic("upgrade/upgrade_status"), b"x")
    with patch.object(client, "_decode_protobuf", return_value={}):
        await client._handle_message(frame)
    assert client.state.point_navi_plan == ()

    client.state.working_status = WorkingStatus.TELECONTROL
    with patch.object(client, "_decode_protobuf", return_value={}):
        await client._handle_message(frame)
    assert client.state.point_navi_plan == ()


async def test_stop_and_new_target_clear_the_route() -> None:
    from unittest.mock import AsyncMock

    from narwal_client.client import NarwalClient
    from narwal_client.const import WorkingStatus
    from narwal_client.models import CommandResponse, MapData

    client = NarwalClient("127.0.0.1")
    client.send_command = AsyncMock(return_value=CommandResponse(result_code=1))
    client.state.point_navi_plan = ((1.0, 2.0),)
    await client.stop_point_navigation()
    assert client.state.point_navi_plan == ()

    client.state.working_status = WorkingStatus.DOCKED
    client.fetch_map = AsyncMock(
        return_value=MapData(width=100, height=200, origin_x=0, origin_y=0, compressed_map=b"\x01")
    )
    client.state.point_navi_plan = ((1.0, 2.0),)
    await client.go_to_point(10.0, 10.0)
    assert client.state.point_navi_plan == ()


async def test_route_sent_before_telecontrol_status_is_kept() -> None:
    """The robot can send the route before the status; it must survive (review 5062058271)."""
    from unittest.mock import patch

    from narwal_client import client as client_mod
    from narwal_client.client import NarwalClient
    from narwal_client.const import WorkingStatus
    from narwal_client.protocol import build_frame

    client = NarwalClient("127.0.0.1")
    client.state.working_status = WorkingStatus.DOCKED
    plan_frame = build_frame(client._full_topic(client_mod.TOPIC_POINT_NAVI_PLAN), b"x")
    other = build_frame(client._full_topic("upgrade/upgrade_status"), b"x")
    route = ((1.0, 2.0), (3.0, 4.0))
    with patch.object(client, "_decode_protobuf", return_value={}), patch.object(
        client_mod, "parse_point_navi_plan", return_value=route
    ):
        await client._handle_message(plan_frame)
        assert client.state.point_navi_plan == route
        await client._handle_message(other)
        assert client.state.point_navi_plan == route
        client.state.working_status = WorkingStatus.TELECONTROL
        await client._handle_message(other)
        assert client.state.point_navi_plan == route
        client.state.working_status = WorkingStatus.STANDBY
        await client._handle_message(other)
        assert client.state.point_navi_plan == ()


async def test_unconfirmed_route_expires() -> None:
    from unittest.mock import patch

    from narwal_client import client as client_mod
    from narwal_client.client import NarwalClient
    from narwal_client.const import WorkingStatus
    from narwal_client.protocol import build_frame

    client = NarwalClient("127.0.0.1")
    client.state.working_status = WorkingStatus.STANDBY
    client.state.point_navi_plan = ((1.0, 2.0),)
    client._point_navi_plan_at = (
        client_mod.time.monotonic() - client_mod.POINT_NAVI_PLAN_UNCONFIRMED_HOLD - 1
    )
    frame = build_frame(client._full_topic("upgrade/upgrade_status"), b"x")
    with patch.object(client, "_decode_protobuf", return_value={}):
        await client._handle_message(frame)
    assert client.state.point_navi_plan == ()
