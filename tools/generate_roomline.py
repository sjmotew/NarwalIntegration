"""Roomline: original top-down geometry. No external image assets."""

from pathlib import Path

import cairosvg

ROOT = Path.cwd() / "roomline-output"
ids = [*range(35), 75, 76, 77, 78]
W, D, P, H, M = "#f7f9ff", "#a2b3d4", "#d9e3f6", "#526688", "#b5dacf"


def art(k, n=3):
    body = []

    def add(tag, attrs, fill=W, sw=1.6):
        body.append(
            f'<{tag} {attrs} fill="{fill}" stroke="{H}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>'  # noqa: E501
        )

    def r(x, y, w, h, t=5, c=W, s=1.6):
        add("rect", f'x="{x}" y="{y}" width="{w}" height="{h}" rx="{t}"', c, s)

    def e(x, y, a, b=None, c=W, s=1.6):
        add("ellipse", f'cx="{x}" cy="{y}" rx="{a}" ry="{b or a}"', c, s)

    def p(path, c="none", s=1.6):
        add("path", f'd="{path}"', c, s)

    a, b = {
        1: (160, 98),
        2: (160, 144),
        3: (138, 78),
        4: (94, 156),
        6: (118, 72),
        8: (46, 178),
        10: (72, 108),
        11: (64, 166),
        12: (48, 126),
        14: (88, n * 66 + 12),
        15: (152, 186),
        16: (120, 86),
        20: (64, 120),
        23: (98, 84),
        24: (62, 102),
        27: (54, 128),
        28: (126, 76),
        29: (72, 156),
        30: (152, 186),
        31: (88, 164),
        32: (158, 128),
        33: (70, 114),
        34: (78, 132),
    }.get(k, (96, 96))
    if k in (1, 2, 3):
        r(2, 2, a - 4, b - 4, 9, D)
        r(10, 6, a - 14, b - 12, 7)
        for i in range(2 if k == 2 else 1):
            h = (b - 18) / (2 if k == 2 else 1)
            r(15, 10 + i * h, 29, h - 3, 7, P)
        r(49, 6, a - 54, b - 12, 6, P)
        r(48, 6, 12, b - 12, 4, W)
        if k == 3:
            for i in range(24, 128, 12):
                p(f"M{i} 2v5 M{i} 70v5")
    elif k in (4, 6, 31):
        r(3, 5, a - 6, b - 7, 8, D)
        r(2, 2, a - 4, b - 9, 7)
        if k == 4:
            for y in [23, b - 30]:
                r(12, y - 11, 23, 22, 4, P, 1)
                e(23, y, 8, s=1)
                r(a - 35, y - 11, 23, 22, 4, P, 1)
                e(a - 23, y, 8, s=1)
            e(a / 2, b / 2, 7, c=M)
        if k == 6:
            r(65, 13, 31, 20, 2, P)
            e(28, 39, 10, c=M)
        if k == 31:
            r(14, 32, 8, 68, 2, H)
            r(32, 40, 17, 50, 3, P)
            e(40, 108, 5, 7)
    elif k in (5, 7, 18, 25, 26, 77):
        e(48, 48, 46, c=P)
        e(48, 48, 39)
        if k == 5:
            for x, y in [(48, 22), (22, 48), (74, 48), (48, 74)]:
                e(x, y, 9, c=P)
        if k == 7:
            e(48, 48, 10, c=M)
        if k == 18:
            e(48, 48, 30, c=P)
            e(48, 48, 5, c=D)
        if k == 25:
            for i in range(3):
                body.append(f'<g transform="rotate({120 * i} 48 48)">')
                p("M44 47 C21 31 52 3 68 20 C79 35 57 29 51 49Z", D)
                body.append("</g>")
            e(48, 48, 8, c=P)
        if k == 26:
            for i in range(6):
                body.append(f'<g transform="rotate({60 * i} 48 48)">')
                p("M48 48 Q29 25 48 5 Q66 27 48 48Z", M)
                body.append("</g>")
            e(48, 48, 9, c=P)
    elif k in (13, 14, 15, 16, 30):
        w = 88 if k in (15, 30) else a
        count = 1 if k in (13, 16) else n
        r(2, 2, w - 5, b - 4, 11, D)
        for i in range(count):
            y = 10 + i * (b - 20) / count
            h = (b - 20) / count
            end = a - 3 if k in (15, 30) and (i == count - 1 or (i == 0 and k == 30)) else w - 3
            r(16, y, end - 16, h, 6, W)
            r(5, y + 1, 19, h - 2, 6, P)
            p(f"M{end - 8} {y + 8}v{h - 16}", s=1)
        for y in (2, b - 13):
            r(7, y, w - 14, 11, 5, P)
        if k == 16:
            r(84, 13, 32, b - 26, 5, P)
    elif k == 17:
        p("M12 19L45 25V71L12 77Z", D)
        r(27, 11, 66, 74, 12, W, 2.4)
        r(34, 18, 52, 60, 10, P, 1.3)
        p("M8 5 Q-3 48 8 91 L19 88 Q10 48 19 8Z", W, 2.6)
    elif k in (8, 9, 10, 11, 12, 23, 24, 29):
        r(2, 2, a - 4, b - 4, 5, P)
        if k == 8:
            r(10, 54, 23, 70, 10, D)
            r(18, 13, 9, 152, 3, H)
            p("M22 18v142", P)
        elif k == 29:
            r(35, 7, 32, b - 14, 1)
            for i in range(16):
                y = 12 + i * 8
                p(f"M36 {y}h30", s=1)
                if i % 7 not in (2, 6):
                    r(36, y - 2, 16, 4, 0, H, 0)
        elif k == 24:
            for y in range(16, 90, 8):
                p(f"M14 {y}h34")
        elif k == 23:
            r(5, 5, 78, 74, 4)
            p("M83 3v78 M87 14v20 M87 44v20", s=3)
        else:
            count = {9: 1, 10: 2, 11: 3, 12: 3}[k]
            for i in range(count):
                y = 5 + i * (b - 10) / count
                h = (b - 10) / count
                r(5, y, a - 10, h, 3)
                p(f"M{a - 12} {y + h / 2 - 5}v10", s=3)
    elif k == 20:
        r(2, 2, 60, 116, 22, P)
        for y in (33, 87):
            e(32, y, 24)
            e(32, y, 18, c=M if y == 33 else P)
        for x, y in [(26, 82), (37, 82), (31, 93)]:
            e(x, y, 4, c=H)
    elif k in (19, 21, 75, 76):
        r(2, 2, 92, 92, 20 if k != 76 else 6, P)
        if k == 19:
            r(9, 9, 78, 78, 14)
            for i in range(4):
                for j in range(3):
                    e(22 + i * 17, 23 + j * 23 + i % 2 * 6, 2, c=D)
        if k == 21:
            r(15, 15, 66, 66, 22)
            e(48, 48, 18, c=P)
        if k == 75:
            e(48, 48, 37)
            e(48, 48, 23, c=D)
            e(30, 18, 9, c=M)
        if k == 76:
            p("M5 45L48 13L91 45V85H5Z", W)
            r(36, 54, 24, 30, 10, D)
    elif k == 22:
        r(2, 2, 92, 92, 6)
        r(6, 6, 84, 16, 3, P)
        e(75, 14, 5)
        e(48, 58, 32, c=D)
        e(48, 58, 24, c=P)
    elif k == 27:
        r(2, 2, 50, 124, 10, D)
        r(7, 7, 40, 114, 7, P)
        p("M12 52l28 -28 M12 66l20 -20", W, 4)
    elif k == 28:
        p("M28 9H83C137 9 137 67 83 67H28Z", W)
        e(78, 38, 33, 21, c=P)
        r(2, 2, 29, 72, 6)
        e(16, 38, 4)
    elif k == 32:
        p("M3 3H114C174 3 165 65 124 69Q76 73 70 111Q66 126 36 126H3Z", P)
        r(8, 8, 27, 112, 1)
        for i in range(14):
            p(f"M8 {14 + 7 * i}h26")
    elif k == 33:
        r(2, 2, 66, 110, 5)
        r(17, 12, 45, 90, 13, P)
        e(40, 57, 4)
        r(7, 54, 21, 6, 3)
    elif k == 34:
        r(2, 2, 74, 128, 6, P)
        for y in (33, 99):
            e(39, y, 25)
            e(39, y, 14, c=D)
        for y in (60, 72):
            e(67, y, 4)
    elif k == 78:
        r(3, 3, 90, 90, 14)
        r(32, 9, 32, 15, 3, D)
        for x in (23, 73):
            e(x, 56, 11, 22, c=P)
    else:
        r(2, 2, 92, 92, 8, P)
        p("M14 82L82 14 M48 82L82 48", s=1)
    return a, b, "".join(body)


def build():
    """Run with CairoSVG to recreate PNGs in ./roomline-output/png."""
    output = ROOT / "png"
    output.mkdir(parents=True, exist_ok=True)
    for i, k in enumerate(ids + [14] * 3):
        n = 3 if i < 39 else i - 37
        stem = str(k) if i < 39 else "14_" + str(i - 39)
        a, b, body = art(k, n)
        xml = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{a}" height="{b}" '
            f'viewBox="0 0 {a} {b}">{body}</svg>'
        )
        png = cairosvg.svg2png(bytestring=xml.encode(), scale=3)
        (output / f"{stem}.png").write_bytes(png)


if __name__ == "__main__":
    build()
