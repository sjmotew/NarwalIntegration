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
