#!/usr/bin/env python3
"""
Build article JSON and RSS outputs for the static site.

Supports two content styles:
1) Frontmatter-driven files (new schema)
2) Legacy nested files without frontmatter (metadata inferred from path + content)

Outputs (main site — all articles):
- site/data/articles.index.json
- site/data/articles.search.json
- site/data/articles/<lang>/<id>.json
- site/article/<lang>/<id>.html (article.html with the article's share tags)
- site/rss.xml
- site/zh/rss.xml
- copied article assets under site/assets/articles/

Outputs (engineering site — technical articles only):
- site-eng/data/articles.index.json
- site-eng/data/articles.search.json
- site-eng/data/articles/<lang>/<id>.json
- site-eng/article/<lang>/<id>.html
- site-eng/rss.xml
- copied technical article assets under site-eng/assets/articles/
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from html import escape, unescape
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

if __package__ in (None, ""):
    # Running as a script (``python3 scripts/build_articles.py``): the
    # scripts/ directory is the only path on sys.path by default, so
    # add the repo root too so the ``scripts.articles_core`` subpackage
    # can resolve. When imported as ``scripts.build_articles`` (tests,
    # CI), ``__package__`` is non-empty and this shim is skipped.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.articles_core.frontmatter import (
    parse_frontmatter,
    parse_frontmatter_value,
    split_frontmatter,
)
from scripts.articles_core.images import read_image_size
from scripts.articles_core.markdown import (
    IMAGE_INLINE_RE,
    IMAGE_ONLY_LINE_RE,
    EMBED_LINK_ONLY_RE,
    apply_emphasis_markup,
    build_embedded_media_html,
    is_embedded_media_label,
    is_thematic_break,
    markdown_to_html,
    normalize_video_embed_url,
    render_inline,
    unescape_block_marker,
    unescape_image_title,
)
from scripts.articles_core.paths import (
    INVALID_ARTIFACT_PATH_CHARS,
    humanize_slug,
    humanize_token,
    quote_path,
    slugify,
    validate_filesystem_safe_rel_path,
)
from scripts.articles_core.share_pages import (
    SERIES_PAGE_DIRNAME,
    SHARE_PAGE_DIRNAME,
    write_series_share_pages,
    write_share_pages,
)


ROOT = Path(__file__).resolve().parents[1]
CONTENT_DIR = ROOT / "content" / "articles"
TAGS_PATH = ROOT / "content" / "tags.json"
SITE_CONFIG_PATH = ROOT / "content" / "site.json"

SITE_DIR = ROOT / "site"
DATA_DIR = SITE_DIR / "data"
ARTICLES_DATA_DIR = DATA_DIR / "articles"
ASSETS_ARTICLES_DIR = SITE_DIR / "assets" / "articles"
INDEX_PATH = DATA_DIR / "articles.index.json"
SEARCH_INDEX_PATH = DATA_DIR / "articles.search.json"
RSS_EN_PATH = SITE_DIR / "rss.xml"
RSS_ZH_PATH = SITE_DIR / "zh" / "rss.xml"
SITEMAP_PATH = SITE_DIR / "sitemap.xml"
# article.html is also the template for the per-article share pages, and
# articles.html for the per-series ones.
ARTICLE_TEMPLATE_PATH = SITE_DIR / "article.html"
ARTICLES_TEMPLATE_PATH = SITE_DIR / "articles.html"
SHARE_PAGES_DIR = SITE_DIR / SHARE_PAGE_DIRNAME
SERIES_SHARE_PAGES_DIR = SITE_DIR / SERIES_PAGE_DIRNAME
# Link-preview cards, inside SITE_DIR, for article and series links with no
# usable image of their own (both trees take their images from SITE_DIR).
ARTICLES_SHARE_IMAGE = "assets/og/articles.png"
ENG_ARTICLES_SHARE_IMAGE = "assets/og/engineering-articles.png"

# Engineering site output paths (technical articles only)
ENG_SITE_DIR = ROOT / "site-eng"
ENG_DATA_DIR = ENG_SITE_DIR / "data"
ENG_ARTICLES_DATA_DIR = ENG_DATA_DIR / "articles"
ENG_ASSETS_ARTICLES_DIR = ENG_SITE_DIR / "assets" / "articles"
ENG_INDEX_PATH = ENG_DATA_DIR / "articles.index.json"
ENG_SEARCH_INDEX_PATH = ENG_DATA_DIR / "articles.search.json"
ENG_RSS_PATH = ENG_SITE_DIR / "rss.xml"
ENG_SITEMAP_PATH = ENG_SITE_DIR / "sitemap.xml"
ENG_ARTICLE_TEMPLATE_PATH = ENG_SITE_DIR / "article.html"
ENG_ARTICLES_TEMPLATE_PATH = ENG_SITE_DIR / "articles.html"
ENG_SHARE_PAGES_DIR = ENG_SITE_DIR / SHARE_PAGE_DIRNAME
ENG_SERIES_SHARE_PAGES_DIR = ENG_SITE_DIR / SERIES_PAGE_DIRNAME

SUPPORTED_LANGS = {"en", "zh"}
SUPPORTED_CATEGORIES = {"technical", "review", "other"}
LANG_DIR_MAP = {
    "english": "en",
    "mandarin": "zh",
    "chinese": "zh",
    "zh": "zh",
    "en": "en",
}
GENERIC_SERIES_NAMES = {
    "reviews",
    "review",
    "technical",
    "english",
    "mandarin",
    "part1",
    "part2",
    "part3",
    "part4",
    "part5",
}


def derive_subcategory_metadata(parts: list[str]) -> tuple[str, str]:
    if not parts:
        return ("others", "Others")

    root = parts[0].lower()
    raw = "others"
    if root == "reviews" and len(parts) > 1:
        raw = parts[1]
    elif root == "technical" and len(parts) > 1:
        raw = parts[1]
    elif root == "others":
        raw = "others"

    return (raw, humanize_token(raw))


@dataclass
class ArticleRecord:
    meta: dict[str, Any]
    body_markdown: str
    body_html: str
    source_rel: Path

    @property
    def source_path(self) -> str:
        return f"content/articles/{self.source_rel.as_posix()}"

    @property
    def id(self) -> str:
        return str(self.meta["id"])

    @property
    def lang(self) -> str:
        return str(self.meta["lang"])

    @property
    def published_at(self) -> str:
        return str(self.meta["published_at"])


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def extract_first_heading(markdown: str) -> str | None:
    for line in markdown.splitlines():
        if line.startswith("# "):
            heading = line[2:].strip()
            heading = re.sub(r"[*_`]+", "", heading).strip()
            return heading
    return None


def extract_medium_link(markdown: str) -> str | None:
    match = re.search(r"\(\[Medium Article\]\((https?://[^)]+)\)\)", markdown)
    if match:
        return match.group(1).strip()
    return None


def strip_markdown_for_excerpt(line: str) -> str:
    text = line.strip()
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[`*_>#]", "", text)
    return text.strip()


def extract_excerpt(markdown: str, limit: int = 180) -> str:
    for raw in markdown.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if line.startswith("!"):
            continue
        if line in {"\\", "---"}:
            continue
        cleaned = strip_markdown_for_excerpt(line)
        if not cleaned:
            continue
        lowered = cleaned.lower()
        if lowered.startswith("source:"):
            continue
        if lowered.startswith("(medium article)"):
            continue
        if lowered.startswith("home"):
            continue
        if lowered.startswith("previous"):
            continue
        if lowered.startswith("next"):
            continue
        if cleaned.startswith("主頁") or cleaned.startswith("上一章"):
            continue
        if len(cleaned) <= limit:
            return cleaned
        return cleaned[: limit - 1].rstrip() + "…"
    return ""


def estimate_read_time(markdown: str) -> int:
    plain = re.sub(r"\s+", " ", strip_markdown_for_excerpt(markdown))
    words = len(re.findall(r"[A-Za-z0-9_]+", plain))
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", plain))
    if cjk_chars > words:
        minutes = round(cjk_chars / 280)
    else:
        minutes = round(words / 220)
    return max(1, minutes)


def parse_date(value: str) -> date:
    return date.fromisoformat(value)


def to_rfc822(value: str) -> str:
    dt = datetime.combine(parse_date(value), datetime.min.time(), tzinfo=timezone.utc)
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


def article_page_url(article_id: str, lang: str) -> str:
    return f"article.html?id={article_id}&lang={lang}"


def language_sort_rank(lang: str) -> int:
    if lang == "en":
        return 0
    if lang == "zh":
        return 1
    return 9


def normalize_search_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.lower()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def markdown_to_plain_text(markdown: str) -> str:
    text = "\n".join(unescape_block_marker(line) for line in markdown.splitlines())
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s*\\\s*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s{0,3}>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_>#~-]", " ", text)
    return normalize_search_text(text)


def resolve_frontmatter_asset_ref(source_rel: Path, ref_url: str | None, field_name: str) -> str | None:
    if ref_url is None:
        return None

    value = str(ref_url).strip()
    if not value:
        return None

    if value.startswith(("http://", "https://", "data:", "/")):
        return value

    source_abs = CONTENT_DIR / source_rel
    target_abs = (source_abs.parent / value).resolve()
    try:
        target_rel = target_abs.relative_to(CONTENT_DIR)
    except ValueError as exc:
        raise ValueError(f"{source_rel}: {field_name} must stay within content/articles: {value}") from exc

    if target_abs.suffix.lower() == ".md":
        raise ValueError(f"{source_rel}: {field_name} must reference an asset, not markdown: {value}")
    if not target_abs.exists():
        raise ValueError(f"{source_rel}: {field_name} asset not found: {value}")

    return f"assets/articles/{quote_path(target_rel)}"


def infer_path_metadata(path: Path, body_md: str) -> dict[str, Any]:
    rel = path.relative_to(CONTENT_DIR)
    parts = list(rel.parts)
    stem = path.stem
    stem_slug = slugify(stem.replace("_", "-"))

    lang = "en"
    lang_idx: int | None = None
    for idx, part in enumerate(parts):
        mapped = LANG_DIR_MAP.get(part.lower())
        if mapped:
            lang = mapped
            lang_idx = idx
            break

    part_number: int | None = None
    part_idx: int | None = None
    for idx, part in enumerate(parts):
        match = re.fullmatch(r"part\s*([0-9]+)", part, flags=re.IGNORECASE)
        if match:
            part_number = int(match.group(1))
            part_idx = idx
            break
        match = re.fullmatch(r"part([0-9]+)", part, flags=re.IGNORECASE)
        if match:
            part_number = int(match.group(1))
            part_idx = idx
            break

    title = extract_first_heading(body_md) or humanize_slug(stem)
    if part_number is None:
        match = re.search(r"\(part\s*([0-9]+)\)", title, flags=re.IGNORECASE)
        if match:
            part_number = int(match.group(1))

    category_raw = parts[0].lower() if parts else "other"
    if category_raw == "technical":
        category = "technical"
    elif category_raw in {"reviews", "review"}:
        category = "review"
    else:
        category = "other"
    subcategory_id, subcategory_label = derive_subcategory_metadata(parts)

    folder_parts = parts[:-1]
    series_parts: list[str] = []
    for idx, part in enumerate(folder_parts):
        if idx == lang_idx or idx == part_idx:
            continue
        series_parts.append(part)

    series_id = slugify("/".join(series_parts)) if series_parts else stem_slug
    series_title = None
    for candidate in reversed(series_parts):
        token = slugify(candidate)
        if token and token not in GENERIC_SERIES_NAMES:
            series_title = candidate.replace("_", " ").strip()
            break
    if not series_title:
        series_title = humanize_slug(series_parts[-1]) if series_parts else humanize_slug(stem)

    medium_link = extract_medium_link(body_md)
    excerpt = extract_excerpt(body_md)
    published_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).date().isoformat()

    tags = [category]
    if category == "review":
        tags.append("review")
    lower_parts = [p.lower() for p in parts]
    if any("anime" in p for p in lower_parts):
        tags.append("anime")
    if any("manga" in p for p in lower_parts):
        tags.append("manga")
    if any("movie" in p for p in lower_parts):
        tags.append("movie")
    if any("drama" in p for p in lower_parts):
        tags.append("tv-drama")
    tags = list(dict.fromkeys(tags))

    base_id_parts = [series_id, stem_slug]
    if part_number is not None:
        base_id_parts.insert(1, f"part-{part_number}")
    article_id = slugify("-".join(part for part in base_id_parts if part))

    return {
        "id": article_id,
        "lang": lang,
        "title": title,
        "slug": stem_slug,
        "excerpt": excerpt,
        "category": category,
        "subcategory_id": subcategory_id,
        "subcategory_label": subcategory_label,
        "tags": tags,
        "published_at": published_at,
        "updated_at": None,
        "read_time": estimate_read_time(body_md),
        "external_url": medium_link,
        "cover_image": None,
        "series_cover_image": None,
        "draft": False,
        "series_id": series_id,
        "series_title": series_title,
        "part_number": part_number,
    }


def merge_metadata(inferred: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    merged = dict(inferred)
    for key, value in parsed.items():
        if key == "tags" and isinstance(value, list) and value:
            merged[key] = value
            continue
        if key in {"external_url", "cover_image", "series_cover_image", "updated_at"} and (
            value is None or value == "" or value == []
        ):
            merged[key] = None
            continue
        if value is not None and value != "":
            merged[key] = value
    return merged


def sanitize_meta(meta: dict[str, Any], source_rel: Path) -> dict[str, Any]:
    clean = dict(meta)
    inferred_subcategory_id, inferred_subcategory_label = derive_subcategory_metadata(list(source_rel.parts))
    clean["id"] = slugify(str(clean.get("id") or source_rel.stem))
    clean["lang"] = str(clean.get("lang") or "en").lower()
    if clean["lang"] not in SUPPORTED_LANGS:
        raise ValueError(f"{source_rel}: unsupported lang '{clean['lang']}'")

    clean["title"] = str(clean.get("title") or humanize_slug(source_rel.stem))
    clean["slug"] = slugify(str(clean.get("slug") or source_rel.stem))
    clean["excerpt"] = str(clean.get("excerpt") or "")
    category = str(clean.get("category") or "other").lower()
    if category == "others":
        category = "other"
    if category not in SUPPORTED_CATEGORIES:
        category = "other"
    clean["category"] = category
    subcategory_id = clean.get("subcategory_id")
    clean["subcategory_id"] = (
        str(subcategory_id).strip()
        if subcategory_id is not None and str(subcategory_id).strip()
        else inferred_subcategory_id
    )
    subcategory_label = clean.get("subcategory_label")
    clean["subcategory_label"] = (
        str(subcategory_label).strip()
        if subcategory_label is not None and str(subcategory_label).strip()
        else inferred_subcategory_label
    )

    tags = clean.get("tags") or []
    if not isinstance(tags, list):
        tags = [str(tags)]
    clean["tags"] = [slugify(str(tag)) for tag in tags if str(tag).strip()]
    clean["tags"] = [tag for tag in clean["tags"] if tag]
    clean["tags"] = list(dict.fromkeys(clean["tags"]))
    if not clean["tags"]:
        clean["tags"] = [category]

    published = clean.get("published_at")
    if not published:
        published = datetime.now(timezone.utc).date().isoformat()
    clean["published_at"] = str(published)
    parse_date(clean["published_at"])

    updated = clean.get("updated_at")
    if updated:
        parse_date(str(updated))
        clean["updated_at"] = str(updated)
    else:
        clean["updated_at"] = None

    read_time = clean.get("read_time")
    try:
        clean["read_time"] = max(1, int(read_time))
    except (TypeError, ValueError):
        clean["read_time"] = 1

    clean["external_url"] = str(clean["external_url"]).strip() if clean.get("external_url") else None
    clean["cover_image"] = resolve_frontmatter_asset_ref(source_rel, clean.get("cover_image"), "cover_image")
    clean["series_cover_image"] = resolve_frontmatter_asset_ref(
        source_rel,
        clean.get("series_cover_image"),
        "series_cover_image",
    )
    clean["draft"] = bool(clean.get("draft", False))

    series_id = clean.get("series_id")
    clean["series_id"] = slugify(str(series_id)) if series_id else None
    series_title = clean.get("series_title")
    clean["series_title"] = str(series_title).strip() if series_title else None

    part_number = clean.get("part_number")
    try:
        clean["part_number"] = int(part_number) if part_number is not None else None
    except (TypeError, ValueError):
        clean["part_number"] = None

    series_order = clean.get("series_order")
    try:
        clean["series_order"] = int(series_order) if series_order is not None else None
    except (TypeError, ValueError):
        clean["series_order"] = None

    return clean


def propagate_series_cover_images(records: list[ArticleRecord]) -> None:
    grouped: dict[str, list[ArticleRecord]] = {}
    for record in records:
        series_id = str(record.meta.get("series_id") or record.id)
        grouped.setdefault(series_id, []).append(record)

    for series_id, items in grouped.items():
        cover_values = {
            str(record.meta["series_cover_image"])
            for record in items
            if record.meta.get("series_cover_image")
        }
        if len(cover_values) > 1:
            raise ValueError(
                f"Conflicting series_cover_image values for series '{series_id}': {sorted(cover_values)}"
            )
        resolved = next(iter(cover_values), None)
        for record in items:
            record.meta["series_cover_image"] = resolved


def copy_assets() -> None:
    if ASSETS_ARTICLES_DIR.exists():
        shutil.rmtree(ASSETS_ARTICLES_DIR)
    ASSETS_ARTICLES_DIR.mkdir(parents=True, exist_ok=True)
    for path in CONTENT_DIR.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".md":
            continue
        rel = path.relative_to(CONTENT_DIR)
        dst = ASSETS_ARTICLES_DIR / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)


def copy_engineering_assets(records: list[ArticleRecord]) -> None:
    """Copy assets only for technical articles to the engineering site."""
    if ENG_ASSETS_ARTICLES_DIR.exists():
        shutil.rmtree(ENG_ASSETS_ARTICLES_DIR)
    ENG_ASSETS_ARTICLES_DIR.mkdir(parents=True, exist_ok=True)

    technical_dirs: set[Path] = set()
    for record in records:
        if record.meta.get("category") != "technical":
            continue
        source_abs = CONTENT_DIR / record.source_rel
        technical_dirs.add(source_abs.parent)

    for path in CONTENT_DIR.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".md":
            continue
        if not any(path.parent == d or d in path.parents for d in technical_dirs):
            continue
        rel = path.relative_to(CONTENT_DIR)
        dst = ENG_ASSETS_ARTICLES_DIR / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)


def ensure_engineering_output_dirs() -> None:
    """Create engineering site output directories."""
    ENG_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if ENG_ARTICLES_DATA_DIR.exists():
        shutil.rmtree(ENG_ARTICLES_DATA_DIR)
    ENG_ARTICLES_DATA_DIR.mkdir(parents=True, exist_ok=True)


def validate_content_asset_paths() -> None:
    for path in CONTENT_DIR.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".md":
            continue
        validate_filesystem_safe_rel_path(path.relative_to(CONTENT_DIR))


def resolve_local_ref(source_rel: Path, ref_url: str, source_to_page: dict[str, str]) -> str:
    if not ref_url:
        return ref_url
    if ref_url.startswith(("http://", "https://", "mailto:", "data:", "#")):
        return ref_url
    if ref_url.startswith("/"):
        return ref_url

    if "#" in ref_url:
        base, fragment = ref_url.split("#", 1)
        frag = f"#{fragment}"
    else:
        base, frag = ref_url, ""

    if not base:
        return ref_url

    if base.lower().endswith("readme.md"):
        return f"articles.html{frag}"

    source_abs = CONTENT_DIR / source_rel
    target_abs = (source_abs.parent / base).resolve()
    try:
        target_rel = target_abs.relative_to(CONTENT_DIR)
    except ValueError:
        return ref_url

    target_rel_posix = target_rel.as_posix()
    if target_abs.suffix.lower() == ".md":
        mapped = source_to_page.get(target_rel_posix)
        return (mapped + frag) if mapped else ref_url

    if target_abs.exists():
        return f"assets/articles/{quote_path(target_rel)}{frag}"

    return ref_url


def rewrite_html_links(html_text: str, source_rel: Path, source_to_page: dict[str, str]) -> str:
    pattern = re.compile(r'(href|src)="([^"]+)"')

    def replacer(match: re.Match[str]) -> str:
        attr = match.group(1)
        original = unescape(match.group(2))
        rewritten = resolve_local_ref(source_rel, original, source_to_page)
        return f'{attr}="{escape(rewritten, quote=True)}"'

    return pattern.sub(replacer, html_text)


# ``card@2x.png`` holds twice the pixels it is meant to be shown at, so its
# text stays sharp on high-density screens.
PIXEL_DENSITY_SUFFIX = re.compile(r"@([2-4])x$")


def pixel_density(path: Path) -> int:
    """Return how many file pixels make one CSS pixel: 2 for ``name@2x.png``, else 1."""
    match = PIXEL_DENSITY_SUFFIX.search(path.stem)
    return int(match.group(1)) if match else 1


def add_image_dimensions(html_text: str, content_dir: Path = CONTENT_DIR) -> str:
    """Give each local article image the width and height of its file.

    The browser can then save each image's space before it loads, so
    lazy images do not push the text down mid-read or mid-jump. A file
    named like ``name@2x.png`` gets its pixel size divided by that
    density, so it is shown at the size it was drawn for. Images whose
    size cannot be read, or that browsers may draw at another size (see
    ``read_image_size``), keep sizing themselves on load.
    """
    content_root = content_dir.resolve()

    def replacer(match: re.Match[str]) -> str:
        tag = match.group(0)
        if re.search(r"\s(?:width|height)=", tag):
            return tag
        src_match = re.search(r'\ssrc="(assets/articles/[^"#?]+)"', tag)
        if not src_match:
            return tag
        rel_path = unquote(unescape(src_match.group(1)).removeprefix("assets/articles/"))
        image_path = (content_root / rel_path).resolve()
        if not image_path.is_relative_to(content_root):
            return tag
        size = read_image_size(image_path)
        if size is None:
            return tag
        density = pixel_density(image_path)
        width, height = (max(1, round(side / density)) for side in size)
        return f'{tag[:src_match.end()]} width="{width}" height="{height}"{tag[src_match.end():]}'

    return re.sub(r"<img\b[^>]*>", replacer, html_text)


def extract_first_local_image_src(html_text: str) -> str | None:
    for match in re.finditer(r'<img[^>]+src="([^"]+)"', html_text):
        src = unescape(match.group(1))
        if src.startswith("assets/articles/"):
            return src
    return None


def ensure_output_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if ARTICLES_DATA_DIR.exists():
        shutil.rmtree(ARTICLES_DATA_DIR)
    ARTICLES_DATA_DIR.mkdir(parents=True, exist_ok=True)
    (SITE_DIR / "zh").mkdir(parents=True, exist_ok=True)


def load_site_config() -> dict[str, str]:
    default = {
        "site_name": "Seng-Gan Iap Portfolio",
        "site_url": "https://example.com",
        "author": "Seng-Gan Iap",
    }
    if not SITE_CONFIG_PATH.exists():
        return default
    user = load_json(SITE_CONFIG_PATH)
    if not isinstance(user, dict):
        return default
    return {
        "site_name": str(user.get("site_name", default["site_name"])),
        "site_url": str(user.get("site_url", default["site_url"])).rstrip("/"),
        "author": str(user.get("author", default["author"])),
    }


def load_articles() -> list[ArticleRecord]:
    records: list[ArticleRecord] = []
    seen_ids: set[tuple[str, str]] = set()

    for path in sorted(CONTENT_DIR.rglob("*.md")):
        if path.name.lower() == "readme.md":
            continue

        text = path.read_text(encoding="utf-8")
        inferred = infer_path_metadata(path, text)

        if text.startswith("---\n"):
            header_lines, body_md = split_frontmatter(text, path)
            parsed = parse_frontmatter(header_lines, path)
            merged_meta = merge_metadata(inferred, parsed)
        else:
            body_md = text
            merged_meta = inferred

        meta = sanitize_meta(merged_meta, path.relative_to(CONTENT_DIR))
        if meta.get("draft"):
            continue

        key = (meta["id"], meta["lang"])
        if key in seen_ids:
            raise ValueError(f"Duplicate article id/lang detected: {key} at {path}")
        seen_ids.add(key)

        records.append(
            ArticleRecord(
                meta=meta,
                body_markdown=body_md,
                body_html=markdown_to_html(body_md),
                source_rel=path.relative_to(CONTENT_DIR),
            )
        )
    propagate_series_cover_images(records)
    return records


def series_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    series_order = item.get("series_order")
    part_number = item.get("part_number")
    return (
        series_order is None,
        series_order if series_order is not None else 99999,
        part_number is None,
        part_number if part_number is not None else 99999,
        item["published_at"],
        item["title"].lower(),
    )


def collection_preview_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    return (*series_sort_key(item), language_sort_rank(str(item.get("lang") or "")))


def build_series_links(index_items: list[dict[str, Any]]) -> None:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in index_items:
        series_id = item.get("series_id")
        if not series_id:
            continue
        groups.setdefault((str(series_id), str(item["lang"])), []).append(item)

    for group_items in groups.values():
        group_items.sort(key=series_sort_key)
        total = len(group_items)
        # The highest part number in this language, so an article page can say
        # "Part 2 of 3". Articles without a part number (extra essays that sit
        # in a series) do not count, and a series with none has no part total.
        part_numbers = [item["part_number"] for item in group_items if item.get("part_number") is not None]
        part_total = max(part_numbers) if part_numbers else None
        for idx, item in enumerate(group_items):
            item["part_total"] = part_total
            prev_item = group_items[idx - 1] if idx > 0 else None
            next_item = group_items[idx + 1] if idx < total - 1 else None
            item["series_previous"] = (
                {
                    "id": prev_item["id"],
                    "title": prev_item["title"],
                    "part_number": prev_item.get("part_number"),
                    "page_url": prev_item["page_url"],
                }
                if prev_item
                else None
            )
            item["series_next"] = (
                {
                    "id": next_item["id"],
                    "title": next_item["title"],
                    "part_number": next_item.get("part_number"),
                    "page_url": next_item["page_url"],
                }
                if next_item
                else None
            )


def series_groups(index_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group articles like the list page does, each group in reading order.

    The key is the article's ``series_id``, or its own id when it has none,
    and each group is sorted by series order and then language.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in index_items:
        key = str(item.get("series_id") or item["id"])
        groups.setdefault(key, []).append(item)
    for group_items in groups.values():
        group_items.sort(key=collection_preview_sort_key)
    return groups


def series_share_groups(index_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Return the groups that ``articles.html?series=<id>`` can show."""
    return {key: items for key, items in series_groups(index_items).items() if items[0].get("series_id")}


def build_series_preview_images(index_items: list[dict[str, Any]]) -> None:
    for group_items in series_groups(index_items).values():
        explicit = next((item.get("series_cover_image") for item in group_items if item.get("series_cover_image")), None)
        inferred = next((item.get("preview_image") for item in group_items if item.get("preview_image")), None)
        resolved = explicit or inferred
        for item in group_items:
            item["series_preview_image"] = resolved


def merge_tag_labels(base_labels: dict[str, Any], articles: list[dict[str, Any]]) -> dict[str, Any]:
    labels = dict(base_labels)
    missing: list[str] = []
    for article in articles:
        for tag in article.get("tags") or []:
            if tag not in labels:
                missing.append(tag)
    for tag in sorted(set(missing)):
        pretty = humanize_slug(tag)
        labels[tag] = {"en": pretty, "zh": pretty}
    if missing:
        print(f"Warning: auto-generated labels for missing tags: {sorted(set(missing))}")
    return labels


def build_payloads(records: list[ArticleRecord], tag_labels: dict[str, Any]) -> dict[str, Any]:
    by_id: dict[str, dict[str, ArticleRecord]] = {}
    source_to_page: dict[str, str] = {}
    generated_at = datetime.now(timezone.utc).isoformat()
    index_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    rewritten_html_by_key: dict[tuple[str, str], str] = {}

    index_items: list[dict[str, Any]] = []
    for record in records:
        by_id.setdefault(record.id, {})[record.lang] = record

    for record in records:
        translations = {
            lang: article_page_url(record.id, lang)
            for lang in sorted(by_id.get(record.id, {}).keys())
            if lang != record.lang
        }
        item = {
            **record.meta,
            "source_path": record.source_path,
            "article_path": f"data/articles/{record.lang}/{record.id}.json",
            "page_url": article_page_url(record.id, record.lang),
            "translations": translations,
            "series_order": record.meta.get("series_order"),
            "preview_image": None,
            "series_preview_image": None,
            "part_total": None,
            "series_previous": None,
            "series_next": None,
        }
        index_items.append(item)
        index_lookup[(record.lang, record.id)] = item
        source_to_page[record.source_rel.as_posix()] = item["page_url"]

    index_items.sort(
        key=lambda item: (
            parse_date(str(item["published_at"])),
            item["part_number"] if item["part_number"] is not None else -1,
            str(item["title"]).lower(),
        ),
        reverse=True,
    )

    build_series_links(index_items)
    merged_tags = merge_tag_labels(tag_labels, index_items)

    for record in records:
        key = (record.lang, record.id)
        index_item = index_lookup[key]
        rewritten_html = add_image_dimensions(
            rewrite_html_links(record.body_html, record.source_rel, source_to_page)
        )
        rewritten_html_by_key[key] = rewritten_html
        index_item["preview_image"] = index_item.get("cover_image") or extract_first_local_image_src(rewritten_html)

    build_series_preview_images(index_items)

    details: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        key = (record.lang, record.id)
        detail_payload = dict(index_lookup[key])
        detail_payload.update(
            {
                "body_markdown": record.body_markdown,
                "body_html": rewritten_html_by_key[key],
            }
        )
        details[key] = detail_payload

    return {
        "index": {
            "generated_at": generated_at,
            "tags": merged_tags,
            "articles": index_items,
        },
        "search": {
            "generated_at": generated_at,
            "articles": {
                lang: {
                    record.id: {
                        "title": normalize_search_text(str(record.meta.get("title") or "")),
                        "series": normalize_search_text(
                            str(record.meta.get("series_title") or record.meta.get("title") or "")
                        ),
                        "content": markdown_to_plain_text(record.body_markdown),
                    }
                    for record in records
                    if record.lang == lang
                }
                for lang in sorted(SUPPORTED_LANGS)
            },
        },
        "details": details,
    }


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_rss_xml(site_config: dict[str, str], articles: list[dict[str, Any]], lang: str) -> str:
    if lang == "zh":
        feed_title = f"{site_config['site_name']} - Articles (Chinese)"
        feed_link = f"{site_config['site_url']}/articles.html?lang=zh"
        feed_desc = "Chinese articles feed"
        feed_self = f"{site_config['site_url']}/zh/rss.xml"
        feed_lang = "zh-tw"
    else:
        feed_title = f"{site_config['site_name']} - Articles"
        feed_link = f"{site_config['site_url']}/articles.html?lang=en"
        feed_desc = "Technical and personal articles."
        feed_self = f"{site_config['site_url']}/rss.xml"
        feed_lang = "en-us"

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{escape(feed_title)}</title>",
        f"    <link>{escape(feed_link)}</link>",
        f"    <description>{escape(feed_desc)}</description>",
        f"    <language>{feed_lang}</language>",
        f'    <atom:link href="{escape(feed_self)}" rel="self" type="application/rss+xml" />',
    ]

    for article in articles:
        link = article["external_url"] or f"{site_config['site_url']}/{article['page_url']}"
        lines.extend(
            [
                "    <item>",
                f"      <title>{escape(str(article['title']))}</title>",
                f"      <link>{escape(str(link))}</link>",
                f"      <guid>{escape(str(link))}</guid>",
                f"      <pubDate>{to_rfc822(str(article['published_at']))}</pubDate>",
                f"      <description>{escape(str(article.get('excerpt') or ''))}</description>",
                "    </item>",
            ]
        )

    lines.extend(["  </channel>", "</rss>"])
    return "\n".join(lines) + "\n"


def write_rss(index_payload: dict[str, Any], site_config: dict[str, str]) -> None:
    articles = index_payload["articles"]
    en_articles = [item for item in articles if item["lang"] == "en"]
    zh_articles = [item for item in articles if item["lang"] == "zh"]

    RSS_EN_PATH.write_text(build_rss_xml(site_config, en_articles, "en"), encoding="utf-8")
    RSS_ZH_PATH.write_text(build_rss_xml(site_config, zh_articles, "zh"), encoding="utf-8")


# Static sitemap entries for the main site. The generator appends one <url>
# per published article after these.
SITEMAP_STATIC_ENTRIES_MAIN: tuple[tuple[str, str, str], ...] = (
    ("/", "weekly", "1.0"),
    ("/about.html", "monthly", "0.6"),
    ("/articles.html", "weekly", "0.8"),
    ("/projects.html", "monthly", "0.7"),
    ("/podcasts.html", "monthly", "0.6"),
    ("/engineer/", "monthly", "0.9"),
    ("/engineer/articles.html", "weekly", "0.8"),
    ("/engineer/projects.html", "monthly", "0.7"),
)

# Engineering-only sitemap entries. The main-site sitemap already contains the
# engineering base pages so crawlers reach both trees from either sitemap.
SITEMAP_STATIC_ENTRIES_ENG: tuple[tuple[str, str, str], ...] = (
    ("/engineer/", "monthly", "0.9"),
    ("/engineer/articles.html", "weekly", "0.8"),
    ("/engineer/projects.html", "monthly", "0.7"),
)


def _sitemap_article_entries(
    articles: list[dict[str, Any]],
    *,
    path_prefix: str,
) -> list[tuple[str, str, str]]:
    """Build (loc-path, changefreq, priority) tuples for every non-external article.

    Skips externally hosted articles (those with a non-empty ``external_url``)
    because we do not want our sitemap to point at Medium copies. Internal
    pages are keyed by ``?id=<id>&lang=<lang>`` to give each bilingual variant
    its own entry — matches the per-article canonical URLs emitted at runtime.
    """
    entries: list[tuple[str, str, str]] = []
    for article in articles:
        if article.get("external_url"):
            continue
        article_id = article.get("id")
        lang = article.get("lang")
        if not article_id or not lang:
            continue
        loc = f"{path_prefix}article.html?id={article_id}&lang={lang}"
        entries.append((loc, "monthly", "0.5"))
    return entries


def build_sitemap_xml(
    site_config: dict[str, str],
    static_entries: tuple[tuple[str, str, str], ...],
    article_entries: list[tuple[str, str, str]],
) -> str:
    base_url = site_config["site_url"].rstrip("/")
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc_path, changefreq, priority in (*static_entries, *article_entries):
        loc = f"{base_url}{loc_path}"
        lines.extend(
            [
                "  <url>",
                f"    <loc>{escape(loc, quote=False)}</loc>",
                f"    <changefreq>{changefreq}</changefreq>",
                f"    <priority>{priority}</priority>",
                "  </url>",
            ]
        )
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def write_sitemap(
    index_payload: dict[str, Any], site_config: dict[str, str]
) -> None:
    """Write the main-site sitemap, covering both trees and every article."""
    article_entries = _sitemap_article_entries(
        index_payload["articles"], path_prefix="/"
    )
    SITEMAP_PATH.write_text(
        build_sitemap_xml(
            site_config, SITEMAP_STATIC_ENTRIES_MAIN, article_entries
        ),
        encoding="utf-8",
    )


def write_engineering_sitemap(
    index_payload: dict[str, Any], site_config: dict[str, str]
) -> None:
    """Write the engineering-tree sitemap covering technical articles only."""
    article_entries = _sitemap_article_entries(
        index_payload["articles"], path_prefix="/engineer/"
    )
    ENG_SITEMAP_PATH.write_text(
        build_sitemap_xml(
            site_config, SITEMAP_STATIC_ENTRIES_ENG, article_entries
        ),
        encoding="utf-8",
    )


def write_outputs(payloads: dict[str, Any], site_config: dict[str, str]) -> None:
    write_json(INDEX_PATH, payloads["index"])
    write_json(SEARCH_INDEX_PATH, payloads["search"])
    for (lang, article_id), detail in payloads["details"].items():
        out_path = ARTICLES_DATA_DIR / lang / f"{article_id}.json"
        write_json(out_path, detail)
    write_share_pages(
        payloads["details"].values(),
        template_path=ARTICLE_TEMPLATE_PATH,
        out_dir=SHARE_PAGES_DIR,
        site_dir=SITE_DIR,
        site_url=site_config["site_url"],
        url_prefix="/",
        default_image=ARTICLES_SHARE_IMAGE,
    )
    write_series_share_pages(
        series_share_groups(payloads["index"]["articles"]),
        template_path=ARTICLES_TEMPLATE_PATH,
        out_dir=SERIES_SHARE_PAGES_DIR,
        site_dir=SITE_DIR,
        site_url=site_config["site_url"],
        url_prefix="/",
        default_image=ARTICLES_SHARE_IMAGE,
    )
    write_rss(payloads["index"], site_config)
    write_sitemap(payloads["index"], site_config)


def build_engineering_rss_xml(
    site_config: dict[str, str], articles: list[dict[str, Any]], lang: str
) -> str:
    """Build RSS XML for the engineering section (technical articles only)."""
    base_url = site_config["site_url"].rstrip("/")
    eng_url = f"{base_url}/engineer"

    if lang == "zh":
        feed_title = f"{site_config['site_name']} - Engineering Articles (Chinese)"
        feed_link = f"{eng_url}/articles.html?lang=zh"
        feed_desc = "Chinese technical articles feed"
        feed_self = f"{eng_url}/rss.xml"
        feed_lang = "zh-tw"
    else:
        feed_title = f"{site_config['site_name']} - Engineering Articles"
        feed_link = f"{eng_url}/articles.html?lang=en"
        feed_desc = "Technical engineering articles."
        feed_self = f"{eng_url}/rss.xml"
        feed_lang = "en-us"

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{escape(feed_title)}</title>",
        f"    <link>{escape(feed_link)}</link>",
        f"    <description>{escape(feed_desc)}</description>",
        f"    <language>{feed_lang}</language>",
        f'    <atom:link href="{escape(feed_self)}" rel="self" type="application/rss+xml" />',
    ]

    for article in articles:
        link = article["external_url"] or f"{eng_url}/{article['page_url']}"
        lines.extend(
            [
                "    <item>",
                f"      <title>{escape(str(article['title']))}</title>",
                f"      <link>{escape(str(link))}</link>",
                f"      <guid>{escape(str(link))}</guid>",
                f"      <pubDate>{to_rfc822(str(article['published_at']))}</pubDate>",
                f"      <description>{escape(str(article.get('excerpt') or ''))}</description>",
                "    </item>",
            ]
        )

    lines.extend(["  </channel>", "</rss>"])
    return "\n".join(lines) + "\n"


def write_engineering_rss(index_payload: dict[str, Any], site_config: dict[str, str]) -> None:
    """Write a single combined RSS feed for the engineering section."""
    articles = index_payload["articles"]
    # Combine all languages into one engineering RSS feed
    ENG_RSS_PATH.write_text(
        build_engineering_rss_xml(site_config, articles, "en"), encoding="utf-8"
    )


def write_engineering_outputs(payloads: dict[str, Any], site_config: dict[str, str]) -> None:
    """Write engineering site output files (technical articles only)."""
    write_json(ENG_INDEX_PATH, payloads["index"])
    write_json(ENG_SEARCH_INDEX_PATH, payloads["search"])
    for (lang, article_id), detail in payloads["details"].items():
        out_path = ENG_ARTICLES_DATA_DIR / lang / f"{article_id}.json"
        write_json(out_path, detail)
    # Images resolve against the main site tree, which holds every article asset.
    write_share_pages(
        payloads["details"].values(),
        template_path=ENG_ARTICLE_TEMPLATE_PATH,
        out_dir=ENG_SHARE_PAGES_DIR,
        site_dir=SITE_DIR,
        site_url=site_config["site_url"],
        url_prefix="/engineer/",
        default_image=ENG_ARTICLES_SHARE_IMAGE,
    )
    write_series_share_pages(
        series_share_groups(payloads["index"]["articles"]),
        template_path=ENG_ARTICLES_TEMPLATE_PATH,
        out_dir=ENG_SERIES_SHARE_PAGES_DIR,
        site_dir=SITE_DIR,
        site_url=site_config["site_url"],
        url_prefix="/engineer/",
        default_image=ENG_ARTICLES_SHARE_IMAGE,
    )
    write_engineering_rss(payloads["index"], site_config)
    write_engineering_sitemap(payloads["index"], site_config)


def main() -> None:
    if not CONTENT_DIR.exists():
        raise FileNotFoundError(f"Missing content directory: {CONTENT_DIR}")
    if not TAGS_PATH.exists():
        raise FileNotFoundError(f"Missing tags file: {TAGS_PATH}")

    site_config = load_site_config()
    base_tags = load_json(TAGS_PATH)
    if not isinstance(base_tags, dict):
        raise ValueError("content/tags.json must be an object")

    validate_content_asset_paths()
    ensure_output_dirs()
    copy_assets()
    records = load_articles()

    # Main site output: all articles
    payloads = build_payloads(records, base_tags)
    write_outputs(payloads, site_config)

    print(f"Built {len(payloads['index']['articles'])} article entries")
    print(f"Wrote index: {INDEX_PATH.relative_to(ROOT)}")
    print(f"Wrote search index: {SEARCH_INDEX_PATH.relative_to(ROOT)}")
    print(f"Wrote details dir: {ARTICLES_DATA_DIR.relative_to(ROOT)}")
    print(f"Wrote share pages: {SHARE_PAGES_DIR.relative_to(ROOT)} and {SERIES_SHARE_PAGES_DIR.relative_to(ROOT)}")
    print(f"Copied assets: {ASSETS_ARTICLES_DIR.relative_to(ROOT)}")
    print(f"Wrote RSS: {RSS_EN_PATH.relative_to(ROOT)} and {RSS_ZH_PATH.relative_to(ROOT)}")
    print(f"Wrote sitemap: {SITEMAP_PATH.relative_to(ROOT)}")

    # Engineering site output: technical articles only
    technical_records = [r for r in records if r.meta.get("category") == "technical"]
    ensure_engineering_output_dirs()
    copy_engineering_assets(records)

    if technical_records:
        eng_payloads = build_payloads(technical_records, base_tags)
        write_engineering_outputs(eng_payloads, site_config)
        eng_count = len(eng_payloads["index"]["articles"])
    else:
        # Write empty outputs when no technical articles exist
        empty_payloads: dict[str, Any] = {
            "index": {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "tags": base_tags,
                "articles": [],
            },
            "search": {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "articles": {lang: {} for lang in sorted(SUPPORTED_LANGS)},
            },
            "details": {},
        }
        write_engineering_outputs(empty_payloads, site_config)
        eng_count = 0

    print(f"\nEngineering site: {eng_count} technical article entries")
    print(f"Wrote eng index: {ENG_INDEX_PATH.relative_to(ROOT)}")
    print(f"Wrote eng search index: {ENG_SEARCH_INDEX_PATH.relative_to(ROOT)}")
    print(f"Wrote eng details dir: {ENG_ARTICLES_DATA_DIR.relative_to(ROOT)}")
    print(
        f"Wrote eng share pages: {ENG_SHARE_PAGES_DIR.relative_to(ROOT)} "
        f"and {ENG_SERIES_SHARE_PAGES_DIR.relative_to(ROOT)}"
    )
    print(f"Copied eng assets: {ENG_ASSETS_ARTICLES_DIR.relative_to(ROOT)}")
    print(f"Wrote eng RSS: {ENG_RSS_PATH.relative_to(ROOT)}")
    print(f"Wrote eng sitemap: {ENG_SITEMAP_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
