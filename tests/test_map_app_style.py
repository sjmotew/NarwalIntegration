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
