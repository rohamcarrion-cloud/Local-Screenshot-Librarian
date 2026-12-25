#!/usr/bin/env python3
"""Generate a local PNG screenshot-like image with readable text."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parents[1] / "fixtures" / "sample-screenshot.png"
LINES = [
    "Local Screenshot Librarian",
    "Proof of concept screenshot",
    "Invoice number 44821",
    "Search phrase: oak-table-receipt",
    "Keep the original file unchanged.",
]


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (900, 420), color=(248, 248, 244))
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 32
    )
    y = 40
    for line in LINES:
        draw.text((40, y), line, fill=(20, 20, 20), font=font)
        y += 64
    image.save(OUT, format="PNG")
    print(OUT)


if __name__ == "__main__":
    main()
