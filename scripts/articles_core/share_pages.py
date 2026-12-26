"""Pre-rendered article pages that carry each article's link-preview tags.

Link-preview crawlers (Facebook, LINE, Slack, X and similar) read the
``<head>`` of the HTML they fetch and never run JavaScript. ``article.html``
is one shared page that ``articles.js`` fills in from ``?id=<id>&lang=<lang>``,
so on its own every article link previews as the same generic page.

The build therefore writes one copy of each tree's ``article.html`` per
article and language, at ``article/<lang>/<id>.html``, with that article's
title, description, image and canonical URL in its ``<head>``. Everything
from ``</head>`` on is copied unchanged, so the copy still renders through
``articles.js`` exactly like the shared page.

The public URL stays ``article.html?id=<id>&lang=<lang>``. In production the
viewer-request CloudFront Functions in ``infra/cloudfront/`` serve the
matching copy for that URL, and ``scripts/site_preview.py`` does the same
locally through :func:`share_page_request_uri`. The viewer's URL never
changes, so the page's relative links and its script keep working. The id
pattern, the length cap and the ``en``/``zh`` rule below must stay in step
with those functions; ``tests/test_share_pages.py`` checks that they do.
"""

from __future__ import annotations

import re
import shutil
import struct
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, quote, unquote


# Directory, under each site tree, that holds the pre-rendered pages.
SHARE_PAGE_DIRNAME = "article"

# Article ids the edge functions will serve a pre-rendered page for. The
# build's ``slugify`` only produces ids of this shape; anything else in a
# request falls through to the shared article.html.
ARTICLE_ID_PATTERN = r"[a-z0-9]+(?:-[a-z0-9]+)*"
ARTICLE_ID_RE = re.compile(ARTICLE_ID_PATTERN)
ARTICLE_ID_MAX_LENGTH = 200
SHARE_PAGE_LANGS = ("en", "zh")

# Request paths that have pre-rendered copies, mapped to their tree prefix.
ARTICLE_PAGE_PATHS = {
    "/article.html": "",
    "/engineer/article.html": "/engineer",
}

# Article fields tried, in order, for the preview image.
SHARE_IMAGE_FIELDS = ("preview_image", "cover_image", "series_preview_image")
DEFAULT_SHARE_IMAGE = "assets/og/default.png"

# Facebook ignores images smaller than 200x200 pixels; X rejects images
# over 5 MB. A candidate outside these limits gives way to the next one.
MIN_IMAGE_SIDE = 200
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# X crops a summary_large_image card to about 2:1, which cuts most of a
# portrait or square image away, so those get a summary card instead.
LARGE_CARD_MIN_WIDTH = 300
LARGE_CARD_MIN_HEIGHT = 157
LARGE_CARD_MIN_ASPECT = 1.3

OG_LOCALES = {"en": "en_US", "zh": "zh_TW"}
HTML_LANGS = {"en": "en", "zh": "zh-Hant"}


@dataclass(frozen=True)
class ShareImage:
    """An absolute image URL for link previews, with its pixel size when known."""

    url: str
    width: int | None = None
    height: int | None = None

    @property
    def twitter_card(self) -> str:
        if self.width is None or self.height is None:
            return "summary_large_image"
        if (
            self.width >= LARGE_CARD_MIN_WIDTH
            and self.height >= LARGE_CARD_MIN_HEIGHT
            and self.width >= self.height * LARGE_CARD_MIN_ASPECT
        ):
            return "summary_large_image"
        return "summary"


def is_share_page_key(article_id: str, lang: str) -> bool:
    """Return whether the edge functions serve a pre-rendered page for this pair."""
    return (
        lang in SHARE_PAGE_LANGS
        and len(article_id) <= ARTICLE_ID_MAX_LENGTH
        and ARTICLE_ID_RE.fullmatch(article_id) is not None
    )


def share_page_request_uri(path: str, query: str) -> str | None:
    """Return the pre-rendered page URI for an article request, or ``None``.

    Mirrors the CloudFront rewrite for the local preview: ``path`` is the
    request path without its query string and ``query`` the raw query.
    ``lang`` defaults to ``en`` like ``articles.js``; a repeated parameter or
    any other value leaves the request on the shared ``article.html``.
    """
    prefix = ARTICLE_PAGE_PATHS.get(path)
    if prefix is None:
        return None

    values: dict[str, list[str]] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        values.setdefault(key, []).append(value)

    ids = values.get("id", [])
    langs = values.get("lang", ["en"])
    if len(ids) != 1 or len(langs) != 1 or not is_share_page_key(ids[0], langs[0]):
        return None
    return f"{prefix}/{SHARE_PAGE_DIRNAME}/{langs[0]}/{ids[0]}.html"


def read_image_size(path: Path) -> tuple[int, int] | None:
    """Return ``(width, height)`` of a PNG, JPEG, GIF or WebP file.

    Returns ``None`` for any other format (SVG, AVIF, ...) and for files
    whose header cannot be read, which callers treat as "not usable as a
    link-preview image".
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None

    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and len(data) >= 24:
        return _positive_size(*struct.unpack(">II", data[16:24]))
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return _positive_size(*struct.unpack("<HH", data[6:10]))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_size(data)
    if data[:2] == b"\xff\xd8":
        return _jpeg_size(data)
    return None


def _positive_size(width: int, height: int) -> tuple[int, int] | None:
    return (width, height) if width > 0 and height > 0 else None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return _positive_size(width, height)
    if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", data[26:30])
        return _positive_size(width & 0x3FFF, height & 0x3FFF)
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return _positive_size((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    return None


# Start-of-frame markers carry the image size; the rest are skipped.
_JPEG_SOF_MARKERS = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})
# Markers without a length field: TEM, RST0-RST7 and SOI.
_JPEG_STANDALONE_MARKERS = frozenset({0x01, *range(0xD0, 0xD9)})


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    index = 2
    while index + 1 < len(data):
        if data[index] != 0xFF:
            return None
        marker = data[index + 1]
        if marker == 0xFF:
            index += 1
            continue
        if marker in _JPEG_STANDALONE_MARKERS:
            index += 2
            continue
        if marker in (0xD9, 0xDA) or index + 4 > len(data):
            return None
        segment_length = struct.unpack(">H", data[index + 2 : index + 4])[0]
        if segment_length < 2:
            return None
        if marker in _JPEG_SOF_MARKERS:
            if index + 9 > len(data):
                return None
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            return _positive_size(width, height)
        index += 2 + segment_length
    return None


def resolve_share_image(ref: Any, *, site_dir: Path, site_url: str) -> ShareImage | None:
    """Turn one article image reference into a link-preview image, or ``None``.

    Relative references (``assets/articles/...``) and root-relative ones
    (``/assets/...``) are resolved against the main site tree, which holds
    every article asset (the engineering tree only copies some), so both
    trees point crawlers at the same file. A local file must stay inside
    ``site_dir``, be a PNG, JPEG, GIF or WebP, be at least
    ``MIN_IMAGE_SIDE`` pixels on each side and at most ``MAX_IMAGE_BYTES``.
    Remote ``http(s)`` URLs are used as they are, with no known size.
    """
    if not isinstance(ref, str):
        return None
    value = ref.strip()
    if not value or value.startswith("//"):
        return None
    if value.startswith(("http://", "https://")):
        return ShareImage(url=value)
    if ":" in value.split("/", 1)[0]:
        # data:, javascript: and any other scheme.
        return None

    rel = unquote(value.split("#", 1)[0].split("?", 1)[0].lstrip("/"))
    root = site_dir.resolve()
    local = (root / rel).resolve()
    if root not in local.parents or not local.is_file():
        return None
    if local.stat().st_size > MAX_IMAGE_BYTES:
        return None
    size = read_image_size(local)
    if size is None or min(size) < MIN_IMAGE_SIDE:
        return None
    return ShareImage(url=f"{site_url}/{quote(rel)}", width=size[0], height=size[1])


def default_share_image(*, site_dir: Path, site_url: str) -> ShareImage:
    size = read_image_size(site_dir / DEFAULT_SHARE_IMAGE)
    return ShareImage(
        url=f"{site_url}/{DEFAULT_SHARE_IMAGE}",
        width=size[0] if size else None,
        height=size[1] if size else None,
    )


def select_share_image(article: Mapping[str, Any], *, site_dir: Path, site_url: str) -> ShareImage:
    """Pick the article's preview image, falling back to the site's default card."""
    for field in SHARE_IMAGE_FIELDS:
        image = resolve_share_image(article.get(field), site_dir=site_dir, site_url=site_url)
        if image is not None:
            return image
    return default_share_image(site_dir=site_dir, site_url=site_url)


# The head tags the generated block replaces. Each pattern also eats the
# tag's indentation and line break so no blank lines are left behind.
_REPLACED_HEAD_TAG_RE = re.compile(
    r"[ \t]*(?:"
    r"<title\b[^>]*>.*?</title>"
    r'|<meta\s[^>]*\bname="(?:description|twitter:[^"]*)"[^>]*>'
    r'|<meta\s[^>]*\bproperty="(?:og|article):[^"]*"[^>]*>'
    r'|<link\s[^>]*\brel="canonical"[^>]*>'
    r")[ \t]*(?:\r?\n)?",
    re.IGNORECASE | re.DOTALL,
)
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SITE_NAME_TAG_RE = re.compile(r'<meta\s[^>]*\bproperty="og:site_name"[^>]*>', re.IGNORECASE)
_CONTENT_ATTR_RE = re.compile(r'\bcontent="([^"]*)"', re.IGNORECASE)
_VIEWPORT_LINE_RE = re.compile(
    r'^([ \t]*)<meta\s[^>]*\bname="viewport"[^>]*>[ \t]*\r?\n',
    re.IGNORECASE | re.MULTILINE,
)
_HTML_LANG_RE = re.compile(r'(<html\b[^>]*?\blang=")[^"]*(")', re.IGNORECASE)


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def render_share_page(
    template_html: str,
    article: Mapping[str, Any],
    *,
    canonical_url: str,
    image: ShareImage,
) -> str:
    """Return ``template_html`` with ``article``'s share tags in its ``<head>``.

    The template's own ``<title>``, description, canonical link and
    ``og:*``/``article:*``/``twitter:*`` tags are removed and one generated
    block goes in right after its viewport meta tag. The ``<title>`` keeps
    the template's prefix (``Portfolio | Article`` gives
    ``Portfolio | <title>``) so it matches what ``articles.js`` sets.
    Everything from ``</head>`` on is left exactly as it was.
    """
    head_end = template_html.find("</head>")
    if head_end < 0:
        raise ValueError("Article page template has no </head>.")
    head, rest = template_html[:head_end], template_html[head_end:]

    titles = _TITLE_RE.findall(head)
    if len(titles) != 1 or " | " not in unescape(titles[0]):
        raise ValueError('Article page template needs exactly one "<prefix> | ..." <title>.')
    title_prefix = unescape(titles[0]).split(" | ", 1)[0].strip()

    site_name = ""
    site_name_tag = _SITE_NAME_TAG_RE.search(head)
    if site_name_tag:
        content = _CONTENT_ATTR_RE.search(site_name_tag.group(0))
        site_name = unescape(content.group(1)) if content else ""

    lang = str(article["lang"])
    title = _one_line(article.get("title"))
    description = _one_line(article.get("excerpt")) or title
    published_at = _one_line(article.get("published_at"))
    updated_at = _one_line(article.get("updated_at"))

    head = _REPLACED_HEAD_TAG_RE.sub("", head)
    head, replaced = _HTML_LANG_RE.subn(rf"\g<1>{HTML_LANGS[lang]}\g<2>", head, count=1)
    if replaced != 1:
        raise ValueError('Article page template has no <html lang="...">.')

    viewport = _VIEWPORT_LINE_RE.search(head)
    if viewport is None:
        raise ValueError("Article page template has no viewport <meta> line to anchor the share tags.")

    lines = [
        f'<meta name="description" content="{escape(description)}" />',
        f"<title>{escape(f'{title_prefix} | {title}')}</title>",
        f'<link rel="canonical" href="{escape(canonical_url)}" />',
        '<meta property="og:type" content="article" />',
    ]
    if site_name:
        lines.append(f'<meta property="og:site_name" content="{escape(site_name)}" />')
    lines += [
        f'<meta property="og:title" content="{escape(title)}" />',
        f'<meta property="og:description" content="{escape(description)}" />',
        f'<meta property="og:url" content="{escape(canonical_url)}" />',
        f'<meta property="og:locale" content="{escape(OG_LOCALES[lang])}" />',
        f'<meta property="og:image" content="{escape(image.url)}" />',
    ]
    if image.width and image.height:
        lines += [
            f'<meta property="og:image:width" content="{int(image.width)}" />',
            f'<meta property="og:image:height" content="{int(image.height)}" />',
        ]
    if published_at:
        lines.append(f'<meta property="article:published_time" content="{escape(published_at)}" />')
    if updated_at:
        lines.append(f'<meta property="article:modified_time" content="{escape(updated_at)}" />')
    lines += [
        f'<meta name="twitter:card" content="{escape(image.twitter_card)}" />',
        f'<meta name="twitter:title" content="{escape(title)}" />',
        f'<meta name="twitter:description" content="{escape(description)}" />',
        f'<meta name="twitter:image" content="{escape(image.url)}" />',
    ]

    indent = viewport.group(1)
    block = "".join(f"{indent}{line}\n" for line in lines)
    return head[: viewport.end()] + block + head[viewport.end() :] + rest


def write_share_pages(
    articles: Iterable[Mapping[str, Any]],
    *,
    template_path: Path,
    out_dir: Path,
    site_dir: Path,
    site_url: str,
    url_prefix: str,
) -> int:
    """Write ``out_dir/<lang>/<id>.html`` for every article and return the count.

    ``out_dir`` is rebuilt from scratch so pages of removed articles do not
    linger. ``site_dir`` is the main site tree, used to find image files;
    ``url_prefix`` is the tree's path on the site (``/`` for the main site,
    ``/engineer/`` for the engineering section) and builds each page's
    canonical URL from the article's ``page_url``.
    """
    template_html = template_path.read_text(encoding="utf-8")
    site_url = site_url.rstrip("/")

    if out_dir.exists():
        shutil.rmtree(out_dir)

    count = 0
    for article in articles:
        article_id = str(article["id"])
        lang = str(article["lang"])
        if not is_share_page_key(article_id, lang):
            raise ValueError(
                f"Article {article_id!r} ({lang}) cannot get a share page: ids must match "
                f"{ARTICLE_ID_PATTERN!r}, be at most {ARTICLE_ID_MAX_LENGTH} characters, "
                f"and lang must be one of {SHARE_PAGE_LANGS}."
            )
        page = render_share_page(
            template_html,
            article,
            canonical_url=f"{site_url}{url_prefix}{article['page_url']}",
            image=select_share_image(article, site_dir=site_dir, site_url=site_url),
        )
        target = out_dir / lang / f"{article_id}.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
        count += 1
    return count
