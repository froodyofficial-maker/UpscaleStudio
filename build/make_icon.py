"""Generate assets/icon.png and assets/icon.ico (no external assets needed)."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"


def draw(size: int = 512) -> Image.Image:
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    # vertical gradient rounded square
    grad = Image.new("RGBA", (s, s))
    top, bot = (124, 92, 255), (79, 195, 247)
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / (s - 1)
        gd.line([(0, y), (s, y)], fill=tuple(int(top[i] * (1 - t) + bot[i] * t) for i in range(3)) + (255,))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    # small pixel grid (low-res) -> big smooth arrow (high-res)
    px = int(s * 0.075)
    x0, y0 = int(s * 0.16), int(s * 0.54)
    for i in range(3):
        for j in range(3):
            if (i + j) % 2 == 0:
                d.rectangle([x0 + i * px, y0 + j * px, x0 + (i + 1) * px - 4, y0 + (j + 1) * px - 4],
                            fill=(255, 255, 255, 230))
    # diagonal arrow up-right
    w = int(s * 0.075)
    a, b = (int(s * 0.44), int(s * 0.56)), (int(s * 0.78), int(s * 0.22))
    d.line([a, b], fill="white", width=w)
    head = int(s * 0.22)
    d.polygon([(b[0] + w // 3, b[1] - w // 3), (b[0] - head, b[1] - w // 3 + 2),
               (b[0] + w // 3 - 2, b[1] + head)], fill="white")
    return img


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    im = draw(512)
    im.save(OUT / "icon.png")
    im.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", OUT / "icon.png", OUT / "icon.ico")
