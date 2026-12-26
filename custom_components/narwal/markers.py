"""Optional overlay, before the normal map rotation and zoom."""

import math
from functools import lru_cache
from pathlib import Path

from .vision import vision_obstacles


def group_obstacles(points, radius):
    """Merge same-type detections whose markers would overlap; keep the mean position."""
    groups: list[list] = []
    for x, y, label in points:
        for g in groups:
            if g[2] == label and math.dist((g[0] / g[3], g[1] / g[3]), (x, y)) < radius * 1.8:
                g[0] += x
                g[1] += y
                g[3] += 1
                break
        else:
            groups.append([x, y, label, 1])
    return [(gx / n, gy / n, label, n) for gx, gy, label, n in groups]


@lru_cache(maxsize=96)
def icon(label, height):
    from PIL import Image

    root = Path(__file__).with_name("obstacle_icons")
    path = root / f"{label}.png"
    try:
        with Image.open(path if path.is_file() else root / "0.png") as src:
            return src.convert("RGBA").resize(
                (round(height * 22 / 24), height), Image.Resampling.LANCZOS
            )
    except OSError:
        return None


def marked(base, floor):
    from PIL import ImageDraw, ImageFont

    points = vision_obstacles(floor)
    if not points:
        return base
    img = base.copy()
    scale = img.height / floor.height
    draw = ImageDraw.Draw(img)
    radius = max(8, round(scale * 3))
    font = ImageFont.load_default()
    positions = [
        ((p["x"] + 0.5) * scale, img.height - (p["y"] + 0.5) * scale, p["label_id"]) for p in points
    ]
    for x, y, label, n in group_obstacles(positions, radius):
        pin = icon(label, round(radius * 2.6))
        if pin is None:
            continue
        left = max(0, min(img.width - pin.width, round(x - pin.width / 2)))
        top = max(0, round(y - pin.height))
        img.alpha_composite(pin, (left, top))
        if n > 1:
            text = f"x{n}"
            width = round(draw.textlength(text, font=font)) + 6
            bx = max(0, min(img.width - width, left + radius))
            by = max(0, top - 5)
            draw.rounded_rectangle((bx, by, bx + width, by + 14), 4, fill="white")
            draw.text((bx + 3, by), text, font=font, fill="#334cb9")
    return img


def render_marked(render, base, floor, *args):
    return render(marked(base, floor), floor, *args)
