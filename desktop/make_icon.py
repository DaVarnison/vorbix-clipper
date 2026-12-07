"""Draws the app icon (static/logo.svg: a play button cut in half by scissors) as a 1024 px PNG with Pillow,
so building the desktop icons needs no SVG renderer.   python desktop/make_icon.py out.png"""
import math
import sys

from PIL import Image, ImageDraw

S = 1024
K = S / 64  # logo.svg uses a 64-unit viewBox


def rot(points, deg, cx, cy, dx=0.0, dy=0.0):
    a = math.radians(deg)
    out = []
    for x, y in points:
        x, y = x - cx, y - cy
        out.append(((x * math.cos(a) - y * math.sin(a) + cx + dx) * K, (x * math.sin(a) + y * math.cos(a) + cy + dy) * K))
    return out


def main(path):
    # diagonal gradient #8b7bff -> #4ea3ff
    c0, c1 = (0x8b, 0x7b, 0xff), (0x4e, 0xa3, 0xff)
    grad = Image.new("RGB", (S, S))
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S - 2)
            px[x, y] = tuple(int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(15 * K), fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    # the two halves of the play triangle, pulled apart
    d.polygon(rot([(27, 15.5), (52, 30), (27, 30)], -3, 27, 30, 0.5, -1.6), fill=white)
    d.polygon(rot([(27, 34), (52, 34), (27, 48.5)], 3, 27, 34, 0.5, 1.6), fill=white)
    # scissors
    w = int(3.2 * K)
    for cy in (22.5, 41.5):
        r = 4.6 * K
        d.ellipse([10.5 * K - r, cy * K - r, 10.5 * K + r, cy * K + r], outline=white, width=w)
    for (x0, y0, x1, y1) in ((13.8, 25.8, 30, 36.5), (13.8, 38.2, 30, 27.5)):
        d.line([x0 * K, y0 * K, x1 * K, y1 * K], fill=white, width=w)
        for x, y in ((x0, y0), (x1, y1)):  # round caps
            d.ellipse([x * K - w / 2, y * K - w / 2, x * K + w / 2, y * K + w / 2], fill=white)
    r = 1.6 * K
    d.ellipse([21.2 * K - r, 32 * K - r, 21.2 * K + r, 32 * K + r], fill=(0x7b, 0x8d, 0xff, 255))
    img.save(path)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "icon.png")
