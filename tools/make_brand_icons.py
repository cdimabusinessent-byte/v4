"""Build Beacon brand icons from the logo source image.

The source art is one tall lockup: the emblem (beacon rays, rising arrow, MT5
mark) above the words "BEACON / AUTOMATED TRADING BOT". An icon needs the
emblem only, so this script crops the emblem and never the words.

Usage:
    python tools/make_brand_icons.py path/to/beacon-logo.webp

Outputs, all overwritten:
    app/static/favicon.png              64x64 square tab icon
    app/static/favicon-32.png           32x32
    app/static/icons/beacon-mark.png    128x128, the logo tile in the top bar
    app/static/icons/beacon-192.png     192x192, PWA
    app/static/icons/beacon-512.png     512x512, PWA
    app/static/icons/beacon-apple-180.png 180x180, Apple home screen
    app/static/icons/beacon-maskable-512.png 512x512, Android maskable

Keep the manifest and the templates on these file names.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageEnhance

PROJECT = Path(__file__).resolve().parents[1]
STATIC = PROJECT / "app" / "static"
ICONS = STATIC / "icons"

# Emblem box inside the 719x768 source. Tuned to the delivered art: it keeps
# every ray and the arrow, and stops above the word BEACON.
EMBLEM_BOX = (185, 96, 597, 432)
# The same emblem with no empty edge, for the small sizes, where every pixel
# of art counts.
TIGHT_BOX = (192, 108, 592, 428)
BACKGROUND = (8, 13, 24)  # #080D18, the site background


def emblem(source: Image.Image, box: tuple[int, int, int, int] = EMBLEM_BOX) -> Image.Image:
    """The emblem alone, cut out of the lockup."""
    return source.crop(box)


def boost(art: Image.Image) -> Image.Image:
    """Lift the art a little. The source art is dark, and at 32 px it reads as
    a grey blob without this."""
    art = ImageEnhance.Brightness(art).enhance(1.22)
    art = ImageEnhance.Contrast(art).enhance(1.12)
    return ImageEnhance.Color(art).enhance(1.1)


def square(art: Image.Image, side: int, inset: float) -> Image.Image:
    """Centre the art on a square canvas of the site background.

    ``inset`` is the free edge as a share of the side, so 0.06 keeps 6% of the
    canvas empty on each edge.
    """
    inner = max(1, round(side * (1 - 2 * inset)))
    art = art.copy()
    art.thumbnail((inner, inner), Image.LANCZOS)
    canvas = Image.new("RGB", (side, side), BACKGROUND)
    canvas.paste(art, ((side - art.width) // 2, (side - art.height) // 2))
    return canvas


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    source_path = Path(argv[1])
    if not source_path.is_file():
        print(f"Source image not found: {source_path}")
        return 2

    ICONS.mkdir(parents=True, exist_ok=True)
    with Image.open(source_path) as raw:
        art = emblem(raw.convert("RGB"))
        small = boost(emblem(raw.convert("RGB"), TIGHT_BOX))

    outputs = {
        STATIC / "favicon.png": square(small, 64, 0.02),
        STATIC / "favicon-32.png": square(small, 32, 0.02),
        ICONS / "beacon-mark.png": square(small, 128, 0.02),
        ICONS / "beacon-192.png": square(small, 192, 0.03),
        ICONS / "beacon-512.png": square(art, 512, 0.05),
        ICONS / "beacon-apple-180.png": square(small, 180, 0.05),
        # A maskable icon is cropped by the launcher, so the art stays inside
        # the middle 76% to survive any mask shape.
        ICONS / "beacon-maskable-512.png": square(art, 512, 0.12),
    }
    for path, image in outputs.items():
        image.save(path, optimize=True)
        print(f"wrote {path.relative_to(PROJECT)} {image.width}x{image.height}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
