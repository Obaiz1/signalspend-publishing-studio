"""Generate clearly-synthetic sample media for demos and browser tests (no real product, person or brand).

Writes to project4/scripts/.sample-media/ (git-ignored):
  front.png back.png left.png right.png top.png detail.png  in-use.jpg   (1200x900 product "photos")
  thumbnail.jpg                                                          (1280x720 custom thumbnail)
  product-demo.mp4                                                       (1280x720 H.264 + AAC, ~8 s)

Requires Pillow and imageio-ffmpeg:  pip install -e "backend[samples]"
"""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / ".sample-media"
ANGLES = ["front", "back", "left", "right", "top", "detail", "in-use"]
TEAL, PERI, AMBER, INK, CANVAS = (57, 215, 200), (138, 135, 246), (255, 184, 96), (11, 18, 32), (24, 39, 62)


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arial.ttf", "DejaVuSans.ttf", "Helvetica.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _lamp(draw: ImageDraw.ImageDraw, cx: int, cy: int, scale: float, angle: str, glow: float = 1.0) -> None:
    """A simple, obviously-illustrated desk lamp seen from different sides."""
    s = scale
    base_w = 260 * s if angle not in ("left", "right") else 180 * s
    draw.ellipse([cx - base_w / 2, cy + 150 * s, cx + base_w / 2, cy + 200 * s], fill=(70, 86, 112))
    arm_dx = {"left": -80, "right": 80}.get(angle, 0) * s
    draw.line([cx, cy + 170 * s, cx + arm_dx, cy - 60 * s], fill=(160, 175, 200), width=int(18 * s))
    if angle == "top":
        box = [cx - 150 * s, cy - 150 * s, cx + 150 * s, cy + 150 * s]
        draw.ellipse(box, fill=AMBER, outline=(255, 220, 160), width=6)
        return
    head = [cx + arm_dx - 150 * s, cy - 130 * s, cx + arm_dx + 150 * s, cy - 10 * s]
    draw.pieslice(head, 180, 360, fill=TEAL if angle != "back" else PERI)
    g = int(70 * glow)
    draw.polygon([(cx + arm_dx - 120 * s, cy - 70 * s), (cx + arm_dx + 120 * s, cy - 70 * s),
                  (cx + arm_dx + 220 * s, cy + 150 * s), (cx + arm_dx - 220 * s, cy + 150 * s)],
                 fill=(255, 214, 140, g))


def product_photo(angle: str, size=(1200, 900)) -> Image.Image:
    img = Image.new("RGBA", size, CANVAS + (255,))
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w, h = size
    for i in range(0, h, 6):  # soft vertical gradient
        d.line([0, i, w, i], fill=(24 + i // 30, 39 + i // 30, 62 + i // 25, 255))
    if angle == "detail":
        d.ellipse([w / 2 - 300, h / 2 - 300, w / 2 + 300, h / 2 + 300], fill=TEAL)
        d.ellipse([w / 2 - 120, h / 2 - 120, w / 2 + 120, h / 2 + 120], fill=(255, 230, 180))
        d.text((w / 2 - 170, h / 2 + 320), "USB-C dimmer close-up", font=_font(34), fill=(230, 240, 250))
    else:
        if angle == "in-use":
            d.rectangle([0, h * 0.72, w, h], fill=(92, 64, 44))  # a desk
            d.rectangle([w * 0.58, h * 0.55, w * 0.9, h * 0.72], fill=(220, 225, 235))  # a notebook
        _lamp(d, w // 2 - (120 if angle == "in-use" else 0), h // 2 - 40, 1.6, angle)
    img = Image.alpha_composite(img, layer)
    d2 = ImageDraw.Draw(img)
    d2.rectangle([0, 0, w, 64], fill=(11, 18, 32, 230))
    d2.text((24, 16), f"SAMPLE · Aurora desk lamp · {angle} view", font=_font(28), fill=(230, 240, 250))
    d2.text((w - 330, h - 46), "Synthetic demo image", font=_font(24), fill=(170, 185, 205))
    return img.convert("RGB")


def thumbnail() -> Image.Image:
    img = product_photo("front", (1280, 720))
    d = ImageDraw.Draw(img)
    d.rectangle([60, 470, 860, 650], fill=(11, 18, 32))
    d.text((90, 495), "Meet Aurora", font=_font(72), fill=TEAL)
    d.text((92, 585), "Sample thumbnail · demo only", font=_font(34), fill=(230, 240, 250))
    return img


def video(path: Path, seconds: int = 8, fps: int = 24, size=(1280, 720)) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    w, h = size
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
           "-i", "-", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}",
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-c:a", "aac", "-b:a", "96k", "-shortest", "-movflags", "+faststart", str(path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    frames = seconds * fps
    for i in range(frames):
        t = i / fps
        img = Image.new("RGB", size, CANVAS)
        d = ImageDraw.Draw(img, "RGBA")
        for y in range(0, h, 8):
            d.line([0, y, w, y], fill=(24 + y // 40, 39 + y // 40, 62 + y // 30))
        angle = ANGLES[min(int(t / (seconds / 4)), 3)]
        _lamp(d, w // 2 + int(80 * math.sin(t)), h // 2 - 20, 1.25, angle, glow=0.5 + 0.5 * abs(math.sin(t * 1.5)))
        d.rectangle([0, h - 90, w, h], fill=(11, 18, 32, 220))
        d.text((32, h - 70), "SAMPLE PRODUCT VIDEO · Aurora desk lamp", font=_font(34), fill=(230, 240, 250))
        d.text((w - 260, h - 64), f"{t:4.1f}s · synthetic", font=_font(26), fill=(170, 185, 205))
        proc.stdin.write(img.tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit("ffmpeg failed to render the sample video")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for angle in ANGLES:
        ext = "jpg" if angle == "in-use" else "png"
        product_photo(angle).save(OUT / f"{angle}.{ext}", quality=88)
    thumbnail().save(OUT / "thumbnail.jpg", quality=88)
    video(OUT / "product-demo.mp4")
    for p in sorted(OUT.iterdir()):
        print(f"{p.name:20s} {p.stat().st_size:>10,d} bytes")


if __name__ == "__main__":
    sys.exit(main())
