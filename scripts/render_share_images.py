#!/usr/bin/env python3
"""Render the link-preview cards in design/share-images/ to PNG files.

Each template is a 600x315 HTML page whose ``<meta name="output">`` names a
PNG in ``site/assets/og/``. Headless Chrome takes a screenshot at twice that
size, the 1200x630 that Facebook, LINE, Slack and X use for a large preview.
The pages' ``og:image`` tags point at these cards, and the build uses
``articles.png`` and ``engineering-articles.png`` for article and series
links that have no usable image of their own.

    python3 scripts/render_share_images.py            # every card
    python3 scripts/render_share_images.py FILE ...   # only these

It finds and runs Chrome like ``scripts/render_article_images.py``. This is
a local tool: the rendered cards are committed, and CI only checks that each
template has its card.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    # Running as a script: make the ``scripts`` package importable.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.render_article_images import (  # noqa: E402
    OUTPUT_META,
    SCALE,
    RenderError,
    find_chrome,
    png_size,
    run_chrome,
)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "design" / "share-images"
OUTPUT_DIR = Path("site") / "assets" / "og"
CARD_WIDTH = 600
CARD_HEIGHT = 315


def output_path(template: Path, root: Path = ROOT) -> Path:
    """Return the PNG a template names, which must sit in ``site/assets/og/``."""
    match = OUTPUT_META.search(template.read_text(encoding="utf-8"))
    if not match:
        raise RenderError(f'{template}: missing <meta name="output">')
    target = (root / match.group(1)).resolve()
    if target.parent != (root / OUTPUT_DIR).resolve() or target.suffix.lower() != ".png":
        raise RenderError(f"{template}: output must be a .png in {OUTPUT_DIR.as_posix()}/")
    return target


def render(template: Path, executable: str, profile: Path) -> tuple[Path, tuple[int, int]]:
    target = output_path(template)
    target.parent.mkdir(parents=True, exist_ok=True)
    run_chrome(
        executable,
        profile,
        f"--screenshot={target}",
        f"--window-size={CARD_WIDTH},{CARD_HEIGHT}",
        f"--force-device-scale-factor={SCALE}",
        template.resolve().as_uri(),
    )
    size = png_size(target)
    expected = (CARD_WIDTH * SCALE, CARD_HEIGHT * SCALE)
    if size != expected:
        raise RenderError(f"{target}: got {size[0]}x{size[1]}, expected {expected[0]}x{expected[1]}")
    return target, size


def _display(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render design/share-images templates to PNG.")
    parser.add_argument("templates", nargs="*", type=Path, help="templates to render (default: all)")
    args = parser.parse_args(argv)
    templates = args.templates or sorted(TEMPLATE_DIR.glob("*.html"))
    if not templates:
        print("No templates found.", file=sys.stderr)
        return 1
    try:
        executable = find_chrome()
        with tempfile.TemporaryDirectory(prefix="render-share-images-") as profile:
            for template in templates:
                target, (width, height) = render(template, executable, Path(profile))
                print(f"{_display(template)} -> {_display(target)} ({width}x{height})")
    except RenderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
