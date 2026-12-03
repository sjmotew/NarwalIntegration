"""Find where a Narwal robot keeps the carpet setting (#193).

Read-only: it never starts, stops or moves the robot. Each capture reads two
things from the robot and saves them to a folder:

* the clean task it is running (``clean/current_clean_task/get``)
* the active map (``map/get_map``)

Take one capture per setting, then compare the two. Only the fields that
differ are printed, so the comparison is what to post on the issue; the
capture folders contain your map and room names and can stay on your computer.

Setup (Python 3.11 or later), from a copy of this repository::

    python3 -m pip install websockets bbpb

Usage::

    python3 tools/capture_carpet_setting.py capture <robot-ip> <label>
    python3 tools/capture_carpet_setting.py compare <folder-a> <folder-b>

Run ``capture`` while the robot is cleaning (a clean started from the app), so
it is awake and the task is loaded. ``<label>`` names the output folder, for
example ``avoid`` or ``across``. Home Assistant can stay connected: the robot
allows one connection per computer.

The robot is found automatically while it is cleaning. If you already know its
product key and device ID, ``--product-key`` and ``--device-id`` skip that step.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from narwal_client.client import NarwalClient, NarwalCommandError  # noqa: E402
from narwal_client.const import (  # noqa: E402
    TOPIC_CMD_GET_CURRENT_TASK,
    TOPIC_CMD_GET_MAP,
)

# Longer binary values (the map image) are replaced by their size and hash so
# the comparison shows whether they changed without printing them.
_INLINE_BYTES = 64


def _plain(value):
    """Return a JSON-safe copy of a decoded protobuf message."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, str):
        value = value.encode("latin-1", "replace")
    if isinstance(value, (bytes, bytearray)):
        if len(value) <= _INLINE_BYTES:
            return {"bytes": bytes(value).hex()}
        digest = hashlib.sha256(value).hexdigest()[:16]
        return {"bytes": f"<{len(value)} bytes sha256:{digest}>"}
    return value


async def _capture(args) -> int:
    out = Path(f"narwal-capture-{args.label}")
    out.mkdir(exist_ok=True)

    prefix = f"/{args.product_key}" if args.product_key else None
    device_id = args.device_id or ""
    if not (prefix and device_id):
        # Discovery sends wake messages under several product keys, and their
        # late replies would be read as the answers below. Find the robot on
        # one connection, then ask on a fresh one.
        print("Looking for the robot...")
        finder = NarwalClient(host=args.host, device_id=device_id, topic_prefix=prefix)
        await finder.connect()
        try:
            await finder.discover_device_id()
        except NarwalCommandError:
            print("The robot did not answer. Run this while it is cleaning.")
            return 1
        finally:
            await finder.disconnect()
        prefix, device_id = finder.topic_prefix, finder.device_id
        await asyncio.sleep(1)

    client = NarwalClient(host=args.host, device_id=device_id, topic_prefix=prefix)
    await client.connect()
    try:
        print(f"Connected: {client.topic_prefix}")
        await asyncio.sleep(2)

        for name, topic in (
            ("task", TOPIC_CMD_GET_CURRENT_TASK),
            ("map", TOPIC_CMD_GET_MAP),
        ):
            resp = await client.send_command(topic, timeout=15.0)
            (out / f"{name}.bin").write_bytes(resp.raw_payload)
            (out / f"{name}.json").write_text(
                json.dumps(_plain(resp.data), indent=1, sort_keys=True)
            )
            print(f"{topic}: code {resp.result_code}, {len(resp.raw_payload)} bytes")
    finally:
        await client.disconnect()

    print(f"Saved to {out}/")
    return 0


def _diff(a, b, path, lines) -> None:
    if isinstance(a, dict) and isinstance(b, dict) and "bytes" not in a:
        for key in sorted(set(a) | set(b), key=lambda k: (len(k), k)):
            _diff(a.get(key), b.get(key), f"{path}.{key}" if path else key, lines)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            _diff(x, y, f"{path}[{i}]", lines)
    elif a != b:
        lines.append(f"  {path}: {json.dumps(a)} -> {json.dumps(b)}")


def _compare(args) -> int:
    a_dir, b_dir = Path(args.a), Path(args.b)
    for name in ("task", "map"):
        lines: list[str] = []
        _diff(
            json.loads((a_dir / f"{name}.json").read_text()),
            json.loads((b_dir / f"{name}.json").read_text()),
            "",
            lines,
        )
        print(f"{name}: {len(lines)} field(s) differ")
        for line in lines:
            print(line)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("host")
    cap.add_argument("label")
    cap.add_argument("--product-key")
    cap.add_argument("--device-id")
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("a")
    cmp_.add_argument("b")
    args = parser.parse_args()
    if args.mode == "capture":
        return asyncio.run(_capture(args))
    return _compare(args)


if __name__ == "__main__":
    sys.exit(main())
