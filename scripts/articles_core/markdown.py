"""Minimal Markdown-to-HTML renderer used by the article build pipeline.

This is deliberately a small, opinionated subset. The site ships everything
as static HTML so authors can rely on whatever Markdown features are here
and nothing else. What the renderer supports:

* Paragraphs, blank-line paragraph breaks, and a custom ``\\`` line that
  produces a small in-paragraph break.
* ATX headings (``#`` through ``######``, followed by a space). Each
  heading gets an ``id`` made from its text, so readers can link to a
  section and the article page can build a table of contents. A ``#``
  line without the space, such as ``#hashtag``, stays paragraph text.
* Fenced code blocks with optional language tag.
* Unordered and ordered lists (single-level).
* Blockquotes.
* Pipe tables: a header row, a ``| --- |`` delimiter row, then body rows.
  Cells render inline markup; column alignment colons are accepted but
  ignored. Rows that are not followed by a valid delimiter row stay
  ordinary paragraph text.
* Inline emphasis via ``**bold**``, ``__bold__``, ``*italic*``, and
  ``_italic_`` with a conservative italic rule so ``snake_case`` survives.
* Inline code, links, and images (including an "image only on its own
  line" mode that pulls the title out as a caption).
* A small "embedded media" hook: a standalone ``[Embedded Media](url)``
  line becomes an iframe when the URL is a recognised YouTube or Vimeo
  video.

The renderer does its own escaping, so callers pass raw Markdown and
receive HTML safe to drop into an article template.
"""

from __future__ import annotations

import re
import unicodedata
from html import escape, unescape
from urllib.parse import parse_qs, quote, urlencode, urlparse


ATX_HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})(?:[ \t]+(?P<title>.*))?$")

# Element ids on the article page: site/article.html, site-eng/article.html
# and the elements site/assets/js/articles.js adds. A heading whose id would
# match one gets a numeric suffix instead, so a section link never lands on
# page chrome. tests/test_build_articles.py checks the two pages against
# this list.
RESERVED_HEADING_IDS = frozenset(
    {
        "main-content",
        "article-top",
        "article-kicker",
        "article-title",
        "article-excerpt",
        "article-meta",
        "article-links",
        "article-series-list",
        "article-series-list-items",
        "article-toc-inline",
        "article-body",
        "article-series-nav",
        "article-tags",
        "article-end-links",
        "article-toc",
        "article-toc-button",
        "article-toc-sheet",
        "article-toc-sheet-title",
    }
)

IMAGE_INLINE_RE = re.compile(
    r'!\[(?P<alt>[^\]]*)\]\((?P<src>[^)\s]+?)(?:\s+"(?P<title>(?:[^"\\]|\\.)*)")?\)'
)
IMAGE_ONLY_LINE_RE = re.compile(
    r'^\s*!\[(?P<alt>[^\]]*)\]\((?P<src>[^)\s]+?)(?:\s+"(?P<title>(?:[^"\\]|\\.)*)")?\)\s*$'
)
EMBED_LINK_ONLY_RE = re.compile(
    r'^\s*\[(?P<label>[^\]]+)\]\((?P<href>[^)]+)\)\s*$'
)


def apply_emphasis_markup(text: str) -> str:
    """Return ``text`` with Markdown emphasis markers replaced by HTML.

    Bold is applied first so paired ``**`` or ``__`` are consumed before
    the italic pass looks at them. Italic markers use a conservative
    word-boundary rule so identifiers like ``snake_case`` keep their
    underscores instead of sprouting ``<em>`` tags.
    """
    # Bold first so paired markers are consumed before italic.
    text = re.sub(r"(?<!\\)\*\*([^\n*]+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\\)__([^\n_]+?)__", r"<strong>\1</strong>", text)
    # Keep italic conservative to avoid converting snake_case identifiers.
    text = re.sub(r"(?<!\\)(?<!\w)\*([^\n*]+?)\*(?!\w)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!\\)(?<!\w)_([^\n_]+?)_(?!\w)", r"<em>\1</em>", text)
    return text


def unescape_image_title(value: str | None) -> str | None:
    """Unescape ``\\"`` and ``\\\\`` inside an image ``title`` attribute.

    Markdown image titles allow a backslash-escaped double-quote so the
    title itself can contain a literal quote. This normalises the
    captured group back to its human-visible form.
    """
    if value is None:
        return None
    return re.sub(r'\\(["\\])', r"\1", value)


def is_embedded_media_label(label: str) -> bool:
    """Return ``True`` when ``label`` is the sentinel embedded-media label."""
    return label.strip().lower() == "embedded media"


def normalize_video_embed_url(raw_href: str) -> str | None:
    """Return an embeddable iframe URL for recognised YouTube/Vimeo links.

    Supports the common YouTube URL shapes (``watch?v=``, ``youtu.be``,
    ``shorts/``, ``/embed/``), preserves ``start``/``end``/``list``
    query params, and coerces the ``t=`` shortcut into the iframe's
    ``start`` param. Supports Vimeo ``vimeo.com/<id>`` and
    ``player.vimeo.com/video/<id>`` shapes.

    Returns ``None`` when the URL is not a recognised embeddable video,
    which lets the caller fall back to an ordinary link.
    """
    parsed = urlparse(raw_href.strip())
    host = parsed.netloc.lower()
    path = parsed.path.strip("/")
    query = parse_qs(parsed.query)

    def build_youtube_url(video_id: str | None) -> str | None:
        if not video_id:
            return None
        params: dict[str, str] = {}
        for key in ("start", "end", "list"):
            values = query.get(key)
            if values and values[-1]:
                params[key] = values[-1]
        if "start" not in params:
            values = query.get("t")
            if values and values[-1]:
                params["start"] = values[-1].rstrip("s")
        qs = f"?{urlencode(params)}" if params else ""
        return f"https://www.youtube.com/embed/{quote(video_id, safe='')}{qs}"

    if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if path.startswith("embed/"):
            return build_youtube_url(path.split("/", 1)[1].split("/", 1)[0])
        if path == "watch":
            values = query.get("v")
            return build_youtube_url(values[-1] if values else None)
        if path.startswith("shorts/"):
            return build_youtube_url(path.split("/", 1)[1].split("/", 1)[0])

    if host == "youtu.be":
        return build_youtube_url(path.split("/", 1)[0] if path else None)

    def build_vimeo_url(video_id: str | None) -> str | None:
        if not video_id or not re.fullmatch(r"\d+", video_id):
            return None
        return f"https://player.vimeo.com/video/{video_id}"

    if host in {"vimeo.com", "www.vimeo.com"}:
        return build_vimeo_url(path.split("/", 1)[0] if path else None)

    if host == "player.vimeo.com" and path.startswith("video/"):
        return build_vimeo_url(path.split("/", 1)[1].split("/", 1)[0])

    return None


def build_embedded_media_html(raw_href: str, label: str) -> str | None:
    """Return an ``<iframe>`` block for ``raw_href`` or ``None`` when not embeddable."""
    embed_url = normalize_video_embed_url(raw_href)
    if embed_url is None:
        return None

    title = label.strip() if label.strip() and not is_embedded_media_label(label) else "Embedded video"
    return (
        '<div class="embedded-media">'
        f'<iframe src="{escape(embed_url, quote=True)}" title="{escape(title, quote=True)}" '
        'loading="lazy" referrerpolicy="strict-origin-when-cross-origin" '
        'allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" '
        "allowfullscreen></iframe>"
        "</div>"
    )


def render_inline(text: str) -> str:
    """Render a single line of Markdown inline markup to HTML.

    Inline code, images, and links are tokenised first so their contents
    are not mangled by the emphasis pass. The surrounding text is then
    HTML-escaped, emphasis markers are applied, and the tokens are
    substituted back in place of their placeholders.
    """
    tokens: dict[str, str] = {}
    token_idx = 0

    def stash(html: str) -> str:
        nonlocal token_idx
        key = f"@@INLINE{token_idx}@@"
        token_idx += 1
        tokens[key] = html
        return key

    def code_repl(match: re.Match[str]) -> str:
        return stash(f"<code>{escape(match.group(1))}</code>")

    def image_repl(match: re.Match[str]) -> str:
        alt = escape(match.group("alt"))
        src = escape(match.group("src"), quote=True)
        title = unescape_image_title(match.group("title"))
        title_attr = f' title="{escape(title, quote=True)}"' if title else ""
        return stash(f'<img src="{src}" alt="{alt}" loading="lazy"{title_attr} />')

    def link_repl(match: re.Match[str]) -> str:
        label_html = render_inline(match.group(1))
        raw_href = match.group(2).strip()
        href = escape(raw_href, quote=True)
        if raw_href.startswith(("http://", "https://")):
            html = f'<a href="{href}" target="_blank" rel="noopener noreferrer">{label_html}</a>'
        else:
            html = f'<a href="{href}">{label_html}</a>'
        return stash(html)

    text = re.sub(r"`([^`]+)`", code_repl, text)
    text = IMAGE_INLINE_RE.sub(image_repl, text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link_repl, text)

    escaped = escape(text)
    escaped = apply_emphasis_markup(escaped)

    for token, html in tokens.items():
        escaped = escaped.replace(token, html)
    return escaped


TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
TABLE_DELIMITER_CELL_RE = re.compile(r"^:?-+:?$")


def split_table_row(line: str) -> list[str]:
    """Return the trimmed cells of a ``| a | b |`` row; ``\\|`` is a literal pipe."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", body)]


def is_table_delimiter_row(line: str) -> bool:
    cells = split_table_row(line)
    return bool(cells) and all(TABLE_DELIMITER_CELL_RE.match(cell) for cell in cells)


def build_table_html(header: list[str], rows: list[list[str]]) -> str:
    """Render a pipe table, padding or trimming body rows to the header width."""
    width = len(header)
    head_html = "".join(f"<th>{render_inline(cell)}</th>" for cell in header)
    body_html = ""
    for row in rows:
        cells = (row + [""] * width)[:width]
        body_html += "<tr>" + "".join(f"<td>{render_inline(cell)}</td>" for cell in cells) + "</tr>"
    return (
        '<div class="table-scroll" tabindex="0">'
        f"<table><thead><tr>{head_html}</tr></thead><tbody>{body_html}</tbody></table>"
        "</div>"
    )


def is_thematic_break(line: str) -> bool:
    """Return ``True`` when ``line`` is a Markdown thematic break (``---``, ``***``, ``___``)."""
    stripped = line.strip()
    return bool(
        re.fullmatch(r"(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})", stripped)
    )


def heading_slug(text: str) -> str:
    """Return ``text`` as a heading id: lowercased, spaces as hyphens,
    punctuation and symbols dropped.

    Letters and digits of every script survive, so a Chinese heading keeps
    its characters (``求職時程`` stays ``求職時程``) and ``Why Terraform?``
    becomes ``why-terraform``. Returns an empty string when nothing is left.
    """
    slug = unicodedata.normalize("NFKC", text).strip().lower()
    slug = re.sub(r"\s+", "-", slug)
    slug = re.sub(r"[^\w-]", "", slug)
    return re.sub(r"-{2,}", "-", slug).strip("-")


def unique_heading_id(title_html: str, used_ids: set[str]) -> str:
    """Return an id for a heading whose rendered inline HTML is ``title_html``.

    The id comes from the heading's visible text, without the inline markup.
    A heading with no usable text gets ``section``. A repeated id, or one
    that matches an element id on the article page, gets ``-2``, ``-3`` and
    so on. Each id handed out is added to ``used_ids``.
    """
    visible_text = unescape(re.sub(r"<[^>]+>", "", title_html))
    base = heading_slug(visible_text) or "section"
    candidate = base
    suffix = 2
    while candidate in used_ids or candidate in RESERVED_HEADING_IDS:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used_ids.add(candidate)
    return candidate


def markdown_to_html(markdown: str) -> str:
    """Return the HTML rendering of a Markdown document.

    Implements the block-level grammar described in this module's
    docstring. The renderer walks lines once, buffering open paragraphs,
    lists, and blockquotes until a boundary flushes them, and emits one
    HTML block per logical Markdown block.
    """
    lines = markdown.splitlines()
    out: list[str] = []
    paragraph: list[str] = []
    list_items: list[str] = []
    ordered_items: list[str] = []
    quote_lines: list[str] = []
    table_lines: list[str] = []
    pending_blank_lines = 0
    in_code = False
    code_lang = ""
    code_lines: list[str] = []
    heading_ids: set[str] = set()

    def append_block(html: str) -> None:
        out.append(html)

    def flush_pending_blank_lines() -> None:
        nonlocal pending_blank_lines
        if pending_blank_lines >= 2 and out:
            append_block('<div class="article-break article-break--large" aria-hidden="true"></div>')
        pending_blank_lines = 0

    def append_small_break() -> None:
        append_block('<div class="article-break article-break--small" aria-hidden="true"></div>')

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            joined = " ".join(part.strip() for part in paragraph if part.strip())
            rendered = render_inline(joined)
            append_block(f"<p>{rendered}</p>")
            paragraph = []

    def flush_list() -> None:
        nonlocal list_items
        if list_items:
            items = "".join(f"<li>{render_inline(item)}</li>" for item in list_items)
            append_block(f"<ul>{items}</ul>")
            list_items = []

    def flush_ordered_list() -> None:
        nonlocal ordered_items
        if ordered_items:
            items = "".join(f"<li>{render_inline(item)}</li>" for item in ordered_items)
            append_block(f"<ol>{items}</ol>")
            ordered_items = []

    def flush_quote() -> None:
        nonlocal quote_lines
        if quote_lines:
            quote_body = " ".join(part.strip() for part in quote_lines if part.strip())
            append_block(f"<blockquote><p>{render_inline(quote_body)}</p></blockquote>")
            quote_lines = []

    def flush_table() -> None:
        # Pipe rows are buffered until a non-row line arrives. Without a
        # delimiter row they fall back to paragraph text, as they did
        # before tables were supported.
        nonlocal table_lines
        if not table_lines:
            return
        if len(table_lines) >= 2 and is_table_delimiter_row(table_lines[1]):
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            header = split_table_row(table_lines[0])
            rows = [split_table_row(row) for row in table_lines[2:]]
            append_block(build_table_html(header, rows))
        else:
            paragraph.extend(table_lines)
        table_lines = []

    for raw in lines:
        line = raw.rstrip("\n")

        if not in_code:
            if TABLE_ROW_RE.match(line):
                flush_pending_blank_lines()
                table_lines.append(line)
                continue
            flush_table()

        if in_code:
            if line.startswith("```"):
                class_attr = f' class="language-{escape(code_lang)}"' if code_lang else ""
                code_text = escape("\n".join(code_lines))
                append_block(f"<pre><code{class_attr}>{code_text}</code></pre>")
                in_code = False
                code_lang = ""
                code_lines = []
            else:
                code_lines.append(line)
            continue

        if line.startswith("```"):
            flush_pending_blank_lines()
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            in_code = True
            code_lang = line[3:].strip()
            code_lines = []
            continue

        if not line.strip():
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            pending_blank_lines += 1
            continue

        if line.strip() == "\\":
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            pending_blank_lines = 0
            if out:
                append_small_break()
            continue

        if is_thematic_break(line):
            flush_pending_blank_lines()
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            if out:
                append_block("<hr />")
            continue

        heading_match = ATX_HEADING_RE.match(line)
        if heading_match:
            flush_pending_blank_lines()
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            level = len(heading_match.group("hashes"))
            title_html = render_inline((heading_match.group("title") or "").strip())
            heading_id = unique_heading_id(title_html, heading_ids)
            append_block(f'<h{level} id="{escape(heading_id, quote=True)}">{title_html}</h{level}>')
            continue

        ul_match = re.match(r"^\s*[-*]\s+(.+)$", line)
        if ul_match:
            flush_pending_blank_lines()
            flush_paragraph()
            flush_ordered_list()
            flush_quote()
            list_items.append(ul_match.group(1))
            continue

        ol_match = re.match(r"^\s*\d+\.\s+(.+)$", line)
        if ol_match:
            flush_pending_blank_lines()
            flush_paragraph()
            flush_list()
            flush_quote()
            ordered_items.append(ol_match.group(1))
            continue

        quote_match = re.match(r"^\s*>\s?(.+)$", line)
        if quote_match:
            flush_pending_blank_lines()
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            quote_lines.append(quote_match.group(1))
            continue

        image_only_match = IMAGE_ONLY_LINE_RE.match(line)
        if image_only_match:
            flush_pending_blank_lines()
            flush_paragraph()
            flush_list()
            flush_ordered_list()
            flush_quote()
            append_block(f'<p class="image-block">{render_inline(line.strip())}</p>')
            title = unescape_image_title(image_only_match.group("title"))
            if title:
                append_block(f'<p class="image-caption">{render_inline(title)}</p>')
            continue

        embed_only_match = EMBED_LINK_ONLY_RE.match(line)
        if embed_only_match and is_embedded_media_label(embed_only_match.group("label")):
            embedded_html = build_embedded_media_html(
                embed_only_match.group("href"),
                embed_only_match.group("label"),
            )
            if embedded_html:
                flush_pending_blank_lines()
                flush_paragraph()
                flush_list()
                flush_ordered_list()
                flush_quote()
                append_block(embedded_html)
                continue

        flush_pending_blank_lines()
        paragraph.append(line)

    flush_table()
    flush_paragraph()
    flush_list()
    flush_ordered_list()
    flush_quote()

    if in_code:
        code_text = escape("\n".join(code_lines))
        class_attr = f' class="language-{escape(code_lang)}"' if code_lang else ""
        out.append(f"<pre><code{class_attr}>{code_text}</code></pre>")

    return "\n".join(out)
