"""Room and obstacle labels stay readable without a system TrueType font."""

from __future__ import annotations

import inspect
from unittest.mock import MagicMock

import pytest
from PIL import ImageFont

from narwal_client.map_renderer import _load_font


def _no_truetype() -> MagicMock:
    image_font = MagicMock()
    image_font.truetype.side_effect = OSError("no font")
    return image_font


def test_scalable_default_font_when_no_system_font() -> None:
    """Pillow >= 10.1: the built-in font is asked for the requested size."""
    image_font = _no_truetype()
    _load_font(image_font, 30)
    image_font.load_default.assert_called_once_with(30)


def test_bitmap_fallback_on_old_pillow() -> None:
    """Pillow < 10.1: load_default() takes no size, so retry without it."""
    image_font = _no_truetype()
    image_font.load_default.side_effect = [TypeError("unexpected size"), "bitmap"]
    assert _load_font(image_font, 30) == "bitmap"
    assert image_font.load_default.call_args_list[-1].args == ()


@pytest.mark.skipif(
    "size" not in inspect.signature(ImageFont.load_default).parameters,
    reason="Pillow < 10.1 has no scalable built-in font",
)
def test_real_fallback_font_follows_the_size() -> None:
    """With the real Pillow the fallback glyphs grow with the requested size."""

    class NoTrueType:
        @staticmethod
        def truetype(path, size):
            raise OSError(path)

        load_default = staticmethod(ImageFont.load_default)

    small = _load_font(NoTrueType, 11).getbbox("Kitchen")
    large = _load_font(NoTrueType, 30).getbbox("Kitchen")
    assert large[3] - large[1] > 2 * (small[3] - small[1])
