"""Static-map VisionObs (32.2), distinct from saved furniture (32.1)."""

import math

from .narwal_client.models import MapData, _to_float32

_LABELS = {
    1: "cable",
    2: "tissue",
    3: "poop",
    4: "liquid",
    5: "shoes",
    6: "solid",
    7: "socks",
    8: "plastic_bag",
    9: "trash_bin",
    10: "normal",
    11: "uncleanable",
    12: "textiles",
    14: "ground_texture",
    15: "pet",
    16: "cliff",
    17: "squatting_wc",
    18: "chair_u_legs",
    19: "chair_wheel",
    20: "floor_mirror",
    21: "book",
    22: "stick",
    23: "merge_flexible",
    24: "jewelry",
    25: "phone",
    26: "wallet",
    27: "key",
    28: "banknote",
    29: "remote_control",
    30: "glasses",
    31: "watch",
    32: "card",
    33: "headphones",
    34: "baby_toy",
    35: "plant",
    36: "fitness_equipment",
    37: "pet_toy",
    38: "dangerous_goods",
    39: "decoration",
    40: "paper_box",
    41: "pet_cat",
    42: "pet_dog",
    43: "carpet",
    44: "scale",
    45: "pet_bowl",
}


def vision_obstacles(static_map: MapData) -> list[dict]:
    """Project reported centers into the same unrotated grid as rooms."""
    raw = getattr(static_map, "raw", None)
    vision = raw.get("32") if isinstance(raw, dict) else None
    if not isinstance(vision, dict):
        return []
    items = vision.get("2")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = item.get("2")
        if type(label) is not int or label <= 0 or label in (13, 200):
            continue
        box = item.get("3")
        center = box.get("1") if isinstance(box, dict) else None
        if not isinstance(center, dict) or not center:
            continue
        xy = [center.get(k, 0) for k in ("1", "2")]
        if not any(k in center for k in ("1", "2")) or any(type(v) not in (int, float) for v in xy):
            continue
        x, y = (_to_float32(v) for v in xy)
        if x is None or y is None or not math.isfinite(x) or not math.isfinite(y):
            continue
        x -= static_map.origin_x
        y -= static_map.origin_y
        if 0 <= x < static_map.width and 0 <= y < static_map.height:
            result.append(
                {
                    "label": _LABELS.get(label, "unknown"),
                    "label_id": label,
                    "x": round(x, 2),
                    "y": round(y, 2),
                }
            )
        if len(result) == 100:
            break
    return result
