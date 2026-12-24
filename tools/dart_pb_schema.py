"""Recover protobuf field numbers and enum values from a blutter dump of the Narwal app.

The Android app is Flutter (AOT). blutter (https://github.com/worawit/blutter) turns
``lib/arm64-v8a/libapp.so`` into annotated assembly. Each generated ``*.pb.dart`` class builds
its ``BuilderInfo`` with calls such as ``BuilderInfo::a(1, "mapId", ...)``; this script reads the
field number and name that precede every such call.

Usage:
    python blutter.py <apk>/lib/arm64-v8a out/
    python tools/dart_pb_schema.py messages out/asm/app_protol > schema.txt
    python tools/dart_pb_schema.py enums out/objs.txt > enums.txt

Output is a plain listing ("message X", "  <n>: <name>  [<builder call> <type>]"), meant for
reading, not for compiling. Field types are those of the Dart builder call (a = scalar,
aOM = message, pc = repeated message, e = enum, aOB = bool, aOS = string).
"""

from __future__ import annotations

import os
import re
import sys

CLASS_RE = re.compile(r"^class (\w+) extends GeneratedMessage")
NUM_RE = re.compile(r"^\s*// 0x[0-9a-f]+: r(?:0|2) = (-?\d+)\s*$")
STR_RE = re.compile(r'^\s*// 0x[0-9a-f]+: r(?:16|3) = "([^"]+)"')
TYPE_RE = re.compile(r"^\s*// 0x[0-9a-f]+: r16 = <(\w+)>")
CALL_RE = re.compile(r"BuilderInfo::(\w+)\s*$")
ENUM_RE = re.compile(
    r'Obj!(\w+)@\w+ : \{\s*Super!ProtobufEnum : \{\s*off_8: int\((0x[0-9a-f]+)\),\s*'
    r'off_10: "([^"]+)"'
)


def messages(root: str) -> None:
    for dirpath, _, files in sorted(os.walk(root)):
        for name in sorted(files):
            if not name.endswith(".pb.dart"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            current = None
            fields: list[tuple] = []
            in_builder = False
            num = text = typ = None
            with open(path, errors="replace") as handle:
                for line in handle:
                    match = CLASS_RE.match(line)
                    if match:
                        current, in_builder = match.group(1), False
                        continue
                    if "static BuilderInfo _i()" in line:
                        in_builder, fields = True, []
                        num = text = typ = None
                        continue
                    if not in_builder:
                        continue
                    if match := TYPE_RE.match(line):
                        typ = match.group(1)
                    elif (match := NUM_RE.match(line)) and text is None:
                        num = int(match.group(1))
                    elif match := STR_RE.match(line):
                        text = match.group(1)
                    elif match := CALL_RE.search(line):
                        call = match.group(1)
                        if call not in ("BuilderInfo", "hasRequiredFields") and text:
                            fields.append((num, text, call, typ))
                        num = text = typ = None
                    elif "ret " in line:
                        print(f"message {current}  // {rel}")
                        for field_num, field_name, call, field_type in fields:
                            suffix = f" {field_type}" if field_type else ""
                            print(f"  {field_num}: {field_name}  [{call}{suffix}]")
                        in_builder = False


def enums(objs_path: str) -> None:
    with open(objs_path, errors="replace") as handle:
        text = handle.read()
    found: dict[str, dict[int, str]] = {}
    for match in ENUM_RE.finditer(text):
        found.setdefault(match.group(1), {})[int(match.group(2), 16)] = match.group(3)
    for enum_name in sorted(found):
        values = ", ".join(f"{k} {v}" for k, v in sorted(found[enum_name].items()))
        print(f"enum {enum_name}: {values}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("messages", "enums"):
        sys.exit(__doc__)
    (messages if sys.argv[1] == "messages" else enums)(sys.argv[2])
