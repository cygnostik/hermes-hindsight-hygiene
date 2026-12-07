#!/usr/bin/env python3
"""Post-process generated launch media for the Hindsight Hygiene plugin.

Verifies each export's pixel dimensions against the launch contract, then quantizes
every PNG to a 256-colour palette in which the compositor's exact text colours are
forced into reserved slots before Floyd-Steinberg dithering.

Why the forced slots: a plain adaptive palette lets rare accent colours (the mint
"true" tokens, one pill, one chip) lose their palette entry, silently repainting them
beige. Reserving their exact values keeps terminal readouts true to the design while
the dither handles the atmospheric gradients, and lands every export well under the
plugin scanner's 1 MB single-file cap and GitHub's Social-preview budget.

Usage (from the repository root):  python3 media/optimize_media.py
Requires Pillow. Exits non-zero if any contract check fails.
"""
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "docs" / "media"

# name -> (width, height); keep in sync with media/render_media.mjs EXPORTS.
EXPECT = {
    "catalog-banner.png": (1200, 600),          # 2:1 Marketplace card + detail-hero image
    "social-preview.png": (1280, 640),          # GitHub Social preview, solid background
    "readme-hero.png": (1600, 800),             # README lead image
    "screenshot-isolation.png": (1440, 900),    # 16:10 proof screenshot
    "screenshot-guard.png": (1440, 900),
    "screenshot-correction-and-gate.png": (1440, 900),
}

HARD_LIMIT = 1024 * 1024      # scanner single-file cap and GitHub Social preview budget

# Exact text colours used by media/promo.html (keep both in sync).
KEY_COLORS = [
    (127, 224, 192),  # signal mint  (true / ok / gate)
    (255, 215, 154),  # amber-hi     (numbers, command lines)
    (201, 138, 69),   # amber-mid    (JSON keys, chips, labels)
    (239, 226, 200),  # ivory        (string values)
    (201, 182, 152),  # ivory-2      (terminal body text)
    (255, 157, 92),   # warm         (false / null)
]


def quantize_forced(im: Image.Image) -> Image.Image:
    """Adaptive 250-colour palette + the exact key colours in reserved slots."""
    adaptive = 256 - len(KEY_COLORS)
    base = im.quantize(colors=adaptive)
    pal = list((base.getpalette() or [])[: adaptive * 3])
    for c in KEY_COLORS:
        pal.extend(c)
    pal_img = Image.new("P", (1, 1))
    pal_img.putpalette(pal)
    return im.quantize(palette=pal_img, dither=Image.Dither.FLOYDSTEINBERG)


def main() -> int:
    failures = []
    rows = []
    for name, (w, h) in EXPECT.items():
        p = MEDIA / name
        if not p.is_file():
            failures.append(f"missing export: {name}")
            continue
        with Image.open(p) as im:
            if im.size != (w, h):
                failures.append(f"{name}: rendered {im.size}, expected {(w, h)}")
            quantize_forced(im.convert("RGB")).save(p, format="PNG", optimize=True)
        size = p.stat().st_size
        rows.append((name, f"{w}x{h}", f"{size / 1024:.0f} KiB"))
        if size > HARD_LIMIT:
            failures.append(f"{name}: {size} bytes exceeds the 1 MB limit")
    width = max(len(r[0]) for r in rows) if rows else 10
    for name, dims, size in rows:
        print(f"{name.ljust(width)}  {dims:<10} {size:>9}  OK")
    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        return 1
    print("all exports match the launch contract")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
