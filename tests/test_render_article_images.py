"""Tests for scripts/render_article_images.py.

Chrome itself is not run here. These cover how a template names its output,
how the measured height is read back, the PNG header check, and that every
template in the repository has its rendered image committed.
"""

from __future__ import annotations

import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import render_article_images as render  # noqa: E402


def png_header(width: int, height: int) -> bytes:
    return render.PNG_SIGNATURE + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)


class RenderArticleImagesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def template(self, output: str | None) -> Path:
        meta = f'<meta name="output" content="{output}">' if output is not None else ""
        path = self.root / "design" / "card.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"<!doctype html><head>{meta}</head>", encoding="utf-8")
        return path

    def test_output_is_a_2x_png_inside_the_root(self) -> None:
        path = self.template("content/articles/a/card@2x.png")

        self.assertEqual(
            render.output_path(path, root=self.root),
            (self.root / "content/articles/a/card@2x.png").resolve(),
        )

    def test_bad_outputs_are_rejected(self) -> None:
        for output in (None, "../card@2x.png", "content/card@2x.jpg", "content/card.png"):
            with self.subTest(output=output):
                with self.assertRaises(render.RenderError):
                    render.output_path(self.template(output), root=self.root)

    def test_height_comes_from_the_dumped_dom(self) -> None:
        self.assertEqual(render.parse_render_height('<html lang="zh" data-render-height="836">'), 836)
        for dom in ("<html>", '<html data-render-height="0">'):
            with self.subTest(dom=dom):
                with self.assertRaises(render.RenderError):
                    render.parse_render_height(dom)

    def test_png_size_reads_the_header(self) -> None:
        good = self.root / "good.png"
        good.write_bytes(png_header(1200, 1672))
        bad = self.root / "bad.png"
        bad.write_bytes(b"GIF89a" + bytes(18))

        self.assertEqual(render.png_size(good), (1200, 1672))
        with self.assertRaises(render.RenderError):
            render.png_size(bad)

    def test_every_template_has_its_image_committed(self) -> None:
        templates = sorted(render.TEMPLATE_DIR.rglob("*.html"))
        self.assertTrue(templates)
        for template in templates:
            with self.subTest(template=template.name):
                target = render.output_path(template)
                self.assertTrue(target.is_file(), f"render {template.name} with scripts/render_article_images.py")
                self.assertEqual(render.png_size(target)[0], render.CANVAS_WIDTH * render.SCALE)


if __name__ == "__main__":
    unittest.main()
