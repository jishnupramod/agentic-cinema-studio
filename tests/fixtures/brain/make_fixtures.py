"""Regenerates the small fixture images used by the live claude CLI check
(tests/integration/test_claude_live.py).

Run with: uv run python tests/fixtures/brain/make_fixtures.py

Produces two flat-colour drawings, both well under 512x512:
- ref.png: a single red circle — the character's reference sheet.
- take.png: two red circles — the "duplicated character" drift the live
  test expects ClaudeBrain.review_keyframe to catch.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 400
RADIUS = 70
RED = (200, 30, 30)
WHITE = (255, 255, 255)

HERE = Path(__file__).resolve().parent


def _drawing(centers: list[tuple[int, int]]) -> Image.Image:
    img = Image.new("RGB", (SIZE, SIZE), WHITE)
    draw = ImageDraw.Draw(img)
    for cx, cy in centers:
        draw.ellipse((cx - RADIUS, cy - RADIUS, cx + RADIUS, cy + RADIUS), fill=RED)
    return img


def main() -> None:
    _drawing([(SIZE // 2, SIZE // 2)]).save(HERE / "ref.png")
    _drawing([(120, SIZE // 2), (280, SIZE // 2)]).save(HERE / "take.png")


if __name__ == "__main__":
    main()
