#!/usr/bin/env python3
"""Render the article image templates in design/article-images/ to PNG files.

Each template is an HTML page whose ``<meta name="output">`` names the PNG to
write, relative to the repository root (usually next to an article's
``zh.md``). Headless Chrome lays the page out once to read its height, which
the template's ``measure.js`` records, then takes a screenshot at twice the
CSS size so the image stays sharp on high-density screens.

    python3 scripts/render_article_images.py            # every template
    python3 scripts/render_article_images.py FILE ...   # only these

Chrome comes from the ``CHROME`` environment variable, else the usual install
locations. It runs with a throwaway profile, so an open Chrome is not touched.
This is a local tool: CI only checks that the rendered images are committed
with the articles that use them.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "design" / "article-images"
CANVAS_WIDTH = 600
SCALE = 2
LAYOUT_HEIGHT = 4000
CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
CHROME_COMMANDS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
OUTPUT_META = re.compile(r'<meta\s+name="output"\s+content="([^"]+)"', re.IGNORECASE)
RENDER_HEIGHT = re.compile(r'data-render-height="(\d+)"')
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class RenderError(Exception):
    """A template that cannot be rendered, or a render that went wrong."""


def find_chrome() -> str:
    configured = os.environ.get("CHROME")
    if configured:
        return configured
    for path in CHROME_PATHS:
        if Path(path).is_file():
            return path
    for name in CHROME_COMMANDS:
        found = shutil.which(name)
        if found:
            return found
    raise RenderError("Chrome not found; set CHROME to its executable")


def output_path(template: Path, root: Path = ROOT) -> Path:
    """Return the PNG a template names: a ``name@2x.png`` inside ``root``.

    The ``@2x`` tells the article build to show the image at half its pixel
    size, which is the canvas width the template was laid out at.
    """
    match = OUTPUT_META.search(template.read_text(encoding="utf-8"))
    if not match:
        raise RenderError(f'{template}: missing <meta name="output">')
    target = (root / match.group(1)).resolve()
    if root.resolve() not in target.parents or target.suffix.lower() != ".png":
        raise RenderError(f"{template}: output must be a .png inside the repository")
    if not target.stem.endswith(f"@{SCALE}x"):
        raise RenderError(f"{template}: name the output like name@{SCALE}x.png")
    return target


def parse_render_height(dom: str) -> int:
    """Read the height ``measure.js`` wrote on ``<html>`` from a dumped DOM."""
    match = RENDER_HEIGHT.search(dom)
    if not match or int(match.group(1)) <= 0:
        raise RenderError("the page did not record its height; does it load measure.js?")
    return int(match.group(1))


def png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[:8] != PNG_SIGNATURE or header[12:16] != b"IHDR":
        raise RenderError(f"{path}: not a PNG file")
    width, height = struct.unpack(">II", header[16:24])
    return width, height


def run_chrome(executable: str, profile: Path, *args: str) -> str:
    command = [
        executable,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--hide-scrollbars",
        "--virtual-time-budget=5000",
        f"--user-data-dir={profile}",
        *args,
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise RenderError(f"Chrome exited with {result.returncode}: {result.stderr.strip()[-500:]}")
    return result.stdout


def render(template: Path, executable: str, profile: Path) -> tuple[Path, tuple[int, int]]:
    target = output_path(template)
    url = template.resolve().as_uri()
    dom = run_chrome(executable, profile, "--dump-dom", f"--window-size={CANVAS_WIDTH},{LAYOUT_HEIGHT}", url)
    height = parse_render_height(dom)
    target.parent.mkdir(parents=True, exist_ok=True)
    run_chrome(
        executable,
        profile,
        f"--screenshot={target}",
        f"--window-size={CANVAS_WIDTH},{height}",
        f"--force-device-scale-factor={SCALE}",
        url,
    )
    size = png_size(target)
    expected = (CANVAS_WIDTH * SCALE, height * SCALE)
    if size != expected:
        raise RenderError(f"{target}: got {size[0]}x{size[1]}, expected {expected[0]}x{expected[1]}")
    return target, size


def _display(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render design/article-images templates to PNG.")
    parser.add_argument("templates", nargs="*", type=Path, help="templates to render (default: all)")
    args = parser.parse_args(argv)
    templates = args.templates or sorted(TEMPLATE_DIR.rglob("*.html"))
    if not templates:
        print("No templates found.", file=sys.stderr)
        return 1
    try:
        executable = find_chrome()
        with tempfile.TemporaryDirectory(prefix="render-article-images-") as profile:
            for template in templates:
                target, (width, height) = render(template, executable, Path(profile))
                print(f"{_display(template)} -> {_display(target)} ({width}x{height})")
    except RenderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
