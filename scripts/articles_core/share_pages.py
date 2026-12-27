"""Pre-rendered pages that carry each article's and series' link-preview tags.

Link-preview crawlers (Facebook, LINE, Slack, X and similar) read the
``<head>`` of the HTML they fetch and never run JavaScript. ``article.html``
is one shared page that ``articles.js`` fills in from ``?id=<id>&lang=<lang>``,
and ``articles.html?series=<id>`` is the shared list page filtered to one
series, so on their own every article and every series link previews as the
same generic page.

The build therefore writes copies of each tree's pages with the right tags in
their ``<head>``:

- one copy of ``article.html`` per article and language, at
  ``article/<lang>/<id>.html``, with that article's title, description,
  image and canonical URL;
- three copies of ``articles.html`` per series, at
  ``series/<variant>/<series_id>.html``: ``all`` for a URL without ``lang``
  (the list shows both languages) and ``en``/``zh`` for ``lang=en`` and
  ``lang=zh``, each with the series title, description and image the list
  shows for that language.

Everything from ``</head>`` on is copied unchanged, so a copy still renders
through ``articles.js`` exactly like the shared page.

The public URLs stay ``article.html?id=<id>&lang=<lang>`` and
``articles.html?series=<id>``. In production the viewer-request CloudFront
Functions in ``infra/cloudfront/`` serve the matching copy for those URLs,
and ``scripts/site_preview.py`` does the same locally through
:func:`share_page_request_uri`. The viewer's URL never changes, so the
page's relative links and its script keep working. The id pattern, the
length cap and the ``en``/``zh`` rule below must stay in step with those
functions; ``tests/test_share_pages.py`` checks that they do.
"""

from __future__ import annotations

import re
import shutil
import struct
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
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

# Directory, under each site tree, that holds the pre-rendered series pages.
# Series ids come from the same ``slugify`` as article ids, so they follow
# the same pattern and length cap.
SERIES_PAGE_DIRNAME = "series"
# "all" is a list URL without ``lang``, which shows both languages.
SERIES_PAGE_VARIANTS = ("all", *SHARE_PAGE_LANGS)
SERIES_PAGE_PATHS = {
    "/articles.html": "",
    "/engineer/articles.html": "/engineer",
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


def is_series_page_key(series_id: str, variant: str) -> bool:
    """Return whether the edge functions serve a pre-rendered page for this pair."""
    return (
        variant in SERIES_PAGE_VARIANTS
        and len(series_id) <= ARTICLE_ID_MAX_LENGTH
        and ARTICLE_ID_RE.fullmatch(series_id) is not None
    )


def share_page_request_uri(path: str, query: str) -> str | None:
    """Return the pre-rendered page URI for an article or series request, or ``None``.

    Mirrors the CloudFront rewrite for the local preview: ``path`` is the
    request path without its query string and ``query`` the raw query.

    On ``article.html``, ``lang`` defaults to ``en`` like ``articles.js``. On
    ``articles.html``, a ``series`` without ``lang`` gets the ``all`` copy,
    and ``lang=en`` or ``lang=zh`` its own; other parameters (``category``,
    ``tag``, ...) do not matter. A repeated parameter or any other value
    leaves the request on the shared page.
    """
    article_prefix = ARTICLE_PAGE_PATHS.get(path)
    series_prefix = SERIES_PAGE_PATHS.get(path)
    if article_prefix is None and series_prefix is None:
        return None

    values: dict[str, list[str]] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        values.setdefault(key, []).append(value)

    if article_prefix is not None:
        ids = values.get("id", [])
        langs = values.get("lang", ["en"])
        if len(ids) != 1 or len(langs) != 1 or not is_share_page_key(ids[0], langs[0]):
            return None
        return f"{article_prefix}/{SHARE_PAGE_DIRNAME}/{langs[0]}/{ids[0]}.html"

    series = values.get("series", [])
    langs = values.get("lang")
    if langs is None:
        variant = "all"
    elif len(langs) == 1 and langs[0] in SHARE_PAGE_LANGS:
        variant = langs[0]
    else:
        return None
    if len(series) != 1 or not is_series_page_key(series[0], variant):
        return None
    return f"{series_prefix}/{SERIES_PAGE_DIRNAME}/{variant}/{series[0]}.html"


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


def default_share_image(*, site_dir: Path, site_url: str, path: str = DEFAULT_SHARE_IMAGE) -> ShareImage:
    """Return the card used when nothing better exists: ``path`` in ``site_dir``.

    Raises ``ValueError`` when the file is missing or unreadable, so a build
    never points crawlers at an image that is not there.
    """
    size = read_image_size(site_dir / path)
    if size is None:
        raise ValueError(f"Default share image {path!r} is missing or not a PNG, JPEG, GIF or WebP file.")
    return ShareImage(url=f"{site_url}/{quote(path)}", width=size[0], height=size[1])


def select_share_image(
    article: Mapping[str, Any],
    *,
    site_dir: Path,
    site_url: str,
    default_image: str = DEFAULT_SHARE_IMAGE,
) -> ShareImage:
    """Pick the article's preview image, falling back to ``default_image``."""
    for field in SHARE_IMAGE_FIELDS:
        image = resolve_share_image(article.get(field), site_dir=site_dir, site_url=site_url)
        if image is not None:
            return image
    return default_share_image(site_dir=site_dir, site_url=site_url, path=default_image)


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


@dataclass(frozen=True)
class _HeadFields:
    """What one pre-rendered page says about itself in its ``<head>``."""

    lang: str
    title: str
    description: str
    canonical_url: str
    image: ShareImage
    og_type: str
    published_at: str = ""
    updated_at: str = ""


def _render_head(template_html: str, fields: _HeadFields) -> str:
    """Return ``template_html`` with ``fields`` as its share tags.

    The template's own ``<title>``, description, canonical link and
    ``og:*``/``article:*``/``twitter:*`` tags are removed and one generated
    block goes in right after its viewport meta tag. The ``<title>`` keeps
    the template's prefix (``Portfolio | Article`` gives
    ``Portfolio | <title>``). Everything from ``</head>`` on is left exactly
    as it was.
    """
    head_end = template_html.find("</head>")
    if head_end < 0:
        raise ValueError("Page template has no </head>.")
    head, rest = template_html[:head_end], template_html[head_end:]

    titles = _TITLE_RE.findall(head)
    if len(titles) != 1 or " | " not in unescape(titles[0]):
        raise ValueError('Page template needs exactly one "<prefix> | ..." <title>.')
    title_prefix = unescape(titles[0]).split(" | ", 1)[0].strip()

    site_name = ""
    site_name_tag = _SITE_NAME_TAG_RE.search(head)
    if site_name_tag:
        content = _CONTENT_ATTR_RE.search(site_name_tag.group(0))
        site_name = unescape(content.group(1)) if content else ""

    title = fields.title
    description = fields.description or title
    image = fields.image

    head = _REPLACED_HEAD_TAG_RE.sub("", head)
    head, replaced = _HTML_LANG_RE.subn(rf"\g<1>{HTML_LANGS[fields.lang]}\g<2>", head, count=1)
    if replaced != 1:
        raise ValueError('Page template has no <html lang="...">.')

    viewport = _VIEWPORT_LINE_RE.search(head)
    if viewport is None:
        raise ValueError("Page template has no viewport <meta> line to anchor the share tags.")

    lines = [
        f'<meta name="description" content="{escape(description)}" />',
        f"<title>{escape(f'{title_prefix} | {title}')}</title>",
        f'<link rel="canonical" href="{escape(fields.canonical_url)}" />',
        f'<meta property="og:type" content="{escape(fields.og_type)}" />',
    ]
    if site_name:
        lines.append(f'<meta property="og:site_name" content="{escape(site_name)}" />')
    lines += [
        f'<meta property="og:title" content="{escape(title)}" />',
        f'<meta property="og:description" content="{escape(description)}" />',
        f'<meta property="og:url" content="{escape(fields.canonical_url)}" />',
        f'<meta property="og:locale" content="{escape(OG_LOCALES[fields.lang])}" />',
        f'<meta property="og:image" content="{escape(image.url)}" />',
    ]
    if image.width and image.height:
        lines += [
            f'<meta property="og:image:width" content="{int(image.width)}" />',
            f'<meta property="og:image:height" content="{int(image.height)}" />',
        ]
    if fields.published_at:
        lines.append(f'<meta property="article:published_time" content="{escape(fields.published_at)}" />')
    if fields.updated_at:
        lines.append(f'<meta property="article:modified_time" content="{escape(fields.updated_at)}" />')
    lines += [
        f'<meta name="twitter:card" content="{escape(image.twitter_card)}" />',
        f'<meta name="twitter:title" content="{escape(title)}" />',
        f'<meta name="twitter:description" content="{escape(description)}" />',
        f'<meta name="twitter:image" content="{escape(image.url)}" />',
    ]

    indent = viewport.group(1)
    block = "".join(f"{indent}{line}\n" for line in lines)
    return head[: viewport.end()] + block + head[viewport.end() :] + rest


def render_share_page(
    template_html: str,
    article: Mapping[str, Any],
    *,
    canonical_url: str,
    image: ShareImage,
) -> str:
    """Return ``template_html`` with ``article``'s share tags in its ``<head>``.

    The ``<title>`` keeps the template's prefix so it matches what
    ``articles.js`` sets; the description is the article's excerpt, or its
    title when it has none.
    """
    title = _one_line(article.get("title"))
    return _render_head(
        template_html,
        _HeadFields(
            lang=str(article["lang"]),
            title=title,
            description=_one_line(article.get("excerpt")) or title,
            canonical_url=canonical_url,
            image=image,
            og_type="article",
            published_at=_one_line(article.get("published_at")),
            updated_at=_one_line(article.get("updated_at")),
        ),
    )


def write_share_pages(
    articles: Iterable[Mapping[str, Any]],
    *,
    template_path: Path,
    out_dir: Path,
    site_dir: Path,
    site_url: str,
    url_prefix: str,
    default_image: str = DEFAULT_SHARE_IMAGE,
) -> int:
    """Write ``out_dir/<lang>/<id>.html`` for every article and return the count.

    ``out_dir`` is rebuilt from scratch so pages of removed articles do not
    linger. ``site_dir`` is the main site tree, used to find image files;
    ``url_prefix`` is the tree's path on the site (``/`` for the main site,
    ``/engineer/`` for the engineering section) and builds each page's
    canonical URL from the article's ``page_url``. ``default_image`` is the
    card, inside ``site_dir``, for an article without a usable image.
    """
    template_html = template_path.read_text(encoding="utf-8")
    site_url = site_url.rstrip("/")
    # Fail early, not only once some article needs it.
    default_share_image(site_dir=site_dir, site_url=site_url, path=default_image)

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
            image=select_share_image(article, site_dir=site_dir, site_url=site_url, default_image=default_image),
        )
        target = out_dir / lang / f"{article_id}.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
        count += 1
    return count


# --- series pages ---------------------------------------------------------------

# The sentence put before the first article's excerpt in a series
# description, in that excerpt's language. A one-article series gets none.
SERIES_COUNT_LINES = {
    "en": "A series of {count} articles.",
    "zh": "系列文章，共 {count} 篇。",
}


def series_page_url(series_id: str, variant: str) -> str:
    """Return the list page URL, relative to its tree, that a series copy is for.

    It is the URL ``articles.js`` itself builds for the series with that
    language filter, so it serves as the copy's canonical URL.
    """
    if variant == "all":
        return f"articles.html?series={series_id}"
    return f"articles.html?lang={variant}&series={series_id}"


def _series_title(articles: Sequence[Mapping[str, Any]], ui_lang: str, merge: bool) -> str:
    """Mirror ``buildCollectionTitle`` in ``articles.js``.

    Each language's title is the ``series_title`` (else the title) of its
    first article; with ``merge`` the languages are joined with " / ", the
    page language first.
    """
    titles: dict[str, str] = {}
    for article in articles:
        lang = str(article["lang"])
        if lang not in titles:
            titles[lang] = _one_line(article.get("series_title") or article.get("title"))
    first = [ui_lang, *(lang for lang in SHARE_PAGE_LANGS if lang != ui_lang)]
    ordered = [*first, *(lang for lang in titles if lang not in first)]
    unique = list(dict.fromkeys(titles[lang] for lang in ordered if titles.get(lang)))
    if not unique:
        return ""
    return " / ".join(unique) if merge else unique[0]


def series_share_fields(
    articles: Sequence[Mapping[str, Any]],
    variant: str,
) -> tuple[str, str, str, list[Mapping[str, Any]]]:
    """Return ``(lang, title, description, articles)`` for one series copy.

    ``articles`` is the whole series in reading order, as
    ``collection_preview_sort_key`` in the build sorts it. This mirrors what
    the list page shows for the series with that language filter: ``all``
    shows both languages with their titles joined, and a language the series
    lacks falls back to all of its articles, as ``articles.js`` does. The
    description is the first article's excerpt, after a sentence that says
    how many articles the series has, both in that article's language,
    which is also the page language returned. The returned articles are the
    ones the copy describes, in reading order, for picking its image.
    """
    if variant == "all":
        ui_lang, merge, selected = "en", True, list(articles)
    else:
        ui_lang, merge = variant, False
        selected = [article for article in articles if article["lang"] == variant]
        if not selected:
            merge, selected = True, list(articles)
    if not selected:
        raise ValueError("A series needs at least one article.")

    primary = (
        next((article for article in selected if article["lang"] == ui_lang), None)
        or next((article for article in selected if article["lang"] == "en"), None)
        or selected[0]
    )
    lang = str(primary["lang"])
    title = _series_title(selected, ui_lang, merge)
    excerpt = _one_line(primary.get("excerpt"))
    count = len({str(article["id"]) for article in selected})
    count_line = SERIES_COUNT_LINES[lang].format(count=count) if count > 1 else ""
    joiner = "" if lang == "zh" else " "
    description = joiner.join(part for part in (count_line, excerpt) if part) or title
    return lang, title, description, selected


def select_series_share_image(
    articles: Sequence[Mapping[str, Any]],
    *,
    site_dir: Path,
    site_url: str,
    default_image: str = DEFAULT_SHARE_IMAGE,
) -> ShareImage:
    """Pick a series copy's preview image.

    The series image the list shows (``series_preview_image``) comes first,
    then each article's own image in reading order, then ``default_image``.
    """
    refs = [article.get("series_preview_image") for article in articles]
    for article in articles:
        refs += [article.get("preview_image"), article.get("cover_image")]
    for ref in refs:
        image = resolve_share_image(ref, site_dir=site_dir, site_url=site_url)
        if image is not None:
            return image
    return default_share_image(site_dir=site_dir, site_url=site_url, path=default_image)


def write_series_share_pages(
    series: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    template_path: Path,
    out_dir: Path,
    site_dir: Path,
    site_url: str,
    url_prefix: str,
    default_image: str = DEFAULT_SHARE_IMAGE,
) -> int:
    """Write ``out_dir/<variant>/<series_id>.html`` for every series and return the count.

    ``series`` maps each series id to its articles in reading order.
    ``template_path`` is the tree's ``articles.html``; ``out_dir`` is rebuilt
    from scratch. Every series gets all three variants, so a valid series
    link never meets a 404 whatever its ``lang``. ``site_dir``,
    ``url_prefix`` and ``default_image`` work as in :func:`write_share_pages`.
    """
    template_html = template_path.read_text(encoding="utf-8")
    site_url = site_url.rstrip("/")
    default_share_image(site_dir=site_dir, site_url=site_url, path=default_image)

    if out_dir.exists():
        shutil.rmtree(out_dir)

    count = 0
    for series_id, articles in series.items():
        if not is_series_page_key(series_id, "all"):
            raise ValueError(
                f"Series {series_id!r} cannot get a share page: ids must match "
                f"{ARTICLE_ID_PATTERN!r} and be at most {ARTICLE_ID_MAX_LENGTH} characters."
            )
        for variant in SERIES_PAGE_VARIANTS:
            lang, title, description, selected = series_share_fields(articles, variant)
            image = select_series_share_image(
                selected, site_dir=site_dir, site_url=site_url, default_image=default_image
            )
            page = _render_head(
                template_html,
                _HeadFields(
                    lang=lang,
                    title=title,
                    description=description,
                    canonical_url=f"{site_url}{url_prefix}{series_page_url(series_id, variant)}",
                    image=image,
                    og_type="website",
                ),
            )
            target = out_dir / variant / f"{series_id}.html"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(page, encoding="utf-8")
            count += 1
    return count
