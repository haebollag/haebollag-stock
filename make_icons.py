#!/usr/bin/env python3
"""해볼락 재고 PWA 아이콘 5종을 Pillow로 직접 렌더링 (외부 이미지 API 사용 안 함)."""
from PIL import Image, ImageDraw

BG = (168, 86, 43)       # terracotta
BG2 = (146, 70, 32)
CREAM = (255, 244, 224)
FLAP = (243, 222, 186)
TAPE = (214, 160, 96)
GREEN = (62, 125, 81)
WHITE = (255, 255, 255)

def rounded(draw, box, r, fill):
    draw.rounded_rectangle(box, radius=r, fill=fill)

def render(size, maskable=False):
    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # full-bleed background (rounded for standard icons, square for maskable / apple)
    if maskable:
        d.rectangle([0, 0, S, S], fill=BG)
    else:
        rounded(d, [0, 0, S - 1, S - 1], int(S * 0.22), BG)
    # subtle bottom band
    if maskable:
        pass
    k = 0.80 if maskable else 1.0      # content scale for safe zone
    def X(v):  # map 0..1024 design coords to centered scaled coords
        return int((512 + (v - 512) * k) * S / 1024)
    def P(pts): return [(X(x), X(y)) for x, y in pts]

    # box body
    d.rounded_rectangle([X(150), X(252), X(874), X(820)], radius=X(46) - X(0), fill=CREAM)
    # box top (open flaps)
    d.polygon(P([(150, 252), (512, 128), (874, 252)]), fill=FLAP)
    # inner notch
    d.polygon(P([(430, 232), (512, 132), (594, 232), (512, 268)]), fill=BG2)
    # tape
    d.rectangle([X(462), X(190), X(562), X(820)], fill=TAPE)
    d.rectangle([X(462), X(190), X(562), X(252)], fill=TAPE)
    # label lines
    d.rounded_rectangle([X(230), X(470), X(430), X(520)], radius=X(18), fill=(232, 214, 186))
    d.rounded_rectangle([X(230), X(560), X(400), X(610)], radius=X(18), fill=(232, 214, 186))
    # green check badge
    cx, cy, r = X(790), X(790), X(120) - X(0)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GREEN)
    w = max(2, int(r * 0.22))
    d.line([(cx - r * 0.45, cy + r * 0.02), (cx - r * 0.08, cy + r * 0.38), (cx + r * 0.5, cy - r * 0.34)], fill=WHITE, width=w, joint="curve")
    return img.resize((size, size), Image.LANCZOS)

import os
os.makedirs("icons", exist_ok=True)
render(192).save("icon-192.png")
render(512).save("icon-512.png")
render(512, maskable=True).save("icon-maskable-512.png")
render(180, maskable=True).convert("RGB").save("apple-touch-icon.png")
render(32).save("favicon-32.png")
print("icons done")
