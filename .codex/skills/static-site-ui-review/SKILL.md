---
name: static-site-ui-review
description: Review and finalize frontend changes in this static portfolio repo. Use when tasks touch site/*.html, site/assets/css/**, site/assets/js/**, article list/detail rendering, responsive behavior, navigation, accessibility, typography, or visual regressions on the Home, Projects, Articles, and About pages.
---

# Static Site UI Review

## Overview

Review frontend changes in this repo with a static-site mindset. Prioritize readable content, stable layout, responsive behavior, and small purposeful JavaScript over framework-heavy solutions.

## Start With File Scope

- Map changed files to responsibility before editing:
  - `site/*.html`: page structure and content slots
  - `site/assets/css/variables.css`: tokens, colors, spacing scale, type scale, motion, max width
  - `site/assets/css/layout.css`: page shell, section spacing, grids, sticky header, breakpoints
  - `site/assets/css/components.css`: cards, chips, tags, article body styles, reusable UI pieces
  - `site/assets/js/main.js`: shared nav state, reveal animation, landing-page enhancement, footer year
  - `site/assets/js/articles.js`: article list/detail rendering, filters, series navigation, translation links
- Treat `content/articles/**` as source of truth when article content drives the change.
- Never hand-edit `site/data/**`; rebuild generated article data instead.

## Review Workflow

1. Identify whether the problem is structure, styling, behavior, or content/build output before changing files.
2. Read the smallest relevant HTML, CSS, and JS files together so layout and behavior are reviewed in context.
3. Check desktop and mobile behavior. Default to narrow-width review because content pages regress there first.
4. Run the smallest relevant verification:
   - Run `python3 scripts/build_articles.py` when article content or article rendering changes.
   - Preview `site/` with a simple static server when layout, filters, navigation, or page rendering changes.
5. Report findings first. Call out bugs, regressions, accessibility risks, and missing verification before offering summary or polish suggestions.

## Core Review Priorities

### Layout And Spacing

- Preserve a clear max width and comfortable whitespace.
- Check chip wrapping, card padding, section spacing, and header/footer alignment.
- Prefer fixing layout with CSS before adding JavaScript.
- Do not pin page UI with `position: fixed`: `body` keeps a transform from its entrance animation (`.page-ready`), so a fixed element scrolls with the page. Use a sticky container, as the floating contents button does (`.article-toc-dock`), or a modal `<dialog>`, which sits above the page.

### Typography And Reading Experience

- Protect heading hierarchy, paragraph width, line height, and contrast.
- Optimize article pages for long-form reading before adding decorative changes.
- Avoid visually noisy styling that competes with the content.

### Responsive Behavior

- Verify behavior around the existing breakpoints in `site/assets/css/layout.css`, especially near `900px` and `680px`.
- Check sticky-header interactions, anchor offsets, filter rows, long titles, and image overflow.
- Confirm the mobile header remains usable after stacking.

### Interaction And Navigation

- Confirm active nav state from `site/assets/js/main.js`.
- Confirm filter chips, series navigation, translation links, and external article links from `site/assets/js/articles.js`.
- Preserve visible focus states and obvious link affordance.

### Accessibility

- Keep semantic HTML. Use links for navigation and buttons only for actions.
- Preserve `aria-label`, `aria-current`, `hidden`, and keyboard-focus behavior.
- Check that text remains legible against the dark theme.

## Page-Specific Checks

### Articles List

- Verify language, category, and tag filters reflect the current scope.
- Verify the series context banner only appears in series mode and its actions still work.
- Verify the empty state and chip wrapping still read cleanly.
- Confirm article cards still show series and part metadata correctly.

### Article Detail

- Verify title, excerpt, meta, top action row, series list, contents (below 1100px), article body, series pager, and tags render in that order.
- Verify the top and bottom action rows stay in sync. Both leave previous/next out on purpose, because the series list above the article body and the series pager cards after it replace them.
- Verify both action rows render as plain text links, not pills: on the article page a pill only ever means a topic tag. In the bottom row, `Back to top` sits on the right.
- Verify `Back to top` lands correctly below the sticky desktop header.
- Verify the series list, the series pager, and translation links remain coherent. A standalone article shows neither. The series list sits at the top of the article card and lists every article in the series in reading order (the pager's order): part numbers for numbered parts and a dot for an article without one, the current article unlinked, in bold and marked `You are here` (`目前這篇`), and the next one labelled `Next →` (`下一部 →`, or `下一篇 →` when either article has no part number). A series longer than six articles (four on phones) shows five around the current one (three on phones), and a `Show all` (`顯示全部`) button at the end of the heading row toggles the rest with `aria-expanded`.
- Verify the pager after the body has two fixed slots: the previous article always on the left and the next one always on the right. After a series' first article, a start card takes the left slot: it says `This is the first part` (`已經是第一部`) and links to the series home (`← Series home`, `← 系列首頁`). After its last article, the mirror-image end card takes the right slot (`This is the last part` / `已經是最後一部`, `Series home →`). Their labels are sentences, so they keep their case.
- On phones (680px and below), verify the pager cards stay side by side: a compact previous card (direction and part number) or the start card beside a wider next or end card, with every label on one line. In the series list, the `You are here` badge and the `Next` label follow the title on its last line, and titles are never cut off, since titles in one series often differ only at the end.
- Verify the contents (`目錄`) appear only on an article with at least three entries and a read time of at least five minutes; others keep the full-width card. The entries are the article's own top heading level and the level below it.
- At 1100px and wider, verify the contents sit in a right column that sticks below the header, highlight the section being read (`aria-current="location"`), and scroll on their own when taller than the screen. An entry lands its heading just below the header and updates the address.
- Below 1100px, verify a collapsed `Contents · N sections` (`目錄 · N 節`) row sits at the top of the card after the series list. Past that row, a floating `Contents` (`目錄`) button shows at the bottom right, and it hides as the article text ends, so it never covers the series cards. It opens a bottom sheet that marks the current section. The backdrop, `Close` (`關閉`), Esc and an entry close it, and an entry then jumps to its heading.
- Verify section links: on a screen with a mouse, hovering a heading shows a `#`. A click jumps there, copies the section's address and shows `Link copied` (`已複製連結`). Touch screens show no `#`. Opening an address that ends in `#heading` lands on that heading below the header.
- Verify the kicker shows `Part N of M` (`第 N 部（共 M 部）`) on numbered parts, where M is the highest part number in that language.
- Verify spacing for headings, lists, quotes, links, and images inside the article body.
- Verify local article images carry `width` and `height` (the build reads them from each PNG or JPEG), so lazy images do not push the text down while a reader scrolls or jumps.

### Shared Pages

- Verify shared shell consistency across `site/index.html`, `site/projects.html`, and `site/about.html`.
- Treat the landing-page orb effect as enhancement, not required layout logic.

## Decision Rules

- Edit `site/assets/css/variables.css` when the problem is global.
- Edit `site/assets/css/layout.css` when the issue is page shell, breakpoint behavior, or positioning across multiple components.
- Edit `site/assets/css/components.css` when the issue is localized to cards, chips, tags, or article body styling.
- Edit JavaScript only when HTML or CSS cannot solve the problem.
- Ask whether a change belongs in content, template, CSS, or JS before editing.

## Verification Checklist

- Preview at one desktop width and one mobile width.
- Check keyboard focus on the main nav, relevant filter chips, and article action links.
- Check long article titles, excerpts, and tag combinations for wrapping problems.
- For article/detail changes, verify series pages, translations, and external-link mode if relevant.
- State explicitly what was not verified.

## Output Expectations

- For review requests, list findings by severity with concrete file references.
- State explicitly when no findings are discovered.
- Mention residual risks such as unverified mobile behavior, build output not regenerated, or manual preview not performed.
