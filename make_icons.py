#!/usr/bin/env python3
"""Generate the app icons (1024 master, then 512/192/180).

Concept: a sheet of paper with dictation lines and a pencil resting across it —
"listen, then write it down". Drawn at 4x and downsampled for clean edges.
No transparency: iOS/Android round the corners themselves.

    python3 make_icons.py
"""

import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024         # master size
SS = 4           # supersampling

BG_TOP = (91, 155, 255)
BG_BOTTOM = (31, 58, 200)
INK = (47, 78, 226)
PAPER = (255, 255, 255)
PENCIL_BODY = (255, 204, 51)
PENCIL_WOOD = (243, 210, 162)
PENCIL_TIP = (51, 65, 85)
PENCIL_ERASER = (255, 138, 76)
PENCIL_FERRULE = (226, 232, 240)


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(size):
    img = Image.new("RGB", (size, size), BG_TOP)
    px = img.load()
    span = 2.0 * (size - 1)
    for y in range(size):
        for x in range(0, size, 8):
            t = (x + y) / span
            color = lerp(BG_TOP, BG_BOTTOM, t)
            for dx in range(8):
                if x + dx < size:
                    px[x + dx, y] = color
    return img


def pencil_layer(width, height):
    """A vertical pencil, tip down; caller rotates it."""
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w = width
    eraser_h, ferrule_h = 96, 26
    wood_h, tip_h = 64, 38
    body_h = height - eraser_h - ferrule_h - wood_h - tip_h

    y = 0
    d.rounded_rectangle([0, y, w, y + eraser_h], radius=w * 0.28, fill=PENCIL_ERASER + (255,))
    y += eraser_h
    d.rectangle([0, y, w, y + ferrule_h], fill=PENCIL_FERRULE + (255,))
    y += ferrule_h
    d.rectangle([0, y, w, y + body_h], fill=PENCIL_BODY + (255,))
    # two subtle facets so the body does not look like a flat bar
    d.rectangle([w * 0.62, y, w, y + body_h], fill=(235, 178, 32, 255))
    y += body_h
    d.polygon([(0, y), (w, y), (w / 2, y + wood_h)], fill=PENCIL_WOOD + (255,))
    y += wood_h
    d.polygon([(w * 0.22, y), (w * 0.78, y), (w / 2, y + tip_h)], fill=PENCIL_TIP + (255,))
    return layer


def alpha_tip(img):
    """Lowest opaque pixel of the rotated pencil = the graphite tip."""
    px = img.load()
    w, h = img.size
    for y in range(h - 1, -1, -1):
        for x in range(w):
            if px[x, y][3] > 200:
                return x, y
        # keep scanning: tip may sit a few rows above the very bottom
    return w // 2, h - 1


def main():
    size = S * SS
    k = size / 1024.0
    img = gradient(size)
    d = ImageDraw.Draw(img, "RGBA")

    # Paper drop shadow
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([196 * k, 248 * k, 756 * k, 808 * k], radius=52 * k,
                         fill=(10, 20, 60, 70))
    shadow = shadow.filter(ImageFilter.GaussianBlur(18 * k))
    img = Image.alpha_composite(img.convert("RGBA"), shadow)
    d = ImageDraw.Draw(img, "RGBA")

    # Paper
    d.rounded_rectangle([196 * k, 232 * k, 756 * k, 792 * k], radius=52 * k, fill=PAPER + (255,))

    # Dictation lines on the paper, fading downward
    lines = [(268, 352, 336, 1.0), (268, 452, 268, 0.75), (268, 552, 300, 0.5)]
    for x, y, w, alpha in lines:
        d.rounded_rectangle([x * k, y * k, (x + w) * k, (y + 44) * k],
                            radius=22 * k, fill=INK + (int(255 * alpha),))

    # Pencil: drawn upright, rotated so the tip lands inside the paper and the
    # eraser runs off the top-right corner (a pen resting mid-sentence).
    pw, ph = int(96 * k), int(520 * k)
    pen = pencil_layer(pw, ph).rotate(-40, expand=True, resample=Image.BICUBIC)
    tip_x, tip_y = alpha_tip(pen)
    target = (int(646 * k), int(700 * k))
    img.alpha_composite(pen, (target[0] - tip_x, target[1] - tip_y))

    master = img.convert("RGB").resize((S, S), Image.LANCZOS)
    out = os.path.join(HERE, "icon-1024.png")
    master.save(out, optimize=True)
    print("wrote", out, master.size)

    for px in (512, 192, 180):
        small = master.resize((px, px), Image.LANCZOS)
        path = os.path.join(HERE, "icon-%d.png" % px)
        small.save(path, optimize=True)
        print("wrote", path, small.size)


if __name__ == "__main__":
    main()
