"""Draws the Qualscribe app icon (logo concept A) as PNG and ICO files.
Run:  python tools/make_icons.py   (needs Pillow)"""
from pathlib import Path
from PIL import Image, ImageDraw

TEAL, WHITE, SAFFRON = (14, 94, 111, 255), (255, 255, 255, 255), (232, 163, 61, 255)
FULL = {"bars": [(12, 27, 37), (19, 20, 44), (26, 25, 39)], "lines": [(34, 23, 52), (34, 41, 45)], "accent": (34, 32, 49), "w": 4}
SMALL = {"bars": [(13, 25, 39), (23, 18, 46)], "lines": [(35, 22, 51), (35, 42, 45)], "accent": (35, 32, 49), "w": 6}  # for <= 32 px


def draw(size):
    spec = SMALL if size <= 32 else FULL
    ss = 8 if size < 256 else 2           # supersample, then shrink for smooth edges
    s = size * ss / 64.0
    img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size * ss - 1, size * ss - 1], radius=15 * s, fill=TEAL)
    w = spec["w"] * s

    def seg(x1, y1, x2, y2, col):
        d.line([(x1 * s, y1 * s), (x2 * s, y2 * s)], fill=col, width=round(w))
        for x, y in ((x1, y1), (x2, y2)):
            d.ellipse([x * s - w / 2, y * s - w / 2, x * s + w / 2, y * s + w / 2], fill=col)

    for x, y1, y2 in spec["bars"]:
        seg(x, y1, x, y2, WHITE)
    for x1, y, x2 in spec["lines"]:
        seg(x1, y, x2, y, WHITE)
    x1, y, x2 = spec["accent"]
    seg(x1, y, x2, y, SAFFRON)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "desktop" / "qualscribe" / "assets"
    out.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256, 512, 1024]
    imgs = {n: draw(n) for n in sizes}
    imgs[1024].save(out / "icon.png")               # Mac build + window icon
    for n in (16, 32, 48, 256):
        imgs[n].save(out / f"icon_{n}.png")
    imgs[256].save(out / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)],
                   append_images=[imgs[n] for n in (16, 24, 32, 48, 64, 128)])
    print("icons written to", out)
