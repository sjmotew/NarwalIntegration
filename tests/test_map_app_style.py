"""The optional app-style palette of the base map."""

from __future__ import annotations

from narwal_client.map_renderer import (
    APP_ROOM_COLORS,
    APP_WALL_COLOR,
    _app_style_colors,
)


def _grid() -> list[int]:
    # 5 x 3: outer ring room 1 floor, centre a blocked cell, right column room 2.
    room1 = 1 << 8
    room2 = 2 << 8
    return [
        room1, room1, room1, room1, room2,
        room1, room1, room1 | 0x10, room1, room2,
        room1, room1, room1, room1, room2,
    ]


def test_edges_and_room_boundaries_are_walls() -> None:
    colors = _app_style_colors(_grid(), 5, 3)
    assert colors[0][:3] == APP_WALL_COLOR  # map edge
    assert colors[8][:3] == APP_WALL_COLOR  # next to room 2
    assert colors[6][:3] == APP_ROOM_COLORS[0]  # inner floor of room 1


def test_blocked_floor_is_hatched_not_room_colour() -> None:
    colors = _app_style_colors(_grid(), 5, 3)
    assert colors[7][:3] != APP_ROOM_COLORS[0]
    assert colors[7][3] == 255


def test_outside_stays_transparent_and_unassigned_obstacle_is_wall() -> None:
    colors = _app_style_colors([0, 0x28, 0x20], 3, 1)
    assert colors[0][3] == 0
    assert colors[1][:3] == APP_WALL_COLOR


def test_labels_stay_readable_without_system_fonts(monkeypatch) -> None:
    """The Home Assistant container has no TTF fonts; the fallback must honour the size."""
    from PIL import ImageFont

    import narwal_client.map_renderer as renderer

    monkeypatch.setattr(renderer, "FONT_PATHS", ())
    font = renderer._load_font(ImageFont, 30)
    bbox = font.getbbox("Kitchen")
    assert bbox[3] - bbox[1] >= 15


def _carpet_dots(polygon):
    from PIL import Image, ImageDraw

    from narwal_client.map_edit import CarpetInfo
    from narwal_client.map_renderer import APP_CARPET_DOT, _draw_app_carpets

    img = Image.new("RGB", (60, 60), (255, 255, 255))
    carpet = CarpetInfo(carpet_id=1, polygon=tuple(polygon))
    # origin 0, height 20, scale 3: cell (x, y) maps to pixel (3x, 3(19 - y)).
    _draw_app_carpets(ImageDraw.Draw(img), [carpet], 0, 0, 20, 3, img)
    px = img.load()
    return {
        (x, y) for x in range(60) for y in range(60) if px[x, y] == APP_CARPET_DOT
    }


def test_carpet_dots_stay_inside_an_l_shaped_outline() -> None:
    """The bounding box's empty corner of an L-shaped carpet gets no dots."""
    # L: 0..10 wide at the bottom (y 0..4), 0..4 wide up to y 10.
    dots = _carpet_dots([(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)])
    assert dots
    # The missing corner (x 5..10, y 5..10) is pixels x 15..30, y 27..42.
    corner = {(x, y) for x, y in dots if 16 <= x <= 29 and 28 <= y <= 41}
    assert not corner
    # Both arms are dotted.
    assert any(x <= 12 and y <= 30 for x, y in dots)  # upright arm
    assert any(x >= 18 and y >= 46 for x, y in dots)  # bottom arm


def test_degenerate_carpet_draws_nothing() -> None:
    assert not _carpet_dots([(1, 1), (5, 5)])


def test_overlay_style_is_an_explicit_argument() -> None:
    """The overlay no longer reads the style from hidden PIL image info."""
    import inspect

    from narwal_client.map_renderer import render_base_map, render_overlay

    assert inspect.signature(render_overlay).parameters["app_style"].default is False
    import zlib

    width = height = 4
    raw = b"".join(bytes([0x80, 0x02]) for _ in range(width * height))
    base = render_base_map(zlib.compress(raw), width, height, app_style=True)
    assert "narwal_app_style" not in base.info
