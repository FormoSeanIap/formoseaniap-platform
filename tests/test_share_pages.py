"""Tests for the pre-rendered article and series share pages, the edge rewrite to
them, and the link-preview tags of the static pages."""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl

from scripts.articles_core import share_pages
from scripts.articles_core.share_pages import (
    ARTICLE_ID_MAX_LENGTH,
    ARTICLE_ID_PATTERN,
    ShareImage,
    read_image_size,
    render_share_page,
    resolve_share_image,
    select_series_share_image,
    select_share_image,
    series_share_fields,
    share_page_request_uri,
    write_series_share_pages,
    write_share_pages,
)
from scripts.build_articles import (
    ARTICLES_SHARE_IMAGE,
    ENG_ARTICLES_SHARE_IMAGE,
    ArticleRecord,
    build_payloads,
    markdown_to_html,
    series_share_groups,
)
from scripts.site_preview import SitePreviewHandler


ROOT = Path(__file__).resolve().parents[1]
SITE_TEMPLATE = ROOT / "site" / "article.html"
ENG_TEMPLATE = ROOT / "site-eng" / "article.html"
SITE_LIST_TEMPLATE = ROOT / "site" / "articles.html"
ENG_LIST_TEMPLATE = ROOT / "site-eng" / "articles.html"
CANONICAL_FUNCTION = ROOT / "infra" / "cloudfront" / "redirect_to_canonical.js.tftpl"
ENGINEER_FUNCTION = ROOT / "infra" / "cloudfront" / "engineer_path_rewrite.js"
SITE_URL = "https://www.formoseaniap.com"
CANONICAL_HOST = "www.formoseaniap.com"


# --- image fixtures -------------------------------------------------------


def png_bytes(width: int, height: int) -> bytes:
    ihdr = struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def gif_bytes(width: int, height: int) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00"


def jpeg_bytes(width: int, height: int, *, sof_marker: int = 0xC0, fill: bytes = b"") -> bytes:
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = bytes([0xFF, sof_marker]) + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + fill + sof + b"\xff\xd9"


def webp_bytes(payload: bytes) -> bytes:
    return b"RIFF" + struct.pack("<I", 4 + len(payload)) + b"WEBP" + payload


def webp_vp8x_bytes(width: int, height: int) -> bytes:
    return webp_bytes(
        b"VP8X"
        + struct.pack("<I", 10)
        + b"\x00\x00\x00\x00"
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
    )


def webp_vp8_bytes(width: int, height: int) -> bytes:
    return webp_bytes(b"VP8 " + struct.pack("<I", 10) + b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height))


def webp_vp8l_bytes(width: int, height: int) -> bytes:
    bits = (width - 1) | ((height - 1) << 14)
    return webp_bytes(b"VP8L" + struct.pack("<I", 5) + b"\x2f" + bits.to_bytes(4, "little"))


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write_file(self, rel: str, data: bytes | str) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path


# --- head parsing helper ---------------------------------------------------


class HeadTags(HTMLParser):
    """Collects the <head> tags a link-preview crawler reads."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: list[dict[str, str | None]] = []
        self.links: list[dict[str, str | None]] = []
        self.titles: list[str] = []
        self.html_lang: str | None = None
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta":
            self.meta.append(values)
        elif tag == "link":
            self.links.append(values)
        elif tag == "html":
            self.html_lang = values.get("lang")
        elif tag == "title":
            self._in_title = True
            self.titles.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.titles[-1] += data

    def values(self, attr: str, name: str) -> list[str | None]:
        return [tag.get("content") for tag in self.meta if tag.get(attr) == name]

    def canonical(self) -> list[str | None]:
        return [tag.get("href") for tag in self.links if tag.get("rel") == "canonical"]


def parse_head(page: str) -> HeadTags:
    parser = HeadTags()
    parser.feed(page[: page.index("</head>")])
    return parser


# --- read_image_size ---------------------------------------------------------


class ReadImageSizeTests(TempDirTestCase):
    def size_of(self, data: bytes) -> tuple[int, int] | None:
        return read_image_size(self.write_file("image.bin", data))

    def test_reads_png_gif_and_webp_sizes(self) -> None:
        self.assertEqual(self.size_of(png_bytes(1200, 630)), (1200, 630))
        self.assertEqual(self.size_of(gif_bytes(320, 240)), (320, 240))
        self.assertEqual(self.size_of(webp_vp8x_bytes(1600, 900)), (1600, 900))
        self.assertEqual(self.size_of(webp_vp8_bytes(800, 600)), (800, 600))
        self.assertEqual(self.size_of(webp_vp8l_bytes(640, 480)), (640, 480))

    def test_reads_jpeg_sizes_after_other_segments(self) -> None:
        self.assertEqual(self.size_of(jpeg_bytes(1024, 768)), (1024, 768))
        self.assertEqual(self.size_of(jpeg_bytes(1024, 768, sof_marker=0xC2)), (1024, 768))
        self.assertEqual(self.size_of(jpeg_bytes(300, 200, fill=b"\xff\xff")), (300, 200))

    def test_unreadable_or_unsupported_files_give_none(self) -> None:
        self.assertIsNone(self.size_of(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"))
        self.assertIsNone(self.size_of(b"\x89PNG\r\n\x1a\n"))
        self.assertIsNone(self.size_of(png_bytes(0, 630)))
        self.assertIsNone(self.size_of(b"\xff\xd8\xff\xda\x00\x08garbage"))
        self.assertIsNone(self.size_of(b"\xff\xd8\x00\x00"))
        self.assertIsNone(self.size_of(webp_bytes(b"VP8 " + b"\x00" * 14)))
        self.assertIsNone(read_image_size(self.tmp / "missing.png"))


# --- image selection ----------------------------------------------------------


class ShareImageSelectionTests(TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_file("assets/og/default.png", png_bytes(1200, 630))

    def resolve(self, ref: object) -> ShareImage | None:
        return resolve_share_image(ref, site_dir=self.tmp, site_url=SITE_URL)

    def test_local_image_becomes_absolute_url_with_size(self) -> None:
        self.write_file("assets/articles/demo/cover.png", png_bytes(1200, 630))

        expected = ShareImage(f"{SITE_URL}/assets/articles/demo/cover.png", 1200, 630)
        self.assertEqual(self.resolve("assets/articles/demo/cover.png"), expected)
        self.assertEqual(self.resolve("/assets/articles/demo/cover.png"), expected)
        self.assertEqual(self.resolve("assets/articles/demo/cover.png?v=2#top"), expected)

    def test_spaces_are_percent_encoded_in_the_url(self) -> None:
        self.write_file("assets/articles/a b/cover.jpg", jpeg_bytes(800, 420))

        expected = ShareImage(f"{SITE_URL}/assets/articles/a%20b/cover.jpg", 800, 420)
        self.assertEqual(self.resolve("assets/articles/a b/cover.jpg"), expected)
        self.assertEqual(self.resolve("assets/articles/a%20b/cover.jpg"), expected)

    def test_remote_image_is_used_as_is_without_size(self) -> None:
        self.assertEqual(
            self.resolve("https://cdn.example.com/cover.png"),
            ShareImage("https://cdn.example.com/cover.png"),
        )

    def test_unusable_references_give_none(self) -> None:
        self.write_file("assets/small.png", png_bytes(199, 630))
        self.write_file("assets/icon.svg", "<svg></svg>")
        (self.tmp.parent / f"{self.tmp.name}-outside.png").write_bytes(png_bytes(1200, 630))
        self.addCleanup((self.tmp.parent / f"{self.tmp.name}-outside.png").unlink)

        for ref in (
            None,
            123,
            "",
            "   ",
            "assets/missing.png",
            "assets/small.png",
            "assets/icon.svg",
            "assets",
            f"../{self.tmp.name}-outside.png",
            "//evil.example/cover.png",
            "data:image/png;base64,AAAA",
            "javascript:alert(1)",
        ):
            with self.subTest(ref=ref):
                self.assertIsNone(self.resolve(ref))

    def test_oversized_file_is_skipped(self) -> None:
        self.write_file("assets/big.png", png_bytes(1200, 630) + b"\x00" * 64)

        with mock.patch.object(share_pages, "MAX_IMAGE_BYTES", 64):
            self.assertIsNone(self.resolve("assets/big.png"))

    def test_fields_are_tried_in_order_then_default(self) -> None:
        self.write_file("assets/cover.png", png_bytes(1200, 630))
        self.write_file("assets/series.png", png_bytes(900, 900))
        self.write_file("assets/tiny.png", png_bytes(100, 100))

        def pick(article: dict[str, object]) -> ShareImage:
            return select_share_image(article, site_dir=self.tmp, site_url=SITE_URL)

        self.assertEqual(
            pick({"preview_image": "assets/cover.png", "series_preview_image": "assets/series.png"}).url,
            f"{SITE_URL}/assets/cover.png",
        )
        self.assertEqual(
            pick({"preview_image": "assets/tiny.png", "cover_image": None, "series_preview_image": "assets/series.png"}).url,
            f"{SITE_URL}/assets/series.png",
        )
        self.assertEqual(
            pick({"preview_image": "assets/tiny.png", "cover_image": "assets/missing.png"}),
            ShareImage(f"{SITE_URL}/assets/og/default.png", 1200, 630),
        )

    def test_twitter_card_depends_on_shape(self) -> None:
        self.assertEqual(ShareImage("u").twitter_card, "summary_large_image")
        self.assertEqual(ShareImage("u", 1200, 630).twitter_card, "summary_large_image")
        self.assertEqual(ShareImage("u", 800, 727).twitter_card, "summary")
        self.assertEqual(ShareImage("u", 299, 157).twitter_card, "summary")


# --- render_share_page ------------------------------------------------------


def sample_article(**overrides: object) -> dict[str, object]:
    article: dict[str, object] = {
        "id": "demo-article",
        "lang": "en",
        "title": "Demo Article",
        "excerpt": "A short excerpt.",
        "published_at": "2026-01-02",
        "updated_at": None,
        "page_url": "article.html?id=demo-article&lang=en",
    }
    article.update(overrides)
    return article


class RenderSharePageTests(unittest.TestCase):
    image = ShareImage(f"{SITE_URL}/assets/articles/demo/cover.png", 1200, 630)

    def render(self, template: str, **overrides: object) -> str:
        article = sample_article(**overrides)
        canonical = f"{SITE_URL}/{article['page_url']}"
        return render_share_page(template, article, canonical_url=canonical, image=self.image)

    def test_real_templates_get_one_set_of_article_tags(self) -> None:
        for template_path, prefix in ((SITE_TEMPLATE, "Portfolio"), (ENG_TEMPLATE, "Engineering")):
            with self.subTest(template=template_path.parent.name):
                template = template_path.read_text(encoding="utf-8")
                page = self.render(template)
                head = parse_head(page)

                self.assertEqual(head.titles, [f"{prefix} | Demo Article"])
                self.assertEqual(head.values("name", "description"), ["A short excerpt."])
                self.assertEqual(head.canonical(), [f"{SITE_URL}/article.html?id=demo-article&lang=en"])
                self.assertEqual(head.values("property", "og:type"), ["article"])
                self.assertEqual(len(head.values("property", "og:site_name")), 1)
                self.assertEqual(head.values("property", "og:title"), ["Demo Article"])
                self.assertEqual(head.values("property", "og:description"), ["A short excerpt."])
                self.assertEqual(head.values("property", "og:url"), head.canonical())
                self.assertEqual(head.values("property", "og:locale"), ["en_US"])
                self.assertEqual(head.values("property", "og:image"), [self.image.url])
                self.assertEqual(head.values("property", "og:image:width"), ["1200"])
                self.assertEqual(head.values("property", "og:image:height"), ["630"])
                self.assertEqual(head.values("property", "article:published_time"), ["2026-01-02"])
                self.assertEqual(head.values("property", "article:modified_time"), [])
                self.assertEqual(head.values("name", "twitter:card"), ["summary_large_image"])
                self.assertEqual(head.values("name", "twitter:title"), ["Demo Article"])
                self.assertEqual(head.values("name", "twitter:description"), ["A short excerpt."])
                self.assertEqual(head.values("name", "twitter:image"), [self.image.url])
                self.assertEqual(head.html_lang, "en")
                self.assertNotIn("Article detail page.", page)
                self.assertEqual(page[page.index("</head>") :], template[template.index("</head>") :])

    def test_zh_article_sets_language_and_locale(self) -> None:
        page = self.render(SITE_TEMPLATE.read_text(encoding="utf-8"), lang="zh", title="中文標題")
        head = parse_head(page)

        self.assertEqual(head.html_lang, "zh-Hant")
        self.assertEqual(head.values("property", "og:locale"), ["zh_TW"])
        self.assertEqual(head.titles, ["Portfolio | 中文標題"])

    def test_values_are_escaped(self) -> None:
        title = 'Tom & "Jerry" <script>alert(1)</script>'
        excerpt = "It's <b>bold</b>\n  and\tspaced"
        page = self.render(SITE_TEMPLATE.read_text(encoding="utf-8"), title=title, excerpt=excerpt)
        head_html = page[: page.index("</head>")]
        head = parse_head(page)

        self.assertNotIn("<script>alert(1)", head_html)
        self.assertNotIn("<b>", head_html)
        self.assertEqual(head.values("property", "og:title"), [title])
        self.assertEqual(head.titles, [f"Portfolio | {title}"])
        self.assertEqual(head.values("name", "description"), ["It's <b>bold</b> and spaced"])

    def test_description_falls_back_to_title_and_modified_time_is_optional(self) -> None:
        page = self.render(SITE_TEMPLATE.read_text(encoding="utf-8"), excerpt="  ", updated_at="2026-02-03")
        head = parse_head(page)

        self.assertEqual(head.values("name", "description"), ["Demo Article"])
        self.assertEqual(head.values("property", "og:description"), ["Demo Article"])
        self.assertEqual(head.values("property", "article:modified_time"), ["2026-02-03"])

    def test_image_without_size_omits_dimensions(self) -> None:
        article = sample_article()
        page = render_share_page(
            SITE_TEMPLATE.read_text(encoding="utf-8"),
            article,
            canonical_url=f"{SITE_URL}/{article['page_url']}",
            image=ShareImage("https://cdn.example.com/cover.png"),
        )
        head = parse_head(page)

        self.assertEqual(head.values("property", "og:image"), ["https://cdn.example.com/cover.png"])
        self.assertEqual(head.values("property", "og:image:width"), [])

    def test_broken_templates_are_rejected(self) -> None:
        good = (
            '<html lang="en">\n<head>\n  <meta name="viewport" content="width=device-width" />\n'
            "  <title>Portfolio | Article</title>\n</head>\n<body></body>\n</html>\n"
        )
        self.render(good)

        broken = {
            "no head end": good.replace("</head>", ""),
            "no title": good.replace("  <title>Portfolio | Article</title>\n", ""),
            "title without prefix": good.replace("Portfolio | Article", "Article"),
            "two titles": good.replace("</head>", "<title>A | B</title></head>"),
            "no html lang": good.replace(' lang="en"', ""),
            "no viewport": good.replace('  <meta name="viewport" content="width=device-width" />\n', ""),
        }
        for name, template in broken.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.render(template)


# --- write_share_pages --------------------------------------------------------


class WriteSharePagesTests(TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.site_dir = self.tmp / "site"
        self.write_file("site/assets/og/default.png", png_bytes(1200, 630))
        self.template = self.write_file("site/article.html", SITE_TEMPLATE.read_text(encoding="utf-8"))
        self.out_dir = self.site_dir / "article"

    def write(self, articles: list[dict[str, object]], *, url_prefix: str = "/") -> int:
        return write_share_pages(
            articles,
            template_path=self.template,
            out_dir=self.out_dir,
            site_dir=self.site_dir,
            site_url=SITE_URL + "/",
            url_prefix=url_prefix,
        )

    def test_writes_one_page_per_article_and_drops_stale_pages(self) -> None:
        stale = self.write_file("site/article/en/removed-article.html", "old")

        count = self.write(
            [
                sample_article(),
                sample_article(lang="zh", title="示範", page_url="article.html?id=demo-article&lang=zh"),
            ]
        )

        self.assertEqual(count, 2)
        self.assertFalse(stale.exists())
        self.assertEqual(
            sorted(p.relative_to(self.out_dir).as_posix() for p in self.out_dir.rglob("*.html")),
            ["en/demo-article.html", "zh/demo-article.html"],
        )
        zh_head = parse_head((self.out_dir / "zh" / "demo-article.html").read_text(encoding="utf-8"))
        self.assertEqual(zh_head.canonical(), [f"{SITE_URL}/article.html?id=demo-article&lang=zh"])
        self.assertEqual(zh_head.values("property", "og:image"), [f"{SITE_URL}/assets/og/default.png"])

    def test_engineering_prefix_goes_into_the_canonical_url(self) -> None:
        self.write([sample_article()], url_prefix="/engineer/")

        head = parse_head((self.out_dir / "en" / "demo-article.html").read_text(encoding="utf-8"))
        self.assertEqual(head.canonical(), [f"{SITE_URL}/engineer/article.html?id=demo-article&lang=en"])

    def test_article_the_edge_cannot_route_to_fails_the_build(self) -> None:
        for overrides in ({"id": "Bad_Id"}, {"id": "a" * (ARTICLE_ID_MAX_LENGTH + 1)}, {"lang": "fr"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.write([sample_article(**overrides)])

    def test_pages_from_build_payloads(self) -> None:
        self.write_file("site/assets/articles/others/demo/cover.png", png_bytes(1200, 630))
        body = "Body text."
        record = ArticleRecord(
            meta={
                "id": "demo-article",
                "lang": "en",
                "title": "Payload Title",
                "slug": "demo-article",
                "excerpt": "Payload excerpt.",
                "category": "other",
                "subcategory_id": "others",
                "subcategory_label": "Others",
                "tags": [],
                "published_at": "2026-01-01",
                "updated_at": None,
                "read_time": 1,
                "external_url": None,
                "cover_image": "/assets/articles/others/demo/cover.png",
                "series_cover_image": None,
                "draft": False,
                "series_id": None,
                "series_title": None,
                "series_order": None,
                "part_number": None,
            },
            body_markdown=body,
            body_html=markdown_to_html(body),
            source_rel=Path("others/demo/English/demo.md"),
        )
        payloads = build_payloads([record], {})

        self.assertEqual(self.write(list(payloads["details"].values())), 1)
        head = parse_head((self.out_dir / "en" / "demo-article.html").read_text(encoding="utf-8"))
        self.assertEqual(head.values("property", "og:title"), ["Payload Title"])
        self.assertEqual(head.values("name", "description"), ["Payload excerpt."])
        self.assertEqual(head.canonical(), [f"{SITE_URL}/article.html?id=demo-article&lang=en"])
        self.assertEqual(
            head.values("property", "og:image"),
            [f"{SITE_URL}/assets/articles/others/demo/cover.png"],
        )


# --- series pages -----------------------------------------------------------------


def series_article(article_id: str, lang: str, **overrides: object) -> dict[str, object]:
    article: dict[str, object] = {
        "id": article_id,
        "lang": lang,
        "title": f"{article_id} ({lang})",
        "excerpt": f"Excerpt of {article_id} ({lang}).",
        "series_id": "demo-series",
        "series_title": "Demo Series" if lang == "en" else "示範系列",
        "series_preview_image": None,
        "preview_image": None,
        "cover_image": None,
    }
    article.update(overrides)
    return article


# A two-part bilingual series in reading order: part 1 (en, zh), part 2 (en, zh).
BILINGUAL_SERIES = [
    series_article("part-1", "en"),
    series_article("part-1", "zh"),
    series_article("part-2", "en"),
    series_article("part-2", "zh"),
]


class SeriesShareFieldsTests(unittest.TestCase):
    def test_bilingual_series_variants_mirror_the_list_page(self) -> None:
        lang, title, description, selected = series_share_fields(BILINGUAL_SERIES, "all")
        self.assertEqual((lang, title), ("en", "Demo Series / 示範系列"))
        self.assertEqual(description, "A series of 2 articles. Excerpt of part-1 (en).")
        self.assertEqual(len(selected), 4)

        lang, title, description, selected = series_share_fields(BILINGUAL_SERIES, "en")
        self.assertEqual((lang, title), ("en", "Demo Series"))
        self.assertEqual(description, "A series of 2 articles. Excerpt of part-1 (en).")
        self.assertEqual([article["lang"] for article in selected], ["en", "en"])

        lang, title, description, selected = series_share_fields(BILINGUAL_SERIES, "zh")
        self.assertEqual((lang, title), ("zh", "示範系列"))
        self.assertEqual(description, "系列文章，共 2 篇。Excerpt of part-1 (zh).")
        self.assertEqual([article["lang"] for article in selected], ["zh", "zh"])

    def test_missing_language_falls_back_to_the_whole_series(self) -> None:
        zh_only = [series_article("part-1", "zh"), series_article("part-2", "zh")]

        for variant in ("all", "en", "zh"):
            with self.subTest(variant=variant):
                lang, title, description, selected = series_share_fields(zh_only, variant)
                self.assertEqual((lang, title), ("zh", "示範系列"))
                self.assertEqual(description, "系列文章，共 2 篇。Excerpt of part-1 (zh).")
                self.assertEqual(len(selected), 2)

    def test_single_article_and_missing_text(self) -> None:
        single = [series_article("only", "en", series_title=None)]
        self.assertEqual(series_share_fields(single, "all")[1:3], ("only (en)", "Excerpt of only (en)."))

        no_excerpts = [series_article("a", "en", excerpt=""), series_article("b", "en", excerpt=None)]
        self.assertEqual(series_share_fields(no_excerpts, "en")[2], "A series of 2 articles.")

        bare = [series_article("only", "en", excerpt="  ")]
        self.assertEqual(series_share_fields(bare, "en")[2], "Demo Series")

        with self.assertRaises(ValueError):
            series_share_fields([], "all")


class SeriesShareImageTests(TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_file("assets/og/articles.png", png_bytes(1200, 630))
        self.write_file("assets/series.png", png_bytes(1200, 630))
        self.write_file("assets/part-2.jpg", jpeg_bytes(800, 600))
        self.write_file("assets/tiny.png", png_bytes(100, 100))

    def pick(self, articles: list[dict[str, object]]) -> ShareImage:
        return select_series_share_image(
            articles, site_dir=self.tmp, site_url=SITE_URL, default_image="assets/og/articles.png"
        )

    def test_series_image_first_then_articles_then_default(self) -> None:
        self.assertEqual(
            self.pick([series_article("a", "en", series_preview_image="assets/series.png", preview_image="assets/part-2.jpg")]).url,
            f"{SITE_URL}/assets/series.png",
        )
        self.assertEqual(
            self.pick(
                [
                    series_article("a", "en", series_preview_image="assets/tiny.png", preview_image="assets/tiny.png"),
                    series_article("b", "en", series_preview_image="assets/tiny.png", cover_image="assets/part-2.jpg"),
                ]
            ),
            ShareImage(f"{SITE_URL}/assets/part-2.jpg", 800, 600),
        )
        self.assertEqual(
            self.pick([series_article("a", "en", preview_image="assets/missing.png")]),
            ShareImage(f"{SITE_URL}/assets/og/articles.png", 1200, 630),
        )


class WriteSeriesSharePagesTests(TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.site_dir = self.tmp / "site"
        self.write_file("site/assets/og/articles.png", png_bytes(1200, 630))
        self.write_file("site/assets/series.png", png_bytes(1200, 630))
        self.template = self.write_file("site/articles.html", SITE_LIST_TEMPLATE.read_text(encoding="utf-8"))
        self.out_dir = self.site_dir / "series"

    def write(self, series: dict[str, list[dict[str, object]]], *, url_prefix: str = "/", **kwargs: object) -> int:
        options: dict[str, object] = {
            "template_path": self.template,
            "out_dir": self.out_dir,
            "site_dir": self.site_dir,
            "site_url": SITE_URL + "/",
            "url_prefix": url_prefix,
            "default_image": "assets/og/articles.png",
        }
        options.update(kwargs)
        return write_series_share_pages(series, **options)

    def head(self, rel: str) -> HeadTags:
        return parse_head((self.out_dir / rel).read_text(encoding="utf-8"))

    def test_writes_three_variants_per_series_and_drops_stale_pages(self) -> None:
        stale = self.write_file("site/series/all/removed-series.html", "old")
        series = [dict(article, series_preview_image="assets/series.png") for article in BILINGUAL_SERIES]

        self.assertEqual(self.write({"demo-series": series}), 3)

        self.assertFalse(stale.exists())
        self.assertEqual(
            sorted(p.relative_to(self.out_dir).as_posix() for p in self.out_dir.rglob("*.html")),
            ["all/demo-series.html", "en/demo-series.html", "zh/demo-series.html"],
        )
        all_head = self.head("all/demo-series.html")
        self.assertEqual(all_head.canonical(), [f"{SITE_URL}/articles.html?series=demo-series"])
        self.assertEqual(all_head.values("property", "og:url"), all_head.canonical())
        self.assertEqual(all_head.values("property", "og:title"), ["Demo Series / 示範系列"])
        self.assertEqual(all_head.titles, ["Portfolio | Demo Series / 示範系列"])
        self.assertEqual(all_head.values("property", "og:type"), ["website"])
        self.assertEqual(all_head.values("property", "og:image"), [f"{SITE_URL}/assets/series.png"])
        self.assertEqual(all_head.html_lang, "en")

        zh_head = self.head("zh/demo-series.html")
        self.assertEqual(zh_head.canonical(), [f"{SITE_URL}/articles.html?lang=zh&series=demo-series"])
        self.assertEqual(zh_head.values("property", "og:title"), ["示範系列"])
        self.assertEqual(zh_head.values("name", "description"), ["系列文章，共 2 篇。Excerpt of part-1 (zh)."])
        self.assertEqual(zh_head.values("property", "og:locale"), ["zh_TW"])
        self.assertEqual(zh_head.html_lang, "zh-Hant")

    def test_real_list_templates_get_one_set_of_series_tags(self) -> None:
        for template_path, prefix, url_prefix in (
            (SITE_LIST_TEMPLATE, "Portfolio", "/"),
            (ENG_LIST_TEMPLATE, "Engineering", "/engineer/"),
        ):
            with self.subTest(template=template_path.parent.name):
                template = template_path.read_text(encoding="utf-8")
                self.template.write_text(template, encoding="utf-8")
                self.write({"demo-series": BILINGUAL_SERIES}, url_prefix=url_prefix)
                page = (self.out_dir / "en" / "demo-series.html").read_text(encoding="utf-8")
                head = parse_head(page)

                self.assertEqual(head.titles, [f"{prefix} | Demo Series"])
                self.assertEqual(head.canonical(), [f"{SITE_URL}{url_prefix}articles.html?lang=en&series=demo-series"])
                for attr, name in (
                    ("name", "description"),
                    ("property", "og:type"),
                    ("property", "og:site_name"),
                    ("property", "og:title"),
                    ("property", "og:description"),
                    ("property", "og:url"),
                    ("property", "og:image"),
                    ("name", "twitter:card"),
                    ("name", "twitter:title"),
                    ("name", "twitter:image"),
                ):
                    self.assertEqual(len(head.values(attr, name)), 1, name)
                # The list page's own card alt text describes its card, not this image.
                self.assertEqual(head.values("property", "og:image:alt"), [])
                self.assertEqual(head.values("name", "twitter:image:alt"), [])
                self.assertEqual(head.values("property", "og:image"), [f"{SITE_URL}/assets/og/articles.png"])
                self.assertEqual(page[page.index("</head>") :], template[template.index("</head>") :])

    def test_series_the_edge_cannot_route_to_fails_the_build(self) -> None:
        for series_id in ("Bad_Id", "a" * (ARTICLE_ID_MAX_LENGTH + 1), ""):
            with self.subTest(series_id=series_id), self.assertRaises(ValueError):
                self.write({series_id: BILINGUAL_SERIES})

    def test_missing_default_image_fails_the_build(self) -> None:
        with self.assertRaises(ValueError):
            self.write({"demo-series": BILINGUAL_SERIES}, default_image="assets/og/missing.png")
        with self.assertRaises(ValueError):
            write_share_pages(
                [sample_article()],
                template_path=SITE_TEMPLATE,
                out_dir=self.site_dir / "article",
                site_dir=self.site_dir,
                site_url=SITE_URL,
                url_prefix="/",
                default_image="assets/og/missing.png",
            )

    def test_pages_from_build_payloads(self) -> None:
        def record(article_id: str, part: int, published_at: str) -> ArticleRecord:
            body = "Body text."
            return ArticleRecord(
                meta={
                    "id": article_id,
                    "lang": "en",
                    "title": f"Part {part}",
                    "slug": article_id,
                    "excerpt": f"Excerpt of part {part}.",
                    "category": "technical",
                    "subcategory_id": "others",
                    "subcategory_label": "Others",
                    "tags": [],
                    "published_at": published_at,
                    "updated_at": None,
                    "read_time": 1,
                    "external_url": None,
                    "cover_image": None,
                    "series_cover_image": "/assets/series.png",
                    "draft": False,
                    "series_id": "payload-series",
                    "series_title": "Payload Series",
                    "series_order": None,
                    "part_number": part,
                },
                body_markdown=body,
                body_html=markdown_to_html(body),
                source_rel=Path(f"technical/payload/Part{part}/en.md"),
            )

        # Part 2 is newer, so the index lists it first; the series starts at part 1.
        payloads = build_payloads([record("payload-part-2", 2, "2026-02-01"), record("payload-part-1", 1, "2026-01-01")], {})
        groups = series_share_groups(payloads["index"]["articles"])

        self.assertEqual(list(groups), ["payload-series"])
        self.assertEqual([item["id"] for item in groups["payload-series"]], ["payload-part-1", "payload-part-2"])
        self.assertEqual(self.write(groups, url_prefix="/engineer/"), 3)
        head = self.head("all/payload-series.html")
        self.assertEqual(head.values("property", "og:title"), ["Payload Series"])
        self.assertEqual(head.values("name", "description"), ["A series of 2 articles. Excerpt of part 1."])
        self.assertEqual(head.canonical(), [f"{SITE_URL}/engineer/articles.html?series=payload-series"])
        self.assertEqual(head.values("property", "og:image"), [f"{SITE_URL}/assets/series.png"])


# --- static page link-preview tags ------------------------------------------------

# Each page with its own link-preview card in site/assets/og/.
PAGE_SHARE_CARDS = {
    "site/index.html": "default.png",
    "site/about.html": "about.png",
    "site/projects.html": "projects.png",
    "site/podcasts.html": "podcasts.png",
    "site/artworks.html": "artworks.png",
    "site/articles.html": "articles.png",
    "site-eng/index.html": "engineering.png",
    "site-eng/projects.html": "engineering-projects.png",
    "site-eng/articles.html": "engineering-articles.png",
}


class StaticPageShareTagsTests(unittest.TestCase):
    def test_each_page_names_its_own_card_with_matching_text(self) -> None:
        for rel, card in PAGE_SHARE_CARDS.items():
            with self.subTest(page=rel):
                head = parse_head((ROOT / rel).read_text(encoding="utf-8"))
                image_url = f"{SITE_URL}/assets/og/{card}"

                self.assertEqual(read_image_size(ROOT / "site" / "assets" / "og" / card), (1200, 630))
                self.assertEqual(head.values("property", "og:image"), [image_url])
                self.assertEqual(head.values("name", "twitter:image"), [image_url])
                self.assertEqual(head.values("property", "og:image:width"), ["1200"])
                self.assertEqual(head.values("property", "og:image:height"), ["630"])
                self.assertEqual(head.values("name", "twitter:card"), ["summary_large_image"])

                alt = head.values("property", "og:image:alt")
                self.assertEqual(len(alt), 1)
                self.assertTrue(alt[0])
                self.assertEqual(head.values("name", "twitter:image:alt"), alt)

                title = head.values("property", "og:title")
                self.assertEqual(len(title), 1)
                self.assertIn("Sêng-Gān Ia̍p", title[0])
                self.assertEqual(head.values("name", "twitter:title"), title)

                description = head.values("name", "description")
                self.assertEqual(len(description), 1)
                self.assertTrue(description[0])
                self.assertEqual(head.values("property", "og:description"), description)
                self.assertEqual(head.values("name", "twitter:description"), description)

    def test_every_og_image_on_a_page_exists(self) -> None:
        pages = sorted((ROOT / "site").glob("*.html")) + sorted((ROOT / "site-eng").glob("*.html"))
        for page in pages:
            head = parse_head(page.read_text(encoding="utf-8"))
            for url in head.values("property", "og:image") + head.values("name", "twitter:image"):
                with self.subTest(page=page.relative_to(ROOT).as_posix(), url=url):
                    self.assertTrue(str(url).startswith(f"{SITE_URL}/assets/og/"))
                    rel = str(url)[len(SITE_URL) + 1 :]
                    self.assertIsNotNone(read_image_size(ROOT / "site" / rel))

    def test_build_fallback_cards_exist(self) -> None:
        for path in (ARTICLES_SHARE_IMAGE, ENG_ARTICLES_SHARE_IMAGE):
            with self.subTest(path=path):
                self.assertEqual(read_image_size(ROOT / "site" / path), (1200, 630))


# --- request routing: Python mirror and CloudFront Functions ---------------------

# (path, query, expected URI or None for "leave the request alone")
ROUTING_CASES: list[tuple[str, str, str | None]] = [
    ("/article.html", "id=abc-1&lang=zh", "/article/zh/abc-1.html"),
    ("/article.html", "id=abc-1&lang=en", "/article/en/abc-1.html"),
    ("/article.html", "lang=zh&id=abc-1", "/article/zh/abc-1.html"),
    ("/article.html", "id=abc-1", "/article/en/abc-1.html"),
    ("/article.html", "id=abc&lang=en&utm_source=x", "/article/en/abc.html"),
    ("/article.html", "id=" + "a" * ARTICLE_ID_MAX_LENGTH, "/article/en/" + "a" * ARTICLE_ID_MAX_LENGTH + ".html"),
    ("/engineer/article.html", "id=abc&lang=zh", "/engineer/article/zh/abc.html"),
    ("/engineer/article.html", "id=abc", "/engineer/article/en/abc.html"),
    ("/article.html", "", None),
    ("/article.html", "lang=en", None),
    ("/article.html", "id=", None),
    ("/article.html", "id", None),
    ("/article.html", "id=abc&lang=fr", None),
    ("/article.html", "id=abc&lang=", None),
    ("/article.html", "id=abc&lang=EN", None),
    ("/article.html", "id=ABC", None),
    ("/article.html", "id=a_b", None),
    ("/article.html", "id=a--b", None),
    ("/article.html", "id=-a", None),
    ("/article.html", "id=a-", None),
    ("/article.html", "id=..%2Fx", None),
    ("/article.html", "id=a.b", None),
    ("/article.html", "id=" + "a" * (ARTICLE_ID_MAX_LENGTH + 1), None),
    ("/article.html", "id=a&id=b", None),
    ("/article.html", "id=abc&lang=en&lang=zh", None),
    ("/engineer/article.html", "id=abc&lang=fr", None),
    ("/articles.html", "id=abc&lang=en", None),
    ("/article.html", "series=abc", None),
    # Series lists: no lang is the "all" copy; other parameters do not matter.
    ("/articles.html", "series=abc-1", "/series/all/abc-1.html"),
    ("/articles.html", "series=abc&lang=zh", "/series/zh/abc.html"),
    ("/articles.html", "lang=en&series=abc", "/series/en/abc.html"),
    ("/articles.html", "lang=zh&category=other&subcategory=others&series=abc", "/series/zh/abc.html"),
    ("/articles.html", "series=abc&tag=t&q=x&search=title", "/series/all/abc.html"),
    ("/articles.html", "series=" + "a" * ARTICLE_ID_MAX_LENGTH, "/series/all/" + "a" * ARTICLE_ID_MAX_LENGTH + ".html"),
    ("/engineer/articles.html", "series=abc", "/engineer/series/all/abc.html"),
    ("/engineer/articles.html", "lang=en&series=abc", "/engineer/series/en/abc.html"),
    ("/articles.html", "", None),
    ("/articles.html", "lang=zh", None),
    ("/articles.html", "series=", None),
    ("/articles.html", "series", None),
    ("/articles.html", "series=abc&lang=fr", None),
    ("/articles.html", "series=abc&lang=", None),
    ("/articles.html", "series=abc&lang=all", None),
    ("/articles.html", "series=abc&lang=en&lang=zh", None),
    ("/articles.html", "series=a&series=b", None),
    ("/articles.html", "series=Bad_Id", None),
    ("/articles.html", "series=..%2Fx", None),
    ("/articles.html", "series=" + "a" * (ARTICLE_ID_MAX_LENGTH + 1), None),
    ("/engineer/articles.html", "series=abc&lang=fr", None),
    ("/zh/articles.html", "series=abc", None),
    ("/zh/article.html", "id=abc&lang=en", None),
]


class SharePageRequestUriTests(unittest.TestCase):
    def test_routing_cases(self) -> None:
        for path, query, expected in ROUTING_CASES:
            with self.subTest(path=path, query=query):
                self.assertEqual(share_page_request_uri(path, query), expected)


def cloudfront_querystring(query: str) -> dict[str, dict[str, object]]:
    """Build a CloudFront Functions querystring object from a raw query."""
    grouped: dict[str, list[str]] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        grouped.setdefault(key, []).append(value)
    result: dict[str, dict[str, object]] = {}
    for key, values in grouped.items():
        entry: dict[str, object] = {"value": values[0]}
        if len(values) > 1:
            entry["multiValue"] = [{"value": value} for value in values]
        result[key] = entry
    return result


def viewer_request(uri: str, query: str = "", *, host: str = CANONICAL_HOST, method: str = "GET") -> dict[str, object]:
    return {
        "request": {
            "method": method,
            "uri": uri,
            "querystring": cloudfront_querystring(query),
            "headers": {"host": {"value": host}},
        }
    }


NODE_HARNESS = """
const fs = require("fs");
const source = fs.readFileSync(process.argv[2], "utf8");
const handler = new Function(source + "\\nreturn handler;")();
const events = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(events.map((event) => handler(event))));
"""


@unittest.skipUnless(shutil.which("node"), "node is needed to run the CloudFront Functions")
class CloudFrontFunctionTests(TempDirTestCase):
    def render_canonical_function(self) -> Path:
        source = CANONICAL_FUNCTION.read_text(encoding="utf-8")
        # templatefile() treats every ${...} and %{...} as a template directive.
        self.assertEqual(set(re.findall(r"[$%]\{[^}]*\}", source)), {"${canonical_host}"})
        return self.write_file("redirect_to_canonical.js", source.replace("${canonical_host}", CANONICAL_HOST))

    def run_function(self, function_path: Path, events: list[dict[str, object]]) -> list[dict[str, object]]:
        harness = self.write_file("harness.js", NODE_HARNESS)
        result = subprocess.run(
            [shutil.which("node") or "node", str(harness), str(function_path)],
            input=json.dumps(events),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def rewritten_uris(self, function_path: Path, *, engineer: bool) -> list[tuple[str, str, str | None, str]]:
        # Each function only sees its own cache behavior's paths.
        cases = [case for case in ROUTING_CASES if case[0].startswith("/engineer/") == engineer]
        responses = self.run_function(function_path, [viewer_request(path, query) for path, query, _ in cases])
        return [(path, query, expected, response["uri"]) for (path, query, expected), response in zip(cases, responses)]

    def test_canonical_function_matches_python_routing(self) -> None:
        for path, query, expected, uri in self.rewritten_uris(self.render_canonical_function(), engineer=False):
            with self.subTest(path=path, query=query):
                self.assertEqual(uri, expected or path)

    def test_engineer_function_matches_python_routing(self) -> None:
        for path, query, expected, uri in self.rewritten_uris(ENGINEER_FUNCTION, engineer=True):
            with self.subTest(path=path, query=query):
                self.assertEqual(uri, expected or path)

    def test_canonical_function_keeps_redirect_and_preflight(self) -> None:
        redirect, preflight, other, no_query = self.run_function(
            self.render_canonical_function(),
            [
                viewer_request("/article.html", "id=abc&lang=zh", host="formoseaniap.com"),
                viewer_request("/analytics-api/collect", method="OPTIONS"),
                viewer_request("/articles.html", "id=abc"),
                {"request": {"method": "GET", "uri": "/article.html", "headers": {"host": {"value": CANONICAL_HOST}}}},
            ],
        )

        self.assertEqual(redirect["statusCode"], 308)
        self.assertEqual(
            redirect["headers"]["location"]["value"],
            f"https://{CANONICAL_HOST}/article.html?id=abc&lang=zh",
        )
        self.assertEqual(preflight["statusCode"], 204)
        self.assertEqual(other["uri"], "/articles.html")
        self.assertEqual(no_query["uri"], "/article.html")

    def test_engineer_function_still_resolves_directory_requests(self) -> None:
        responses = self.run_function(
            ENGINEER_FUNCTION,
            [
                viewer_request("/engineer"),
                viewer_request("/engineer/"),
                viewer_request("/engineer/articles/"),
                viewer_request("/engineer/projects.html"),
                viewer_request("/article.html", "id=abc&lang=en"),
            ],
        )

        self.assertEqual(
            [response["uri"] for response in responses],
            [
                "/engineer/index.html",
                "/engineer/index.html",
                "/engineer/articles/index.html",
                "/engineer/projects.html",
                "/article.html",
            ],
        )


class EdgeFunctionSourceTests(unittest.TestCase):
    def test_id_rules_match_python(self) -> None:
        for path in (CANONICAL_FUNCTION, ENGINEER_FUNCTION):
            with self.subTest(function=path.name):
                source = path.read_text(encoding="utf-8")
                pattern = re.search(r"var ARTICLE_ID_PATTERN = /\^(.+)\$/;", source)
                max_length = re.search(r"var ARTICLE_ID_MAX_LENGTH = (\d+);", source)
                self.assertIsNotNone(pattern)
                self.assertIsNotNone(max_length)
                self.assertEqual(pattern.group(1), ARTICLE_ID_PATTERN)
                self.assertEqual(int(max_length.group(1)), ARTICLE_ID_MAX_LENGTH)


# --- local preview ------------------------------------------------------------------


class SitePreviewRoutingTests(TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.site = self.tmp / "site"
        self.eng = self.tmp / "site-eng"
        self.template = self.write_file("site/article.html", "template")
        self.copy = self.write_file("site/article/en/abc.html", "copy")
        self.write_file("site-eng/article.html", "eng template")
        self.eng_copy = self.write_file("site-eng/article/zh/abc.html", "eng copy")
        self.list_template = self.write_file("site/articles.html", "list template")
        self.series_copy = self.write_file("site/series/all/abc.html", "series copy")
        self.series_zh_copy = self.write_file("site/series/zh/abc.html", "series zh copy")
        self.write_file("site-eng/articles.html", "eng list template")
        self.eng_series_copy = self.write_file("site-eng/series/en/abc.html", "eng series copy")
        for template, copies in (
            (self.template, (self.copy,)),
            (self.eng / "article.html", (self.eng_copy,)),
            (self.list_template, (self.series_copy, self.series_zh_copy)),
            (self.eng / "articles.html", (self.eng_series_copy,)),
        ):
            os.utime(template, (1_000_000, 1_000_000))
            for copy in copies:
                os.utime(copy, (2_000_000, 2_000_000))

        self.handler = SitePreviewHandler.__new__(SitePreviewHandler)
        self.handler.directory = str(self.site)
        self.handler.eng_directory = str(self.eng)
        self.handler.log_message = mock.Mock()

    def served(self, path: str) -> Path:
        return Path(self.handler.translate_path(path))

    def test_article_urls_serve_the_pre_rendered_copy(self) -> None:
        self.assertEqual(self.served("/article.html?id=abc&lang=en"), self.copy)
        self.assertEqual(self.served("/article.html?id=abc"), self.copy)
        self.assertEqual(self.served("/engineer/article.html?id=abc&lang=zh"), self.eng_copy)
        self.handler.log_message.assert_not_called()

    def test_unknown_article_maps_to_a_missing_copy_like_production(self) -> None:
        self.assertEqual(self.served("/article.html?id=missing&lang=en"), self.site / "article" / "en" / "missing.html")

    def test_other_requests_are_unchanged(self) -> None:
        self.assertEqual(self.served("/article.html?id=Bad_Id&lang=en"), self.template)
        self.assertEqual(self.served("/article.html"), self.template)
        self.assertEqual(self.served("/articles.html?id=abc"), self.list_template)
        self.assertEqual(self.served("/articles.html?series=Bad_Id"), self.list_template)
        self.assertEqual(self.served("/engineer/projects.html"), self.eng / "projects.html")

    def test_series_urls_serve_the_pre_rendered_copy(self) -> None:
        self.assertEqual(self.served("/articles.html?series=abc"), self.series_copy)
        self.assertEqual(self.served("/articles.html?lang=zh&category=other&series=abc"), self.series_zh_copy)
        self.assertEqual(self.served("/engineer/articles.html?series=abc&lang=en"), self.eng_series_copy)
        self.handler.log_message.assert_not_called()

    def test_stale_series_copy_falls_back_to_the_list_template(self) -> None:
        os.utime(self.list_template, (3_000_000, 3_000_000))

        self.assertEqual(self.served("/articles.html?series=abc"), self.list_template)
        self.handler.log_message.assert_called_once()

    def test_stale_copy_falls_back_to_the_template(self) -> None:
        os.utime(self.template, (3_000_000, 3_000_000))

        self.assertEqual(self.served("/article.html?id=abc&lang=en"), self.template)
        self.handler.log_message.assert_called_once()


if __name__ == "__main__":
    unittest.main()
