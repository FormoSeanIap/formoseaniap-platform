# Article images

Summary cards and diagrams that sit inside articles, drawn as HTML/CSS so the
text can be edited and the image rendered again. Each folder holds one
article's templates; `shared.css` and `measure.js` are shared by all of them.

## Render

```bash
python3 scripts/render_article_images.py              # every template
python3 scripts/render_article_images.py path/to.html # only these
```

The script needs Google Chrome or Chromium (set `CHROME` to use another
executable). It lays each page out in headless Chrome, reads its height, and
saves a screenshot at twice the CSS size to the path in the template's
`<meta name="output">`.

## Conventions

- Lay out on the 600px canvas from `shared.css` and keep body text at 26px or
  more: phones show the image about 290px wide, so 26px reads as about 13px.
- Name the output `name@2x.png`, next to the article's `zh.md`. The build shows
  an `@2x` image at half its pixel size, so it is 600px wide on desktop and
  stays sharp on high-density screens.
- Use the palette in `shared.css`; it matches the existing charts in the
  articles.
- Only condense what the article says. Repeat the image's text in the alt text
  of the markdown image so screen readers and search engines get it too.
- After rendering, run `python3 scripts/build_articles.py` and check the page in
  the local preview at desktop and phone widths.
