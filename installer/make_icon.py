# -*- coding: utf-8 -*-
"""生成程序图标 hana.ico（以及网页用的 PNG）。纯 Python，不需要 Pillow。

图案：红色圆角方块上的一张白纸，中间一行用黄色标出（表示"差异"）。
用法: python make_icon.py 输出目录
"""
import os
import struct
import sys
import zlib

RED = (225, 26, 39)
WHITE = (255, 255, 255)
FOLD = (204, 204, 204)
INK = (51, 51, 51)
MARK = (237, 171, 54)


def shape_color(x, y):
    """x, y ∈ [0, 1)。返回 (r, g, b) 或 None（透明）。"""
    # 圆角背景
    r = 0.2
    cx = min(max(x, 0.04 + r), 0.96 - r)
    cy = min(max(y, 0.04 + r), 0.96 - r)
    if not (0.04 <= x <= 0.96 and 0.04 <= y <= 0.96) or (x - cx) ** 2 + (y - cy) ** 2 > r * r:
        return None
    color = RED
    # 纸张（右上角折角）
    if 0.24 <= x <= 0.78 and 0.16 <= y <= 0.84:
        if x > 0.68 and (x - 0.68) > (y - 0.16):
            return color
        color = WHITE
        if x >= 0.68 and y <= 0.26:
            return FOLD
        if 0.28 <= x <= 0.74 and 0.455 <= y <= 0.585:
            color = MARK
        for top, right in ((0.32, 0.70), (0.49, 0.66), (0.66, 0.58)):
            if 0.32 <= x <= right and top <= y <= top + 0.055:
                return INK
    return color


def render(size, ss=4):
    n = size * ss
    acc = [[0.0] * 4 for _ in range(size * size)]
    for py in range(n):
        y = (py + 0.5) / n
        row = (py // ss) * size
        for px in range(n):
            c = shape_color((px + 0.5) / n, y)
            if c is None:
                continue
            a = acc[row + px // ss]
            a[0] += c[0]; a[1] += c[1]; a[2] += c[2]; a[3] += 1
    out = bytearray()
    k = ss * ss
    for y in range(size):
        out.append(0)
        for x in range(size):
            r, g, b, cnt = acc[y * size + x]
            if cnt:
                out += bytes((round(r / cnt), round(g / cnt), round(b / cnt), round(255 * cnt / k)))
            else:
                out += b"\0\0\0\0"
    return png(size, bytes(out))


def png(size, raw):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(images):
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for size, blob in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset + len(data))
        data += blob
    return head + entries + data


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
    images = [(s, render(s)) for s in (16, 24, 32, 48, 64, 256)]
    with open(os.path.join(out, "hana.ico"), "wb") as f:
        f.write(ico(images))
    with open(os.path.join(out, "hana_64.png"), "wb") as f:
        f.write(dict(images)[64])
    print("icon written to", out)


if __name__ == "__main__":
    main()
