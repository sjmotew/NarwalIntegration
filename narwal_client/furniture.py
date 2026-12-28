"""Roomline artwork. Size before rotating around the stored centre."""
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=48)
def _load(kind: int, variant: str):
    from PIL import Image

    if type(kind) is not int:
        return None
    path = Path(__file__).with_name("roomline") / f"{kind}{variant}.png"
    try:
        with Image.open(path) as source:
            return source.convert("RGBA")
    except (OSError, ValueError):
        return None


def paint(image, x, y, hw, hh, angle, kind):
    from PIL import Image

    if max(hw, hh) > 512:
        return False
    variant = ""
    if kind == 14:
        ratio = hh / hw
        variant = "_0" if ratio < 2.75 else "_1" if ratio < 3.75 else "_2"
    source = _load(kind, variant)
    if source is None:
        return False
    layer = source.resize((hw * 2, hh * 2), Image.Resampling.LANCZOS)
    if angle:
        layer = layer.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=True)
    image.alpha_composite(layer, (x - layer.width // 2, y - layer.height // 2))
    return True
