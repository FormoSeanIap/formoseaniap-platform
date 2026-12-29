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
* Unordered and ordered lists. Indenting an item by two or more spaces
  under the previous item nests it. An ordered list keeps the number its
  first item starts from. Lines indented under an item after a blank line
  (paragraphs, tables, further lists) belong to that item.
* Blockquotes.
* Pipe tables: a header row, a ``| --- |`` delimiter row, then body rows.
  Cells render inline markup and ``<br>`` line breaks; column alignment
  colons are accepted but ignored. A header row whose cells are all empty
  makes a table without a header. Rows that are not followed by a valid
  delimiter row stay ordinary paragraph text.
* A backslash before a block marker at the start of a line keeps the line
  as paragraph text: ``1\\.``, ``\\-``, ``\\*``, ``\\+``, ``\\>``, ``\\#``
  and ``\\|`` show the marker without starting a list, quote, heading or
  table.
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
TABLE_CELL_BREAK_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
LIST_ITEM_LINE_RE = re.compile(r"^(?P<indent>\s*)(?:(?P<bullet>[-*])|(?P<number>\d+)\.)\s+(?P<text>.+)$")
# A nested item or a line that belongs to an item is indented at least
# this many columns more than the item's marker.
LIST_CHILD_INDENT = 2
ESCAPED_BLOCK_MARKER_RE = re.compile(
    r"^(?P<indent>\s*)(?:(?P<number>\d+)\\\.(?=\s)|\\(?P<bullet>[-*+])(?=\s)|\\(?P<mark>[>#|]))"
)


def unescape_block_marker(line: str) -> str:
    """Drop the backslash from an escaped block marker at the start of ``line``.

    ``1\\. text`` becomes ``1. text`` and ``\\- text`` becomes ``- text``,
    so a paragraph can start with a number or a dash without turning into
    a list. Lines without such an escape come back unchanged.
    """
    match = ESCAPED_BLOCK_MARKER_RE.match(line)
    if not match:
        return line
    if match.group("number"):
        marker = f"{match.group('number')}."
    else:
        marker = match.group("bullet") or match.group("mark")
    return f"{match.group('indent')}{marker}{line[match.end():]}"


def line_indent(line: str) -> int:
    """Return the number of leading columns of ``line``; a tab counts as four."""
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def dedent_lines(lines: list[str]) -> list[str]:
    """Remove the indentation the non-blank ``lines`` share."""
    expanded = [line.expandtabs(4) for line in lines]
    widths = [line_indent(line) for line in expanded if line.strip()]
    if not widths:
        return ["" for _ in lines]
    cut = min(widths)
    return [line[cut:] if line.strip() else "" for line in expanded]


def render_table_cell(cell: str) -> str:
    """Render one table cell; ``<br>`` inside it becomes a line break."""
    return "<br />".join(render_inline(part.strip()) for part in TABLE_CELL_BREAK_RE.split(cell))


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
    """Render a pipe table, padding or trimming body rows to the header width.

    A header row with only empty cells gives a table without ``<thead>``.
    """
    width = len(header)
    head_html = ""
    if any(cell.strip() for cell in header):
        cells_html = "".join(f"<th>{render_table_cell(cell)}</th>" for cell in header)
        head_html = f"<thead><tr>{cells_html}</tr></thead>"
    body_html = ""
    for row in rows:
        cells = (row + [""] * width)[:width]
        body_html += "<tr>" + "".join(f"<td>{render_table_cell(cell)}</td>" for cell in cells) + "</tr>"
    return (
        '<div class="table-scroll" tabindex="0">'
        f"<table>{head_html}<tbody>{body_html}</tbody></table>"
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
    blockquotes and tables until a boundary flushes them, and emits one
    HTML block per logical Markdown block. A list is read whole, with
    everything indented under its items, and rendered as one block.
    """
    return "\n".join(render_blocks(markdown.splitlines(), set()))


def list_block_end(lines: list[str], start: int) -> int:
    """Return the index just past the list that starts at ``lines[start]``.

    The list goes on through further items, through lines indented under
    an item, and across blank lines that are followed by such an indented
    line. A blank line followed by anything else ends it, as does an
    unindented line that is not an item.
    """
    base = line_indent(lines[start])
    index = start + 1
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            following = index
            while following < len(lines) and not lines[following].strip():
                following += 1
            if following < len(lines) and line_indent(lines[following]) >= base + LIST_CHILD_INDENT:
                index = following
                continue
            break
        if line_indent(line) >= base + LIST_CHILD_INDENT:
            index += 1
            continue
        if LIST_ITEM_LINE_RE.match(line) and not is_thematic_break(line) and line_indent(line) >= base:
            index += 1
            continue
        break
    return index


def render_list_item(text: str, child_lines: list[str], heading_ids: set[str]) -> str:
    """Render one list item: its text, then any blocks indented under it.

    Lines right under the item's text, before any blank line, continue that
    text unless they are a nested item or a table row. When the item holds
    more than nested lists, its text is wrapped in a paragraph so it sits
    evenly with the paragraphs and tables after it.
    """
    continuation: list[str] = []
    rest = list(child_lines)
    while rest and rest[0].strip() and not LIST_ITEM_LINE_RE.match(rest[0]) and not TABLE_ROW_RE.match(rest[0]):
        continuation.append(rest.pop(0).strip())
    text_html = render_inline(" ".join([text.strip(), *continuation]).strip())
    blocks = render_blocks(dedent_lines(rest), heading_ids) if any(line.strip() for line in rest) else []
    if not blocks:
        return f"<li>{text_html}</li>"
    if all(block.startswith(("<ul>", "<ol>", "<ol ")) for block in blocks):
        return f"<li>{text_html}{''.join(blocks)}</li>"
    return f"<li><p>{text_html}</p>{''.join(blocks)}</li>"


def render_list_block(lines: list[str], heading_ids: set[str]) -> str:
    """Render the list ``lines`` (from :func:`list_block_end`) as HTML lists.

    Items at the first item's indentation are siblings; everything indented
    further belongs to the item above it. A switch between ``-`` and ``1.``
    items starts a new list, and an ordered list starting at a number other
    than 1 keeps that number.
    """
    base = line_indent(lines[0])
    items: list[tuple[str, str | None, str, list[str]]] = []
    for line in lines:
        match = LIST_ITEM_LINE_RE.match(line)
        if match and line_indent(line) < base + LIST_CHILD_INDENT:
            kind = "ol" if match.group("number") else "ul"
            items.append((kind, match.group("number"), match.group("text"), []))
        else:
            items[-1][3].append(line)

    html: list[str] = []
    group: list[tuple[str, str | None, str, list[str]]] = []

    def flush_group() -> None:
        if not group:
            return
        kind = group[0][0]
        attrs = ""
        if kind == "ol" and int(group[0][1] or "1") != 1:
            attrs = f' start="{int(group[0][1] or "1")}"'
        items_html = "".join(render_list_item(text, children, heading_ids) for _, _, text, children in group)
        html.append(f"<{kind}{attrs}>{items_html}</{kind}>")
        group.clear()

    for item in items:
        if group and group[-1][0] != item[0]:
            flush_group()
        group.append(item)
    flush_group()
    return "\n".join(html)


def render_blocks(lines: list[str], heading_ids: set[str]) -> list[str]:
    """Return the HTML blocks for Markdown ``lines``.

    ``heading_ids`` collects the ids handed out so far, so headings inside
    list items never repeat an id from the rest of the article.
    """
    out: list[str] = []
    paragraph: list[str] = []
    quote_lines: list[str] = []
    table_lines: list[str] = []
    pending_blank_lines = 0
    in_code = False
    code_lang = ""
    code_lines: list[str] = []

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
            flush_quote()
            header = split_table_row(table_lines[0])
            rows = [split_table_row(row) for row in table_lines[2:]]
            append_block(build_table_html(header, rows))
        else:
            paragraph.extend(table_lines)
        table_lines = []

    index = 0
    while index < len(lines):
        line = lines[index].rstrip("\n")
        index += 1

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
            flush_quote()
            in_code = True
            code_lang = line[3:].strip()
            code_lines = []
            continue

        if not line.strip():
            flush_paragraph()
            flush_quote()
            pending_blank_lines += 1
            continue

        if line.strip() == "\\":
            flush_paragraph()
            flush_quote()
            pending_blank_lines = 0
            if out:
                append_small_break()
            continue

        if is_thematic_break(line):
            flush_pending_blank_lines()
            flush_paragraph()
            flush_quote()
            if out:
                append_block("<hr />")
            continue

        heading_match = ATX_HEADING_RE.match(line)
        if heading_match:
            flush_pending_blank_lines()
            flush_paragraph()
            flush_quote()
            level = len(heading_match.group("hashes"))
            title_html = render_inline((heading_match.group("title") or "").strip())
            heading_id = unique_heading_id(title_html, heading_ids)
            append_block(f'<h{level} id="{escape(heading_id, quote=True)}">{title_html}</h{level}>')
            continue

        if LIST_ITEM_LINE_RE.match(line):
            flush_pending_blank_lines()
            flush_paragraph()
            flush_quote()
            end = list_block_end(lines, index - 1)
            append_block(render_list_block(lines[index - 1:end], heading_ids))
            index = end
            continue

        quote_match = re.match(r"^\s*>\s?(.+)$", line)
        if quote_match:
            flush_pending_blank_lines()
            flush_paragraph()
            quote_lines.append(quote_match.group(1))
            continue

        image_only_match = IMAGE_ONLY_LINE_RE.match(line)
        if image_only_match:
            flush_pending_blank_lines()
            flush_paragraph()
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
                flush_quote()
                append_block(embedded_html)
                continue

        flush_pending_blank_lines()
        paragraph.append(unescape_block_marker(line))

    flush_table()
    flush_paragraph()
    flush_quote()

    if in_code:
        code_text = escape("\n".join(code_lines))
        class_attr = f' class="language-{escape(code_lang)}"' if code_lang else ""
        out.append(f"<pre><code{class_attr}>{code_text}</code></pre>")

    return out
