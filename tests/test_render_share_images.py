"""Tests for scripts/render_share_images.py.

Chrome itself is not run here. These cover where a template may write its
card, and that every template has its card committed and every committed
card has its template.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import render_share_images as render  # noqa: E402


class RenderShareImagesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def template(self, output: str | None) -> Path:
        meta = f'<meta name="output" content="{output}">' if output is not None else ""
        path = self.root / "design" / "share-images" / "card.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"<!doctype html><head>{meta}</head>", encoding="utf-8")
        return path

    def test_output_is_a_png_in_the_og_folder(self) -> None:
        path = self.template("site/assets/og/card.png")

        self.assertEqual(render.output_path(path, root=self.root), (self.root / "site/assets/og/card.png").resolve())

    def test_bad_outputs_are_rejected(self) -> None:
        for output in (
            None,
            "site/assets/og/card.jpg",
            "site/assets/og/sub/card.png",
            "site/assets/card.png",
            "site/assets/og/../../card.png",
            "../site/assets/og/card.png",
        ):
            with self.subTest(output=output):
                with self.assertRaises(render.RenderError):
                    render.output_path(self.template(output), root=self.root)

    def test_every_template_has_its_card_and_every_card_its_template(self) -> None:
        templates = sorted(render.TEMPLATE_DIR.glob("*.html"))
        self.assertTrue(templates)
        outputs = set()
        for template in templates:
            with self.subTest(template=template.name):
                target = render.output_path(template)
                outputs.add(target)
                self.assertTrue(target.is_file(), f"render {template.name} with scripts/render_share_images.py")
                self.assertEqual(
                    render.png_size(target),
                    (render.CARD_WIDTH * render.SCALE, render.CARD_HEIGHT * render.SCALE),
                )

        cards = {path.resolve() for path in (ROOT / render.OUTPUT_DIR).glob("*.png")}
        self.assertEqual(cards - outputs, set(), "every card in site/assets/og/ needs a template")


if __name__ == "__main__":
    unittest.main()
