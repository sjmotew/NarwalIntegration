"""Tests for narwal_client.map_renderer — render_base_map and render_overlay.

Covers MAP-01 (map rendering pipeline) validation gaps:
  - render_base_map returns valid PIL Image with rooms and dock
  - render_base_map handles empty/missing grid data gracefully
  - render_overlay returns valid PNG bytes with trail and robot
"""

from __future__ import annotations

import io
import math
import zlib

import pytest

from narwal_client.map_renderer import (
    MAP_RENDER_SCALE,
    OBSTACLE_COLOR_DEFAULT,
    OBSTACLE_COLORS,
    _rotated_box,
    _scaled_coord,
    _transform_point,
    calibration_points,
    render_base_map,
    render_map_png,
    render_overlay,
    room_extents,
    room_outlines,
)
from narwal_client.models import ObstacleInfo


def _make_compressed_grid(width: int, height: int, fill_value: int = 0) -> bytes:
    """Create a compressed map grid with all pixels set to fill_value.

    Builds a protobuf-style packed varint field (field 1, wire type 2)
    containing width*height varint-encoded pixel values.
    """
    return _make_compressed_pixels([fill_value] * (width * height))


def _make_compressed_pixels(pixels: list[int]) -> bytes:
    """Create a compressed map grid from an explicit list of pixel values."""
    raw_varints = bytearray()
    for val in pixels:
        while val > 0x7F:
            raw_varints.append((val & 0x7F) | 0x80)
            val >>= 7
        raw_varints.append(val & 0x7F)

    length = len(raw_varints)
    length_varint = bytearray()
    v = length
    while v > 0x7F:
        length_varint.append((v & 0x7F) | 0x80)
        v >>= 7
    length_varint.append(v & 0x7F)

    data = bytes([0x0A]) + bytes(length_varint) + bytes(raw_varints)
    return zlib.compress(data)


def _make_room_grid(width: int, height: int, room_id: int = 1) -> bytes:
    """Create a compressed grid where all pixels belong to a specific room.

    Pixel value encoding: room_id << 8 | pixel_type.
    pixel_type 0x00 = floor (no wall flag).
    """
    pixel_value = (room_id << 8) | 0x00
    return _make_compressed_grid(width, height, fill_value=pixel_value)


class TestRenderBaseMap:
    """Tests for render_base_map() — static floor plan rendering."""

    def test_returns_pil_image_with_rooms(self) -> None:
        """Given valid MapData with rooms and grid data, returns a PIL Image."""
        from PIL import Image

        width, height = 20, 20
        compressed = _make_room_grid(width, height, room_id=1)

        result = render_base_map(
            compressed, width, height,
            room_names={1: "Kitchen"},
        )

        assert result is not None
        assert isinstance(result, Image.Image)
        assert result.size == (width * MAP_RENDER_SCALE, height * MAP_RENDER_SCALE)
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0))[3] == 255

    def test_scaled_coordinate_is_clamped_to_image_edge(self) -> None:
        """Fractional coordinates in the last grid cell remain visible."""
        assert _scaled_coord(29.9, MAP_RENDER_SCALE, 90) == 89

    def test_with_dock_position(self) -> None:
        """Given MapData with dock_x/dock_y, render_base_map includes dock."""
        from PIL import Image

        width, height = 30, 30
        compressed = _make_room_grid(width, height, room_id=2)

        result = render_base_map(
            compressed, width, height,
            dock_x=15.0, dock_y=15.0,
        )

        assert result is not None
        assert isinstance(result, Image.Image)
        dock_px_y = height - 1 - 15
        dock_px = int(round(15 * MAP_RENDER_SCALE + (MAP_RENDER_SCALE / 2)))
        dock_py = int(round(dock_px_y * MAP_RENDER_SCALE + (MAP_RENDER_SCALE / 2)))
        region = [
            result.getpixel((x, y))[:3]
            for x in range(dock_px - 5, dock_px + 6)
            for y in range(dock_py - 5, dock_py + 6)
        ]
        assert any(r > 200 and g > 200 and b > 200 for r, g, b in region)

    def test_empty_compressed_data(self) -> None:
        """Given empty compressed data, returns None gracefully."""
        result = render_base_map(b"", 100, 100)
        assert result is None

    def test_zero_dimensions(self) -> None:
        """Given zero width/height, returns None."""
        compressed = _make_room_grid(10, 10)
        assert render_base_map(compressed, 0, 100) is None
        assert render_base_map(compressed, 100, 0) is None

    def test_no_room_names(self) -> None:
        """render_base_map works without room_names (no labels drawn)."""
        from PIL import Image

        width, height = 15, 15
        compressed = _make_room_grid(width, height, room_id=3)

        result = render_base_map(compressed, width, height)
        assert result is not None
        assert isinstance(result, Image.Image)


class TestRenderOverlay:
    """Tests for render_overlay() — robot + trail on cached base map."""

    def _make_base_image(self, width: int = 30, height: int = 30):
        """Create a simple base PIL Image for overlay tests."""
        from PIL import Image
        return Image.new("RGB", (width, height), (100, 100, 100))

    def test_returns_png_bytes(self) -> None:
        """render_overlay returns valid PNG bytes."""
        base = self._make_base_image()
        result = render_overlay(
            base, height=30,
            robot_x=15.0, robot_y=15.0,
            robot_heading=90.0,
        )

        assert isinstance(result, bytes)
        assert len(result) > 0
        assert result[:8] == b"\x89PNG\r\n\x1a\n"

    def test_with_trail(self) -> None:
        """render_overlay draws native trajectory positions as line segments."""
        base = self._make_base_image(width=50, height=50)
        trail = [(10.0, 10.0), (20.0, 20.0), (30.0, 30.0)]

        result = render_overlay(
            base, height=50,
            robot_x=30.0, robot_y=30.0,
            trail=trail,
        )

        assert isinstance(result, bytes)
        assert result[:8] == b"\x89PNG\r\n\x1a\n"

    def test_draws_long_continuous_trail_segments(self) -> None:
        """Sparse native samples can describe a full cleaning pass."""
        from PIL import Image

        base = self._make_base_image(width=120, height=120)
        trail = [(12.0, 99.0), (88.0, 99.0), (88.0, 21.0)]

        png = render_overlay(base, height=120, trail=trail)

        with Image.open(io.BytesIO(png)) as image:
            assert image.getpixel((50, 20)) != base.getpixel((50, 20))
            assert image.getpixel((88, 60)) != base.getpixel((88, 60))

    @pytest.mark.parametrize("gap", [(float("nan"), float("nan")), (-1.0, 99.0)])
    def test_does_not_connect_trail_across_a_gap(self, gap: tuple[float, float]) -> None:
        """A native break or out-of-bounds sample separates two visible runs."""
        from PIL import Image

        base = self._make_base_image(width=120, height=120)
        trail = [(12.0, 99.0), (20.0, 99.0), gap, (88.0, 99.0), (96.0, 99.0)]

        png = render_overlay(base, height=120, trail=trail)

        with Image.open(io.BytesIO(png)) as image:
            assert image.getpixel((16, 20)) != base.getpixel((16, 20))
            assert image.getpixel((50, 20)) == base.getpixel((50, 20))
            assert image.getpixel((92, 20)) != base.getpixel((92, 20))

    def test_no_robot_position(self) -> None:
        """render_overlay works with no robot position (trail only or empty)."""
        base = self._make_base_image()
        result = render_overlay(base, height=30)

        assert isinstance(result, bytes)
        assert result[:8] == b"\x89PNG\r\n\x1a\n"

    def test_unsupported_rotation_uses_unrotated_transform(self) -> None:
        """Bitmap and overlay points share the same fallback rotation."""
        assert _transform_point(5, 10, 30, 20, 45, 1.0) == (5, 10)

    def test_does_not_modify_base(self) -> None:
        """render_overlay does not mutate the base image."""
        base = self._make_base_image()
        original_pixel = base.getpixel((15, 15))

        render_overlay(
            base, height=30,
            robot_x=15.0, robot_y=15.0,
        )

        assert base.getpixel((15, 15)) == original_pixel

    def test_full_pipeline_base_then_overlay(self) -> None:
        """End-to-end: render_base_map then render_overlay produces valid PNG."""
        width, height = 40, 40
        compressed = _make_room_grid(width, height, room_id=1)

        base = render_base_map(
            compressed, width, height,
            dock_x=20.0, dock_y=20.0,
            room_names={1: "Living Room"},
        )
        assert base is not None

        trail = [(18.0, 18.0), (22.0, 22.0), (25.0, 20.0)]
        png = render_overlay(
            base, height=height,
            robot_x=25.0, robot_y=20.0,
            robot_heading=45.0,
            trail=trail,
        )

        assert isinstance(png, bytes)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        from PIL import Image
        img = Image.open(io.BytesIO(png))
        assert img.size == (width * MAP_RENDER_SCALE, height * MAP_RENDER_SCALE)


class TestRenderMapPng:
    """Tests for the one-shot map rendering path."""

    def test_room_pixels_are_opaque_rgba(self) -> None:
        """Room colors match the RGBA image mode."""
        from PIL import Image

        width, height = 10, 10
        compressed = _make_room_grid(width, height, room_id=1)

        png = render_map_png(zlib.decompress(compressed), width, height)
        image = Image.open(io.BytesIO(png))

        assert image.mode == "RGBA"
        assert image.getpixel((0, 0))[3] == 255


class TestObstacleRendering:
    """Tests for obstacle rendering on base map."""

    def test_render_base_map_with_obstacles(self) -> None:
        """render_base_map with obstacles draws rectangles at correct grid positions."""
        from PIL import Image

        width, height = 50, 50
        compressed = _make_room_grid(width, height, room_id=1)
        obstacles = [
            ObstacleInfo(id=1, type_id=14, center_x=5.0, center_y=5.0, width=6.0, height=4.0),
        ]
        result = render_base_map(
            compressed, width, height,
            obstacles=obstacles, origin_x=0, origin_y=0,
        )
        assert result is not None
        assert isinstance(result, Image.Image)
        assert result.size == (width * MAP_RENDER_SCALE, height * MAP_RENDER_SCALE)

    @staticmethod
    def _outline_extent(angle: float) -> tuple[int, int]:
        """Render one wide, flat box and return the (width, height) of its outline."""
        width, height = 60, 60
        compressed = _make_room_grid(width, height, room_id=1)
        obstacles = [
            ObstacleInfo(
                id=1, type_id=14, center_x=30.0, center_y=30.0,
                width=20.0, height=4.0, angle=angle,
            ),
        ]
        image = render_base_map(
            compressed, width, height,
            obstacles=obstacles, origin_x=0, origin_y=0,
            show_obstacle_labels=False, show_room_labels=False, show_dock=False,
        )
        assert image is not None
        color = OBSTACLE_COLORS[14]
        pixels = [
            (x, y)
            for y in range(image.height)
            for x in range(image.width)
            if image.getpixel((x, y))[:3] == color
        ]
        assert pixels, "obstacle outline not drawn"
        xs = [x for x, _ in pixels]
        ys = [y for _, y in pixels]
        return max(xs) - min(xs), max(ys) - min(ys)

    def test_unrotated_obstacle_is_drawn_wide(self) -> None:
        """A 20x4 box at 0 degrees is wider than it is tall."""
        w, h = self._outline_extent(0.0)
        assert w > 3 * h

    @pytest.mark.parametrize("angle", [90.0, -90.0, 270.0])
    def test_right_angle_obstacle_is_drawn_tall(self, angle: float) -> None:
        """ObstacleInfo.angle turns the box: a 20x4 box at 90 degrees is tall (#216)."""
        w, h = self._outline_extent(angle)
        assert h > 3 * w

    def test_rotated_box_quarter_turn_swaps_extents(self) -> None:
        corners = _rotated_box(100, 100, 10, 2, 90.0)
        xs = [x for x, _ in corners]
        ys = [y for _, y in corners]
        assert max(xs) - min(xs) == pytest.approx(4)
        assert max(ys) - min(ys) == pytest.approx(20)

    def test_rotated_box_positive_angle_turns_clockwise_on_screen(self) -> None:
        """Positive = clockwise as seen, matching the app (#216, #230).

        Image Y points down, so the box's right-hand edge midpoint must move
        down the image (larger y) for a positive angle.
        """
        corners = _rotated_box(100, 100, 10, 2, 45.0)
        right_mid_y = (corners[1][1] + corners[2][1]) / 2
        assert right_mid_y > 100

    @pytest.mark.parametrize("angle", [None, math.inf, -math.inf, math.nan])
    def test_rotated_box_missing_or_non_finite_angle_is_unturned(
        self, angle: float | None
    ) -> None:
        corners = _rotated_box(100, 100, 10, 2, angle)
        assert corners == [(90, 98), (110, 98), (110, 102), (90, 102)]

    @pytest.mark.parametrize("angle", [math.inf, math.nan])
    def test_non_finite_angle_still_renders_map(self, angle: float) -> None:
        """A corrupt angle must not stop the whole map from rendering."""
        w, h = self._outline_extent(angle)
        assert w > 3 * h

    def test_obstacle_type_colors_exist(self) -> None:
        """OBSTACLE_COLORS dict has entries for all furniture enum types."""
        assert 2 in OBSTACLE_COLORS
        assert 4 in OBSTACLE_COLORS
        assert 14 in OBSTACLE_COLORS
        assert 28 in OBSTACLE_COLORS
        assert 33 in OBSTACLE_COLORS
        assert isinstance(OBSTACLE_COLOR_DEFAULT, tuple)
        assert len(OBSTACLE_COLOR_DEFAULT) == 3

    def test_obstacle_colors_are_distinct(self) -> None:
        """Different obstacle categories have distinct colors."""
        assert OBSTACLE_COLORS[2] != OBSTACLE_COLORS[14]
        assert OBSTACLE_COLORS[14] != OBSTACLE_COLORS[28]
        assert OBSTACLE_COLORS[28] != OBSTACLE_COLORS[2]

    def test_empty_obstacles_same_as_no_obstacles(self) -> None:
        """render_base_map with empty obstacles list produces same output as without."""
        width, height = 20, 20
        compressed = _make_room_grid(width, height, room_id=1)

        result_none = render_base_map(compressed, width, height, obstacles=None)
        result_empty = render_base_map(compressed, width, height, obstacles=[])

        assert result_none is not None
        assert result_empty is not None
        assert list(result_none.getdata()) == list(result_empty.getdata())

    def test_out_of_bounds_obstacles_skipped(self) -> None:
        """Obstacles with out-of-bounds coordinates are skipped (no crash)."""
        from PIL import Image

        width, height = 20, 20
        compressed = _make_room_grid(width, height, room_id=1)
        obstacles = [
            ObstacleInfo(id=1, type_id=14, center_x=500.0, center_y=500.0, width=6.0, height=4.0),
            ObstacleInfo(id=2, type_id=28, center_x=-100.0, center_y=-100.0, width=6.0, height=4.0),
        ]

        result = render_base_map(
            compressed, width, height,
            obstacles=obstacles, origin_x=0, origin_y=0,
        )
        assert result is not None
        assert isinstance(result, Image.Image)

    def test_obstacle_modifies_image(self) -> None:
        """An in-bounds obstacle should change some pixels compared to no-obstacle render."""
        width, height = 40, 40
        compressed = _make_room_grid(width, height, room_id=1)

        result_without = render_base_map(compressed, width, height)
        result_with = render_base_map(
            compressed, width, height,
            obstacles=[
                ObstacleInfo(
                    id=1,
                    type_id=2,
                    center_x=20.0,
                    center_y=20.0,
                    width=10.0,
                    height=10.0,
                )
            ],
            origin_x=0, origin_y=0,
        )

        assert result_without is not None
        assert result_with is not None
        assert list(result_without.getdata()) != list(result_with.getdata())


class TestCalibrationPoints:
    """calibration_points() must describe where render_overlay really draws."""

    @staticmethod
    def _affine(points, grid_x: float, grid_y: float) -> tuple[float, float]:
        """Map a grid point to image pixels the way a map card does."""
        origin, right, up = (point["map"] for point in points)
        width = points[1]["vacuum"]["x"]
        height = points[2]["vacuum"]["y"]
        return (
            origin["x"] + (right["x"] - origin["x"]) * grid_x / width
            + (up["x"] - origin["x"]) * grid_y / height,
            origin["y"] + (right["y"] - origin["y"]) * grid_x / width
            + (up["y"] - origin["y"]) * grid_y / height,
        )

    @staticmethod
    def _drawn_robot_centre(png: bytes, base) -> tuple[float, float]:
        """Return the centre of the pixels render_overlay changed."""
        from PIL import Image, ImageChops

        drawn = Image.open(io.BytesIO(png)).convert("RGB")
        if drawn.size != base.size:
            base = base.resize(drawn.size)
        box = ImageChops.difference(drawn, base.convert("RGB")).getbbox()
        assert box is not None, "robot was not drawn"
        return ((box[0] + box[2] - 1) / 2, (box[1] + box[3] - 1) / 2)

    def test_identity_view(self) -> None:
        """Unrotated, unzoomed: grid origin sits in the bottom-left cell centre."""
        points = calibration_points(40, 60 * MAP_RENDER_SCALE, 40 * MAP_RENDER_SCALE)

        assert [point["vacuum"] for point in points] == [
            {"x": 0.0, "y": 0.0},
            {"x": 60.0, "y": 0.0},
            {"x": 0.0, "y": 40.0},
        ]
        assert points[0]["map"] == {"x": 1.5, "y": 118.5}
        assert points[1]["map"] == {"x": 181.5, "y": 118.5}
        assert points[2]["map"] == {"x": 1.5, "y": -1.5}

    def test_matches_drawn_robot_for_every_view(self) -> None:
        """For each rotation and zoom the calibrated point is the drawn robot."""
        from PIL import Image

        width, height = 60, 40
        grid_x, grid_y = 22.0, 14.0
        for rotation in (0, 90, 180, 270):
            for zoom in (1.0, 1.5):
                base = Image.new(
                    "RGB",
                    (width * MAP_RENDER_SCALE, height * MAP_RENDER_SCALE),
                    (100, 100, 100),
                )
                png = render_overlay(
                    base, height=height, robot_x=grid_x, robot_y=grid_y,
                    robot_heading=None, rotation_degrees=rotation, zoom=zoom,
                )
                rotated = base.rotate(-rotation, expand=True) if rotation else base
                if zoom > 1.0:
                    crop_w = int(rotated.width / zoom)
                    crop_h = int(rotated.height / zoom)
                    left = (rotated.width - crop_w) // 2
                    top = (rotated.height - crop_h) // 2
                    rotated = rotated.crop((left, top, left + crop_w, top + crop_h))
                drawn = self._drawn_robot_centre(png, rotated)
                expected = self._affine(
                    calibration_points(height, base.width, base.height, rotation, zoom),
                    grid_x,
                    grid_y,
                )
                assert abs(drawn[0] - expected[0]) <= 1.5, (rotation, zoom, drawn, expected)
                assert abs(drawn[1] - expected[1]) <= 1.5, (rotation, zoom, drawn, expected)

    def test_empty_map_has_no_division_by_zero(self) -> None:
        """A zero-height map still returns finite points."""
        points = calibration_points(0, 0, 0)

        assert len(points) == 3


class TestRoomExtents:
    """Tests for room_extents() — bounding box and floor centroid extraction."""

    def test_computes_bounds_including_walls_and_floor_centroid(self) -> None:
        """Bounds span all room pixels (floor + wall); centroid uses floor only."""
        width, height = 6, 6
        pixels = [0] * (width * height)
        for y in range(1, 5):
            for x in range(1, 5):
                is_wall = x in (1, 4) or y in (1, 4)
                pixels[y * width + x] = (1 << 8) | (0x10 if is_wall else 0x00)
        pixels[0 * width + 5] = (2 << 8) | 0x10
        pixels[0 * width + 0] = 0x20
        pixels[0 * width + 1] = 0x28

        extents = room_extents(_make_compressed_pixels(pixels), width, height)

        assert extents == {
            1: (2.5, 2.5, 1, 1, 4, 4),
            2: (5.0, 0.0, 5, 0, 5, 0),
        }

    def test_filters_by_requested_room_ids(self) -> None:
        """Only room_ids in the filter set are returned."""
        width, height = 4, 2
        pixels = [
            (1 << 8), (1 << 8), (2 << 8), (3 << 8),
            (1 << 8), (2 << 8), (2 << 8), (3 << 8),
        ]

        extents = room_extents(
            _make_compressed_pixels(pixels), width, height, room_ids={2}
        )

        assert list(extents) == [2]
        assert extents[2][:2] == pytest.approx((1.67, 0.67), abs=1e-2)
        assert extents[2][2:] == (1, 0, 2, 1)

    def test_handles_empty_or_invalid_inputs(self) -> None:
        """Empty bytes, zero dimensions, or empty filter return empty dict."""
        compressed = _make_room_grid(4, 4, room_id=1)

        assert room_extents(b"", 4, 4) == {}
        assert room_extents(compressed, 0, 4) == {}
        assert room_extents(compressed, 4, 0) == {}
        assert room_extents(compressed, 4, 4, room_ids=set()) == {}


class TestRoomOutlines:
    """Tests for room_outlines() — polygon boundary extraction."""

    @staticmethod
    def _point_in_polygon(x: float, y: float, polygon: list[list[float]]) -> bool:
        """Ray-casting point-in-polygon check."""
        inside = False
        n = len(polygon)
        j = n - 1
        for i in range(n):
            xi, yi = polygon[i]
            xj, yj = polygon[j]
            if ((yi > y) != (yj > y)) and (
                x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi
            ):
                inside = not inside
            j = i
        return inside

    def test_concave_room_polygon_excludes_enclosed_inner_room(self) -> None:
        """A U-shaped hallway outline wraps around an inner room without overlapping it."""
        width, height = 8, 8
        pixels = [0] * (width * height)
        # Room 12 (U-shaped hallway): x=1..6, y=1..6 except inner bay x=3..6, y=3..4
        for y in range(1, 7):
            for x in range(1, 7):
                if 3 <= x <= 6 and 3 <= y <= 4:
                    continue
                pixels[y * width + x] = (12 << 8) | 0x00
        # Room 1 (enclosed kitchen): x=4..6, y=3..4
        for y in range(3, 5):
            for x in range(4, 7):
                pixels[y * width + x] = (1 << 8) | 0x00

        outlines = room_outlines(_make_compressed_pixels(pixels), width, height)

        assert set(outlines) == {1, 12}
        assert len(outlines[12]) >= 6
        assert len(outlines[1]) >= 4
        # Center of inner room (5.0, 3.5) must lie inside room 1 and outside room 12
        assert self._point_in_polygon(5.0, 3.5, outlines[1])
        assert not self._point_in_polygon(5.0, 3.5, outlines[12])
        # Hallway arm (2.0, 3.5) must lie inside room 12
        assert self._point_in_polygon(2.0, 3.5, outlines[12])

    def test_filters_by_requested_room_ids(self) -> None:
        """Only room_ids in the filter set are returned."""
        width, height = 4, 4
        pixels = [
            (1 << 8) if x < 2 else (2 << 8)
            for _ in range(height)
            for x in range(width)
        ]

        outlines = room_outlines(
            _make_compressed_pixels(pixels), width, height, room_ids={2}
        )

        assert list(outlines) == [2]
        assert len(outlines[2]) >= 4

    def test_handles_empty_or_invalid_inputs(self) -> None:
        """Empty bytes, zero dimensions, or empty filter return empty dict."""
        compressed = _make_room_grid(4, 4, room_id=1)

        assert room_outlines(b"", 4, 4) == {}
        assert room_outlines(compressed, 0, 4) == {}
        assert room_outlines(compressed, 4, 0) == {}
        assert room_outlines(compressed, 4, 4, room_ids=set()) == {}
