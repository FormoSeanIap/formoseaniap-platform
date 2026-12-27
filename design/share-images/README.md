# Link-preview cards

The 1200×630 images Facebook, LINE, Slack and X show when someone shares a
page, drawn as HTML/CSS so the text can be edited and the cards rendered
again. Each template is one card; `shared.css` holds their common look.

## Render

```bash
python3 scripts/render_share_images.py              # every card
python3 scripts/render_share_images.py path/to.html # only these
```

The script needs Google Chrome or Chromium (set `CHROME` to use another
executable). It takes a screenshot of each 600×315 page at 2x and saves it to
the path in the template's `<meta name="output">`, which must be in
`site/assets/og/`.

## Where the cards are used

- `default.png`: the home page.
- `articles.png`, `projects.png`, `podcasts.png`, `artworks.png`, `about.png`:
  those pages. `articles.png` is also the image for article and series links
  that have no usable image of their own.
- `engineering.png`, `engineering-projects.png`, `engineering-articles.png`:
  the `/engineer/` pages, which point at the same main-site URLs.
  `engineering-articles.png` is the fallback for engineering article and series
  links.

Each page names its card in `og:image` and `twitter:image`, with
`og:image:width`/`og:image:height` and alt text that repeats the card's text.

## Conventions

- Take the subtitle from the page's own tagline, so a card says only what the
  page says.
- Keep text in the left column; the gate mark from `favicon.svg` sits on the
  right. Previews often show a card about 500px wide, so keep the text large.
- The font stack starts with Baskerville and Times New Roman because both draw
  the a̍ in the name; check the name after changing fonts.
- After rendering, look at each card at full size and at about 500px wide.
