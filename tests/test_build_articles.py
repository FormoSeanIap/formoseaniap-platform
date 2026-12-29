import re
import struct
import tempfile
import unittest
from pathlib import Path

from scripts.articles_core.images import read_image_size
from scripts.articles_core.markdown import RESERVED_HEADING_IDS
from scripts.build_articles import (
    ArticleRecord,
    add_image_dimensions,
    build_payloads,
    build_series_links,
    build_sitemap_xml,
    derive_subcategory_metadata,
    markdown_to_html,
    markdown_to_plain_text,
    propagate_series_cover_images,
    resolve_frontmatter_asset_ref,
    resolve_local_ref,
    validate_filesystem_safe_rel_path,
)


class MarkdownToHtmlBreakTests(unittest.TestCase):
    def test_single_blank_line_keeps_normal_paragraph_break(self) -> None:
        html = markdown_to_html("First paragraph.\n\nSecond paragraph.")

        self.assertEqual(
            html,
            "<p>First paragraph.</p>\n<p>Second paragraph.</p>",
        )

    def test_standalone_backslash_renders_small_break(self) -> None:
        html = markdown_to_html("First paragraph.\n\n\\\n\nSecond paragraph.")

        self.assertIn('article-break article-break--small', html)
        self.assertNotIn("<p>\\</p>", html)
        self.assertEqual(
            html,
            "<p>First paragraph.</p>\n"
            '<div class="article-break article-break--small" aria-hidden="true"></div>\n'
            "<p>Second paragraph.</p>",
        )

    def test_double_blank_lines_render_large_break(self) -> None:
        html = markdown_to_html("First paragraph.\n\n\nSecond paragraph.")

        self.assertIn('article-break article-break--large', html)
        self.assertEqual(
            html,
            "<p>First paragraph.</p>\n"
            '<div class="article-break article-break--large" aria-hidden="true"></div>\n'
            "<p>Second paragraph.</p>",
        )

    def test_mixed_blocks_preserve_break_markers(self) -> None:
        markdown = (
            "# Heading\n"
            "\n"
            "\n"
            "![Alt](./image.png \"Caption\")\n"
            "\n"
            "\\\n"
            "\n"
            "> quoted text\n"
            "\n"
            "- item one\n"
            "- item two\n"
        )

        html = markdown_to_html(markdown)

        self.assertIn('<h1 id="heading">Heading</h1>', html)
        self.assertIn('article-break article-break--large', html)
        self.assertIn('article-break article-break--small', html)
        self.assertIn('<p class="image-block"><img src="./image.png" alt="Alt" loading="lazy" title="Caption" /></p>', html)
        self.assertIn("<blockquote><p>quoted text</p></blockquote>", html)
        self.assertIn("<ul><li>item one</li><li>item two</li></ul>", html)

    def test_code_blocks_keep_backslashes_literal(self) -> None:
        markdown = (
            "```bash\n"
            "aws ec2 describe-network-interfaces \\\n"
            "  --filters Name=attachment.instance-id,Values=i-123 \\\n"
            "```\n"
            "\n"
            "Next paragraph."
        )

        html = markdown_to_html(markdown)

        self.assertIn("aws ec2 describe-network-interfaces \\\n", html)
        self.assertIn("  --filters Name=attachment.instance-id,Values=i-123 \\", html)
        self.assertNotIn('article-break article-break--small', html)
        self.assertNotIn('article-break article-break--large', html)
        self.assertTrue(html.endswith("<p>Next paragraph.</p>"))

    def test_standalone_embedded_media_line_renders_iframe(self) -> None:
        html = markdown_to_html("[Embedded media](https://www.youtube.com/embed/UY24fK4DJvQ?feature=oembed)")

        self.assertIn('<div class="embedded-media">', html)
        self.assertIn('src="https://www.youtube.com/embed/UY24fK4DJvQ"', html)
        self.assertIn("<iframe", html)
        self.assertNotIn("<a href=", html)

    def test_regular_youtube_link_stays_link(self) -> None:
        html = markdown_to_html(
            "Watch this [video](https://www.youtube.com/watch?v=UY24fK4DJvQ) for reference."
        )

        self.assertIn('<a href="https://www.youtube.com/watch?v=UY24fK4DJvQ"', html)
        self.assertNotIn("<iframe", html)


class MarkdownToHtmlTableTests(unittest.TestCase):
    def test_pipe_table_renders_header_and_body(self) -> None:
        markdown = (
            "Intro paragraph.\n"
            "\n"
            "|  | Role | Location |\n"
            "| --- | :---: | ---: |\n"
            "| **Acme** | SRE \\| Platform | London |\n"
            "| Beta | [Support](https://example.com) |\n"
            "\n"
            "Closing paragraph."
        )

        html = markdown_to_html(markdown)

        self.assertEqual(
            html,
            "<p>Intro paragraph.</p>\n"
            '<div class="table-scroll" tabindex="0"><table>'
            "<thead><tr><th></th><th>Role</th><th>Location</th></tr></thead>"
            "<tbody>"
            "<tr><td><strong>Acme</strong></td><td>SRE | Platform</td><td>London</td></tr>"
            '<tr><td>Beta</td><td><a href="https://example.com" target="_blank" '
            'rel="noopener noreferrer">Support</a></td><td></td></tr>'
            "</tbody></table></div>\n"
            "<p>Closing paragraph.</p>",
        )

    def test_pipe_rows_without_delimiter_stay_paragraph_text(self) -> None:
        html = markdown_to_html("Before\n| not | a table |\nAfter")

        self.assertEqual(html, "<p>Before | not | a table | After</p>")
        self.assertNotIn("<table>", html)

    def test_pipe_rows_inside_code_blocks_stay_literal(self) -> None:
        html = markdown_to_html("```\n| a | b |\n| --- | --- |\n```")

        self.assertEqual(html, "<pre><code>| a | b |\n| --- | --- |</code></pre>")

    def test_header_row_of_empty_cells_leaves_the_header_out(self) -> None:
        html = markdown_to_html("|  |  |\n| --- | --- |\n| 基本 | 考試通知書 |")

        self.assertEqual(
            html,
            '<div class="table-scroll" tabindex="0"><table>'
            "<tbody><tr><td>基本</td><td>考試通知書</td></tr></tbody></table></div>",
        )

    def test_br_inside_a_cell_breaks_the_line(self) -> None:
        html = markdown_to_html(
            "| Item | Notes |\n| --- | --- |\n| 工具 | 2B 鉛筆<br>橡皮擦*2<br/>**計時器** |"
        )

        self.assertIn("<td>2B 鉛筆<br />橡皮擦*2<br /><strong>計時器</strong></td>", html)


class MarkdownToHtmlListTests(unittest.TestCase):
    def test_simple_list_is_unchanged(self) -> None:
        html = markdown_to_html("- one\n- two")

        self.assertEqual(html, "<ul><li>one</li><li>two</li></ul>")

    def test_indented_items_nest_under_the_item_above(self) -> None:
        html = markdown_to_html("- one\n    - one a\n    - one b\n- two")

        self.assertEqual(
            html,
            "<ul><li>one<ul><li>one a</li><li>one b</li></ul></li><li>two</li></ul>",
        )

    def test_nested_ordered_lists_number_each_level(self) -> None:
        html = markdown_to_html("1. first\n    1. inner\n        1. deepest\n2. second")

        self.assertEqual(
            html,
            "<ol><li>first<ol><li>inner<ol><li>deepest</li></ol></li></ol></li><li>second</li></ol>",
        )

    def test_ordered_list_keeps_its_starting_number(self) -> None:
        html = markdown_to_html("Intro.\n\n3. third\n4. fourth")

        self.assertEqual(html, '<p>Intro.</p>\n<ol start="3"><li>third</li><li>fourth</li></ol>')

    def test_indented_blocks_after_a_blank_line_belong_to_the_item(self) -> None:
        markdown = (
            "1. Heading item\n"
            "    \n"
            "    A paragraph under it.\n"
            "    \n"
            "    | a | b |\n"
            "    | --- | --- |\n"
            "    | 1 | 2 |\n"
            "2. Next item\n"
            "\n"
            "After the list."
        )

        html = markdown_to_html(markdown)

        self.assertEqual(
            html,
            "<ol><li><p>Heading item</p><p>A paragraph under it.</p>"
            '<div class="table-scroll" tabindex="0"><table>'
            "<thead><tr><th>a</th><th>b</th></tr></thead>"
            "<tbody><tr><td>1</td><td>2</td></tr></tbody></table></div></li>"
            "<li>Next item</li></ol>\n"
            "<p>After the list.</p>",
        )

    def test_blank_line_before_an_unindented_item_starts_a_new_list(self) -> None:
        html = markdown_to_html("1. one\n\n    detail\n\n2. two")

        self.assertEqual(
            html,
            '<ol><li><p>one</p><p>detail</p></li></ol>\n<ol start="2"><li>two</li></ol>',
        )

    def test_indented_line_right_under_an_item_continues_its_text(self) -> None:
        html = markdown_to_html("- first line\n  second line\n- next")

        self.assertEqual(html, "<ul><li>first line second line</li><li>next</li></ul>")

    def test_unindented_line_after_a_list_stays_after_it(self) -> None:
        html = markdown_to_html("- item\nNot part of the list.")

        self.assertEqual(html, "<ul><li>item</li></ul>\n<p>Not part of the list.</p>")

    def test_switching_markers_starts_a_new_list(self) -> None:
        html = markdown_to_html("- bullet\n1. number")

        self.assertEqual(html, "<ul><li>bullet</li></ul>\n<ol><li>number</li></ol>")


class MarkdownEscapedBlockMarkerTests(unittest.TestCase):
    def test_escaped_markers_stay_paragraph_text(self) -> None:
        html = markdown_to_html(
            "1\\. 甲之行為\n\n\\- not a bullet\n\n\\> not a quote\n\n\\# not a heading\n\n\\| not a table |"
        )

        self.assertEqual(
            html,
            "<p>1. 甲之行為</p>\n"
            "<p>- not a bullet</p>\n"
            "<p>&gt; not a quote</p>\n"
            "<p># not a heading</p>\n"
            "<p>| not a table |</p>",
        )

    def test_backslash_inside_a_line_is_left_alone(self) -> None:
        html = markdown_to_html("Version 1\\. stays")

        self.assertEqual(html, "<p>Version 1\\. stays</p>")

    def test_plain_text_drops_escapes_and_cell_breaks(self) -> None:
        text = markdown_to_plain_text("1\\. 甲之行為\n\n| 基本 | 考試通知書<br>身分證 |")

        self.assertNotIn("\\", text)
        self.assertNotIn("<br>", text)
        self.assertIn("甲之行為", text)


class MarkdownHeadingIdTests(unittest.TestCase):
    """Headings carry ids, so readers can link to a section and the article
    page can build its table of contents."""

    def test_heading_id_comes_from_its_text(self) -> None:
        html = markdown_to_html("## Why Terraform?")

        self.assertEqual(html, '<h2 id="why-terraform">Why Terraform?</h2>')

    def test_chinese_heading_keeps_its_characters_and_drops_punctuation(self) -> None:
        html = markdown_to_html("### 求職時程：前三個月（上）")

        self.assertEqual(html, '<h3 id="求職時程前三個月上">求職時程：前三個月（上）</h3>')

    def test_spaces_between_scripts_become_hyphens(self) -> None:
        html = markdown_to_html("## 在 AI 時代重新找尋生命的意義")

        self.assertIn('<h2 id="在-ai-時代重新找尋生命的意義">', html)

    def test_inline_markup_is_left_out_of_the_id(self) -> None:
        html = markdown_to_html("## Using `kubectl` with **EKS** and [Karpenter](https://karpenter.sh)")

        self.assertIn('<h2 id="using-kubectl-with-eks-and-karpenter">', html)
        self.assertIn("<code>kubectl</code>", html)

    def test_repeated_headings_get_numbered_ids(self) -> None:
        html = markdown_to_html("## Notes\n\n## Notes\n\n### Notes")

        self.assertEqual(re.findall(r'id="([^"]+)"', html), ["notes", "notes-2", "notes-3"])

    def test_heading_matching_a_page_element_id_gets_a_suffix(self) -> None:
        html = markdown_to_html("## Article Body")

        self.assertIn('<h2 id="article-body-2">', html)

    def test_heading_without_usable_text_falls_back_to_section(self) -> None:
        html = markdown_to_html("## ???\n\n## !!!")

        self.assertEqual(re.findall(r'id="([^"]+)"', html), ["section", "section-2"])

    def test_markup_in_a_heading_cannot_break_out_of_the_id_attribute(self) -> None:
        html = markdown_to_html('## "><img src=x onerror=alert(1)>')

        self.assertEqual(
            html,
            '<h2 id="img-srcx-onerroralert1">&quot;&gt;&lt;img src=x onerror=alert(1)&gt;</h2>',
        )

    def test_hash_without_a_space_is_not_a_heading(self) -> None:
        html = markdown_to_html("Closing words.\n\n#SpeakUpForTaiwan")

        self.assertEqual(html, "<p>Closing words.</p>\n<p>#SpeakUpForTaiwan</p>")

    def test_reserved_ids_cover_every_id_on_the_article_pages(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for page in ("site/article.html", "site-eng/article.html"):
            ids = set(re.findall(r'\bid="([^"]+)"', (root / page).read_text(encoding="utf-8")))
            self.assertTrue(ids, page)
            self.assertLessEqual(ids, RESERVED_HEADING_IDS, f"{page} has ids missing from RESERVED_HEADING_IDS")


class LocalAssetResolutionTests(unittest.TestCase):
    def test_invalid_filesystem_chars_are_rejected_for_assets(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            r'filesystem-invalid characters .*reviews/Anime_Manga/Frieren: Beyond Journey\'s End/Shared/image\.png',
        ):
            validate_filesystem_safe_rel_path(
                Path("reviews/Anime_Manga/Frieren: Beyond Journey's End/Shared/image.png")
            )

    def test_parent_shared_asset_path_resolves(self) -> None:
        rewritten = resolve_local_ref(
            Path(
                "reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/English/humanity_part1_philosophy.md"
            ),
            "../Shared/manga_1st_cover.png",
            {},
        )

        self.assertEqual(
            rewritten,
            "assets/articles/reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/Shared/manga_1st_cover.png",
        )

    def test_nested_shared_asset_path_resolves(self) -> None:
        rewritten = resolve_local_ref(
            Path(
                "reviews/Movie/A_Foggy_Tale/English/Part1/en.md"
            ),
            "../../Shared/source_https_www_instagram_com_p_dpsuxclkjzw.png",
            {},
        )

        self.assertEqual(
            rewritten,
            "assets/articles/reviews/Movie/A_Foggy_Tale/Shared/source_https_www_instagram_com_p_dpsuxclkjzw.png",
        )

    def test_filesystem_safe_asset_paths_are_accepted(self) -> None:
        validate_filesystem_safe_rel_path(
            Path("reviews/Anime_Manga/Frieren_Beyond_Journeys_End/Season1_Season2/Shared/image.png")
        )

    def test_frontmatter_cover_path_resolves(self) -> None:
        rewritten = resolve_frontmatter_asset_ref(
            Path(
                "reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/English/humanity_part1_philosophy.md"
            ),
            "../Shared/manga_1st_cover.png",
            "series_cover_image",
        )

        self.assertEqual(
            rewritten,
            "assets/articles/reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/Shared/manga_1st_cover.png",
        )


def exif_block(entries: list[tuple[int, int, object]], byte_order: str = "<") -> bytes:
    """Build EXIF metadata (a TIFF structure) from (tag, type, value) entries.

    Type 3 (SHORT) takes an int; type 5 (RATIONAL) takes a (numerator, denominator) pair.
    """
    header = (b"II" if byte_order == "<" else b"MM") + struct.pack(byte_order + "HI", 42, 8)
    data_offset = 8 + 2 + 12 * len(entries) + 4
    directory = struct.pack(byte_order + "H", len(entries))
    data = b""
    for tag, field_type, value in entries:
        if field_type == 3:
            directory += struct.pack(byte_order + "HHIHH", tag, 3, 1, value, 0)
        else:
            directory += struct.pack(byte_order + "HHII", tag, 5, 1, data_offset + len(data))
            data += struct.pack(byte_order + "II", *value)
    return header + directory + struct.pack(byte_order + "I", 0) + data


def png_bytes(width: int, height: int, exif: bytes | None = None) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + b"\0\0\0\0"

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    if exif is not None:
        data += chunk(b"eXIf", exif)
    return data + chunk(b"IDAT", b"\0" * 16) + chunk(b"IEND", b"")


def jpeg_bytes(width: int, height: int, exif: bytes | None = None, frame_marker: int = 0xC0) -> bytes:
    def segment(marker: int, payload: bytes) -> bytes:
        return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload

    data = b"\xff\xd8" + segment(0xE0, b"JFIF\0\1\1\0\0\1\0\1\0\0")
    if exif is not None:
        data += segment(0xE1, b"Exif\0\0" + exif)
    frame = struct.pack(">BHHB", 8, height, width, 1) + b"\1\x11\0"
    return data + segment(0xDB, b"\0" * 65) + segment(frame_marker, frame) + b"\xff\xd9"


ORIENTATION, X_RESOLUTION, Y_RESOLUTION, RESOLUTION_UNIT = 0x0112, 0x011A, 0x011B, 0x0128
SCREENSHOT_72_DPI = [(ORIENTATION, 3, 1), (X_RESOLUTION, 5, (72, 1)), (Y_RESOLUTION, 5, (72, 1)), (RESOLUTION_UNIT, 3, 2)]
SCREENSHOT_144_DPI = [(X_RESOLUTION, 5, (144, 1)), (Y_RESOLUTION, 5, (144, 1)), (RESOLUTION_UNIT, 3, 2)]


class ImageSizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_png_size_comes_from_its_header(self) -> None:
        self.assertEqual(read_image_size(self.write("a.png", png_bytes(1200, 800))), (1200, 800))

    def test_png_with_72_dpi_exif_keeps_its_size(self) -> None:
        path = self.write("a.png", png_bytes(1200, 800, exif_block(SCREENSHOT_72_DPI)))

        self.assertEqual(read_image_size(path), (1200, 800))

    def test_png_with_144_dpi_exif_has_no_size(self) -> None:
        path = self.write("a.png", png_bytes(1200, 800, exif_block(SCREENSHOT_144_DPI)))

        self.assertIsNone(read_image_size(path))

    def test_jpeg_size_comes_from_its_frame_header(self) -> None:
        baseline = self.write("a.jpg", jpeg_bytes(640, 480, exif_block(SCREENSHOT_72_DPI, byte_order=">")))
        progressive = self.write("b.jpeg", jpeg_bytes(320, 200, frame_marker=0xC2))

        self.assertEqual(read_image_size(baseline), (640, 480))
        self.assertEqual(read_image_size(progressive), (320, 200))

    def test_quarter_turned_jpeg_has_no_size(self) -> None:
        for byte_order in ("<", ">"):
            with self.subTest(byte_order=byte_order):
                path = self.write("a.jpg", jpeg_bytes(640, 480, exif_block([(ORIENTATION, 3, 6)], byte_order)))

                self.assertIsNone(read_image_size(path))

    def test_unknown_broken_and_missing_files_have_no_size(self) -> None:
        self.assertIsNone(read_image_size(self.write("a.gif", b"GIF89a\x10\x00\x10\x00")))
        self.assertIsNone(read_image_size(self.write("b.png", png_bytes(1200, 800)[:20])))
        self.assertIsNone(read_image_size(self.write("c.jpg", jpeg_bytes(640, 480)[:30])))
        self.assertIsNone(read_image_size(self.write("d.png", png_bytes(0, 800))))
        self.assertIsNone(read_image_size(self.root / "missing.png"))

    def test_local_images_get_width_and_height(self) -> None:
        self.write("reviews/Movie/Shared/中文 圖.png", png_bytes(1200, 800))
        html = (
            '<p class="image-block"><img src="assets/articles/reviews/Movie/Shared/'
            '%E4%B8%AD%E6%96%87%20%E5%9C%96.png" alt="Alt" loading="lazy" /></p>'
        )

        self.assertEqual(
            add_image_dimensions(html, content_dir=self.root),
            '<p class="image-block"><img src="assets/articles/reviews/Movie/Shared/'
            '%E4%B8%AD%E6%96%87%20%E5%9C%96.png" width="1200" height="800" alt="Alt" loading="lazy" /></p>',
        )

    def test_double_density_images_get_half_their_pixel_size(self) -> None:
        self.write("others/Part1/card@2x.png", png_bytes(1200, 1672))
        for src in ("card@2x.png", "card%402x.png"):
            with self.subTest(src=src):
                tag = f'<img src="assets/articles/others/Part1/{src}" alt="" loading="lazy" />'

                self.assertEqual(
                    add_image_dimensions(tag, content_dir=self.root),
                    f'<img src="assets/articles/others/Part1/{src}" width="600" height="836" alt="" loading="lazy" />',
                )

    def test_other_images_are_left_alone(self) -> None:
        self.write("content/plain.png", png_bytes(1200, 800))
        self.write("content/retina.png", png_bytes(1200, 800, exif_block(SCREENSHOT_144_DPI)))
        self.write("outside.png", png_bytes(10, 10))
        tags = [
            '<img src="https://example.com/a.png" alt="" loading="lazy" />',
            '<img src="assets/articles/missing.png" alt="" loading="lazy" />',
            '<img src="assets/articles/../outside.png" alt="" loading="lazy" />',
            '<img src="assets/articles/retina.png" alt="" loading="lazy" />',
            '<img src="assets/articles/plain.png" width="600" alt="" loading="lazy" />',
        ]

        for tag in tags:
            with self.subTest(tag=tag):
                self.assertEqual(add_image_dimensions(tag, content_dir=self.root / "content"), tag)


class ArticleMetadataTests(unittest.TestCase):
    def test_review_subcategory_is_derived_from_folder(self) -> None:
        subcategory_id, subcategory_label = derive_subcategory_metadata(
            ["reviews", "Anime_Manga", "Attack_on_Titan", "English", "part1.md"]
        )

        self.assertEqual(subcategory_id, "Anime_Manga")
        self.assertEqual(subcategory_label, "Anime Manga")

    def test_technical_subcategory_is_derived_from_folder(self) -> None:
        subcategory_id, subcategory_label = derive_subcategory_metadata(
            ["technical", "Operation_Deep_Dive", "Nginx_Load_Balancer_With_Nodejs_Express", "en.md"]
        )

        self.assertEqual(subcategory_id, "Operation_Deep_Dive")
        self.assertEqual(subcategory_label, "Operation Deep Dive")

    def test_other_articles_use_others_subcategory(self) -> None:
        subcategory_id, subcategory_label = derive_subcategory_metadata(
            ["others", "AppWorks_School", "zh.md"]
        )

        self.assertEqual(subcategory_id, "others")
        self.assertEqual(subcategory_label, "Others")


class SearchAndSeriesCoverTests(unittest.TestCase):
    def build_record(
        self,
        *,
        article_id: str,
        lang: str,
        title: str,
        series_id: str,
        series_title: str,
        series_cover_image: str | None,
        body_markdown: str,
        cover_image: str | None = None,
        source_rel: Path | None = None,
    ) -> ArticleRecord:
        resolved_source_rel = source_rel
        if resolved_source_rel is None:
            resolved_source_rel = (
                Path("reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/English/humanity_part1_philosophy.md")
                if lang == "en"
                else Path("reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/Mandarin/humanity_part1_philosophy.md")
            )

        return ArticleRecord(
            meta={
                "id": article_id,
                "lang": lang,
                "title": title,
                "slug": article_id,
                "excerpt": "Excerpt",
                "category": "review",
                "subcategory_id": "Anime_Manga",
                "subcategory_label": "Anime Manga",
                "tags": ["review"],
                "published_at": "2026-01-01",
                "updated_at": None,
                "read_time": 5,
                "external_url": None,
                "cover_image": cover_image,
                "series_cover_image": series_cover_image,
                "draft": False,
                "series_id": series_id,
                "series_title": series_title,
                "series_order": 1,
                "part_number": 1,
            },
            body_markdown=body_markdown,
            body_html=markdown_to_html(body_markdown),
            source_rel=resolved_source_rel,
        )

    def test_series_cover_image_is_propagated_to_other_parts(self) -> None:
        records = [
            self.build_record(
                article_id="series-part-1",
                lang="en",
                title="Part 1",
                series_id="demo-series",
                series_title="Demo Series",
                series_cover_image="assets/articles/reviews/demo/Shared/cover.png",
                body_markdown="Alpha body text.",
            ),
            self.build_record(
                article_id="series-part-2",
                lang="en",
                title="Part 2",
                series_id="demo-series",
                series_title="Demo Series",
                series_cover_image=None,
                body_markdown="Beta body text.",
            ),
        ]

        propagate_series_cover_images(records)

        self.assertEqual(
            records[1].meta["series_cover_image"],
            "assets/articles/reviews/demo/Shared/cover.png",
        )

    def test_conflicting_series_cover_image_values_raise(self) -> None:
        records = [
            self.build_record(
                article_id="series-part-1",
                lang="en",
                title="Part 1",
                series_id="demo-series",
                series_title="Demo Series",
                series_cover_image="assets/articles/reviews/demo/Shared/cover-a.png",
                body_markdown="Alpha body text.",
            ),
            self.build_record(
                article_id="series-part-2",
                lang="zh",
                title="Part 2",
                series_id="demo-series",
                series_title="示範系列",
                series_cover_image="assets/articles/reviews/demo/Shared/cover-b.png",
                body_markdown="Beta body text.",
            ),
        ]

        with self.assertRaisesRegex(ValueError, "Conflicting series_cover_image values"):
            propagate_series_cover_images(records)

    def test_build_payloads_writes_normalized_search_index(self) -> None:
        record = self.build_record(
            article_id="demo-article",
            lang="en",
            title="Cloud Reliability Notes",
            series_id="demo-series",
            series_title="Infra Diaries",
            series_cover_image="assets/articles/reviews/demo/Shared/cover.png",
            body_markdown="# Intro\n\nCache stampede and Kubernetes outages.",
        )

        payloads = build_payloads([record], {"review": {"en": "Review", "zh": "評論"}})
        search_entry = payloads["search"]["articles"]["en"]["demo-article"]

        self.assertEqual(search_entry["title"], "cloud reliability notes")
        self.assertEqual(search_entry["series"], "infra diaries")
        self.assertIn("cache stampede and kubernetes outages.", search_entry["content"])

    def test_build_payloads_infers_preview_images(self) -> None:
        records = [
            self.build_record(
                article_id="demo-article-en",
                lang="en",
                title="Part 1",
                series_id="demo-series",
                series_title="Demo Series",
                series_cover_image=None,
                body_markdown='![Cover](../Shared/manga_1st_cover.png "Cover")\n\nText body.',
            ),
            self.build_record(
                article_id="demo-article-zh",
                lang="zh",
                title="第 1 部",
                series_id="demo-series",
                series_title="示範系列",
                series_cover_image=None,
                body_markdown="只有文字，沒有圖片。",
            ),
        ]

        payloads = build_payloads(records, {"review": {"en": "Review", "zh": "評論"}})
        en_index = next(item for item in payloads["index"]["articles"] if item["lang"] == "en")
        zh_index = next(item for item in payloads["index"]["articles"] if item["lang"] == "zh")

        self.assertEqual(
            en_index["preview_image"],
            "assets/articles/reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/Shared/manga_1st_cover.png",
        )
        self.assertEqual(
            en_index["series_preview_image"],
            "assets/articles/reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/Shared/manga_1st_cover.png",
        )
        self.assertEqual(zh_index["preview_image"], None)
        self.assertEqual(
            zh_index["series_preview_image"],
            "assets/articles/reviews/Anime_Manga/Attack_on_Titan/Humanity_Part1_Philosophy/Shared/manga_1st_cover.png",
        )

    def test_explicit_cover_image_overrides_inferred_preview(self) -> None:
        record = self.build_record(
            article_id="explicit-cover",
            lang="en",
            title="Explicit Cover",
            series_id="explicit-series",
            series_title="Explicit Series",
            series_cover_image=None,
            cover_image="/assets/custom-cover.jpg",
            body_markdown='![Cover](../Shared/manga_1st_cover.png "Cover")\n\nText body.',
        )

        payloads = build_payloads([record], {"review": {"en": "Review", "zh": "評論"}})
        index_item = payloads["index"]["articles"][0]

        self.assertEqual(index_item["preview_image"], "/assets/custom-cover.jpg")
        self.assertEqual(index_item["series_preview_image"], "/assets/custom-cover.jpg")


class SeriesLinkTests(unittest.TestCase):
    """Cover build_series_links: neighbours and the part total that article
    pages show as "Part 2 of 3"."""

    @staticmethod
    def _item(article_id: str, part_number: int | None, published_at: str = "2026-01-01", lang: str = "en") -> dict:
        return {
            "id": article_id,
            "title": article_id,
            "lang": lang,
            "series_id": "demo-series",
            "series_order": None,
            "part_number": part_number,
            "published_at": published_at,
            "page_url": f"article.html?id={article_id}&lang={lang}",
        }

    def test_part_total_is_highest_part_number_and_skips_unnumbered_articles(self) -> None:
        items = [
            self._item("part-1", 1),
            self._item("part-2", 2),
            self._item("part-3", 3),
            self._item("extra-essay", None, published_at="2026-02-01"),
        ]

        build_series_links(items)

        self.assertEqual([item["part_total"] for item in items], [3, 3, 3, 3])
        self.assertEqual(items[2]["series_next"]["id"], "extra-essay")
        self.assertEqual(items[3]["series_previous"]["id"], "part-3")
        self.assertIsNone(items[3]["series_next"])

    def test_series_without_part_numbers_has_no_part_total(self) -> None:
        items = [
            self._item("first", None, published_at="2026-01-01"),
            self._item("second", None, published_at="2026-02-01"),
        ]

        build_series_links(items)

        self.assertEqual([item["part_total"] for item in items], [None, None])
        self.assertIsNone(items[0]["series_previous"])
        self.assertEqual(items[0]["series_next"]["id"], "second")
        self.assertEqual(items[1]["series_previous"]["id"], "first")
        self.assertIsNone(items[1]["series_next"])

    def test_part_total_is_counted_per_language(self) -> None:
        # A translation that so far covers parts 1 and 2 says "of 2", not "of 3".
        items = [
            self._item("part-1", 1),
            self._item("part-2", 2),
            self._item("part-3", 3),
            self._item("part-1", 1, lang="zh"),
            self._item("part-2", 2, lang="zh"),
        ]

        build_series_links(items)

        self.assertEqual([item["part_total"] for item in items], [3, 3, 3, 2, 2])


class SitemapGenerationTests(unittest.TestCase):
    """Cover the build_sitemap_xml helper used to regenerate site/sitemap.xml
    and site-eng/sitemap.xml on every build."""

    SITE_CONFIG = {
        "site_name": "Example",
        "site_url": "https://example.com",
        "author": "Example Author",
    }

    STATIC = (
        ("/", "weekly", "1.0"),
        ("/about.html", "monthly", "0.6"),
    )

    def test_static_entries_are_emitted_with_absolute_urls(self) -> None:
        xml = build_sitemap_xml(self.SITE_CONFIG, self.STATIC, [])

        self.assertIn('<?xml version="1.0" encoding="UTF-8"?>', xml)
        self.assertIn('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">', xml)
        self.assertIn("<loc>https://example.com/</loc>", xml)
        self.assertIn("<loc>https://example.com/about.html</loc>", xml)
        self.assertEqual(xml.count("<url>"), 2)
        self.assertTrue(xml.endswith("</urlset>\n"))

    def test_article_entries_are_appended_after_static_entries(self) -> None:
        article_entries = [
            ("/article.html?id=one&lang=en", "monthly", "0.5"),
            ("/article.html?id=two&lang=zh", "monthly", "0.5"),
        ]

        xml = build_sitemap_xml(self.SITE_CONFIG, self.STATIC, article_entries)

        self.assertEqual(xml.count("<url>"), 4)
        self.assertIn(
            "<loc>https://example.com/article.html?id=one&amp;lang=en</loc>",
            xml,
        )
        self.assertIn(
            "<loc>https://example.com/article.html?id=two&amp;lang=zh</loc>",
            xml,
        )

    def test_article_entries_work_with_engineer_prefix(self) -> None:
        article_entries = [
            ("/engineer/article.html?id=sre&lang=en", "monthly", "0.5"),
        ]
        static = (("/engineer/", "monthly", "0.9"),)

        xml = build_sitemap_xml(self.SITE_CONFIG, static, article_entries)

        self.assertIn(
            "<loc>https://example.com/engineer/article.html?id=sre&amp;lang=en</loc>",
            xml,
        )
        self.assertEqual(xml.count("<url>"), 2)


if __name__ == "__main__":
    unittest.main()
