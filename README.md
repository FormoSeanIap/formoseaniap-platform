# Formoseaniap Platform

Static-first personal portfolio platform for writing, projects, podcasts, and a small private analytics surface. A dedicated engineering section at [`/engineer/`](https://www.formoseaniap.com/engineer/) presents a professional engineering portfolio under the same domain.

Live site: [https://www.formoseaniap.com/](https://www.formoseaniap.com/)

## Website Preview

| Light mode | Dark mode |
| --- | --- |
| ![Homepage light mode](docs/assets/readme/homepage-light.png) | ![Homepage dark mode](docs/assets/readme/homepage-dark.png) |

## At a Glance

| Area | What it does |
| --- | --- |
| Site delivery | Static pages are served from private S3 buckets through a single CloudFront distribution. The main site and engineering section each have their own S3 origin. |
| Edge protection | AWS WAF sits at the CloudFront layer for rate limiting and edge filtering. |
| Writing pipeline | Markdown in `content/articles/**` is built into JSON and RSS artifacts under `site/data/` (all articles) and `site-eng/data/` (technical articles only), plus one pre-rendered copy of `article.html` per article and language that carries the article's link-preview tags. |
| Podcast page | The browser reads podcast feeds through the same CloudFront domain so third-party CORS restrictions do not break the page. |
| Backend | A small analytics/admin backend uses CloudFront + API Gateway + Lambda + DynamoDB. |
| Auth | The private analytics page uses Cognito managed login with Authorization Code + PKCE. |
| DNS | Cloudflare is still the live DNS provider today; Route 53 is the planned future authoritative DNS home. |
| Engineering section | A professional engineering portfolio at `/engineer/` is served through the same CloudFront distribution using path-based routing with a separate S3 origin. |
| Deployments | GitHub Actions validates, plans, previews, and promotes production through AWS OIDC role assumption. |

## Architecture

### Web
![AWS architecture diagram for the platform](docs/assets/readme/architecture.png)

Sources:
- [`docs/assets/readme/architecture.svg`](docs/assets/readme/architecture.svg)
- [`docs/assets/readme/architecture.png`](docs/assets/readme/architecture.png)
- [`docs/assets/readme/architecture.drawio`](docs/assets/readme/architecture.drawio)

Current DNS note: the diagram shows the target DNS design with Route 53, but the live domain is still using Cloudflare today. Route 53 is the planned destination once the DNS migration is finished.

### Path-based routing for the engineering section

The engineering section at `/engineer/` is served through the same CloudFront distribution as the main site. A single distribution with path-based routing was chosen over a separate distribution to preserve CloudFront Free plan distribution slots (the Free plan allows 3 per account).

The setup works as follows:

1. An ordered cache behavior matches the `/engineer/*` path pattern and routes requests to a separate S3 origin containing the engineering site content.
2. Engineering site objects live under an `engineer/` prefix inside that private S3 bucket (e.g. `engineer/index.html`, `engineer/projects.html`). The request URI and the S3 object key use the same `/engineer/` path, which keeps the CloudFront cache key for engineering pages distinct from main-site pages at the equivalent filename.
3. A CloudFront Function (`engineer-path-rewrite`) associated with the `/engineer/*` cache behavior resolves directory-style requests to the matching `index.html` object (e.g. `/engineer/` → `/engineer/index.html`) and serves `/engineer/article.html?id=<id>&lang=<lang>` from that article's pre-rendered copy (see the SEO surface note below). It does not strip the `/engineer` prefix, because the CloudFront Free plan only allows AWS-managed cache policies and stripping the prefix would let `/engineer/projects.html` and `/projects.html` collide on the shared URI-only cache key.
4. Both sections share the same analytics API backend. A `domain` field in each analytics event distinguishes traffic between the main site and the engineering section.

### Monitoring and alerts
![AWS architecture diagram for monitoring and alerts](docs/assets/readme/monitoring.png)

Sources:
- [`docs/assets/readme/monitoring.svg`](docs/assets/readme/monitoring.svg)
- [`docs/assets/readme/monitoring.png`](docs/assets/readme/monitoring.png)
- [`docs/assets/readme/monitoring.drawio`](docs/assets/readme/monitoring.drawio)

### Admin login flow

```mermaid
sequenceDiagram
  autonumber
  actor User as Visitor browser
  participant AdminPage as Static admin page<br/>www.formoseaniap.com/admin/analytics.html
  participant CF as CloudFront
  participant Cognito as Cognito managed login<br/>auth.formoseaniap.com
  participant API as API Gateway<br/>/analytics-api/admin/*
  participant Lambda as Admin Lambda
  participant DDB as DynamoDB

  User->>CF: GET /admin/analytics.html
  CF-->>User: Static HTML, JS, and analytics config
  User->>AdminPage: Load admin-analytics.js
  AdminPage->>AdminPage: Check stored tokens and config

  alt No valid token in browser
    AdminPage->>AdminPage: Generate PKCE verifier and state
    AdminPage->>Cognito: Redirect to /oauth2/authorize
    Cognito-->>User: Hosted sign-in page
    User->>Cognito: Submit credentials
    Cognito-->>AdminPage: Redirect back with code and state
    AdminPage->>AdminPage: Verify returned state
    AdminPage->>Cognito: POST /oauth2/token with code_verifier
    Cognito-->>AdminPage: Access token and ID token
    AdminPage->>AdminPage: Store tokens and clean URL
  end

  AdminPage->>CF: Call /analytics-api/admin/session with Bearer token
  CF->>API: Forward same-origin admin API request
  API->>API: Validate JWT issuer and audience
  API->>Lambda: Invoke protected admin route
  Lambda->>Lambda: Check analytics-admin Cognito group
  Lambda->>DDB: Read analytics data
  DDB-->>Lambda: Return overview and article metrics
  Lambda-->>API: JSON response
  API-->>CF: Authorized response
  CF-->>AdminPage: Admin analytics payload
  AdminPage-->>User: Render private dashboard
```

- [`docs/assets/readme/admin-login-flow.mmd`](docs/assets/readme/admin-login-flow.mmd)

### Why the podcast page uses CloudFront as a proxy

The podcast feeds are owned by a third party, so the browser cannot rely on upstream CORS headers being present or correct. Instead of trying to change the remote feed provider, the site routes `/podcasts/*` through the same CloudFront distribution. From the browser's point of view the request stays same-origin, which avoids the podcast-page CORS failure.

## Infrastructure Notes

| Component | Current design |
| --- | --- |
| Static frontend | CloudFront reads from a private S3 origin through Origin Access Control. |
| Edge security | AWS WAF sits in front of CloudFront for edge-side filtering and rate limiting. |
| Security headers | CloudFront attaches the AWS-managed `SecurityHeadersPolicy` (HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `X-XSS-Protection`) to static cache behaviors. Managed policies are required here because the CloudFront flat-rate Free plan forbids custom response headers policies. |
| DNS | Cloudflare remains the current authoritative DNS provider. Route 53 is provisioned/planned as the future DNS authority after migration. |
| Podcast feed path | CloudFront routes `/podcasts/*` to the upstream RSS host. |
| Analytics API | CloudFront routes `/analytics-api/*` to a regional API Gateway HTTP API. The shared `redirect_to_canonical` CloudFront Function also synthesises a CORS preflight (204) response at the edge for `OPTIONS /analytics-api/collect`, so the API Gateway origin does not need a dedicated OPTIONS route. |
| Analytics storage | Lambda writes counters and uniqueness state to DynamoDB. |
| Monitoring | CloudWatch dashboard and SNS-backed Lambda alarms are provisioned by Terraform. |
| Custom domains | `www.formoseaniap.com` is the canonical host, with apex redirect support. |
| SEO surface | Every non-article page declares a `rel=canonical` absolute URL and a baseline set of Open Graph + Twitter Card meta tags so link previews on LinkedIn, Slack, Discord, and similar are legible instead of bare URLs. Each page has its own 1200×630 `summary_large_image` card in `site/assets/og/` (`default.png` for the home page, `articles.png`, `projects.png`, `podcasts.png`, `artworks.png`, `about.png`, and `engineering*.png` for the three `/engineer/` pages, which use the same absolute main-site URLs), with an og:title, description and image alt text written for that page; the cards are rendered from HTML templates in `design/share-images/` (see Rendering images below). Article URLs (`/article.html?id=<id>&lang=<lang>` and `/engineer/article.html?...`) get their own link previews without JavaScript: `scripts/build_articles.py` writes a copy of each tree's `article.html` per article and language to `article/<lang>/<id>.html` (gitignored, built in CI) whose `<head>` carries that article's title, excerpt, canonical URL and image, and the viewer-request CloudFront Functions (`redirect_to_canonical` on the default behavior, `engineer-path-rewrite` on `/engineer/*`) serve that copy for the article's URL without changing the URL the reader sees. The rest of the copy is the unchanged template, so the page still renders through `articles.js`. The preview image is the article's `preview_image`, then `cover_image`, then `series_preview_image` — the first PNG, JPEG, GIF or WebP that is at least 200×200 pixels and at most 5 MB — and otherwise the tree's Articles card (`articles.png`, or `engineering-articles.png` under `/engineer/`); images that are not wide enough for X's large card get a `summary` card. A well-formed id with no article gets the 404 page, and a malformed id or `lang` stays on the shared `article.html`. Series URLs (`/articles.html?series=<id>` and `/engineer/articles.html?series=<id>`) work the same way: the build writes three copies of each tree's `articles.html` per series to `series/<variant>/<id>.html` — `all` for a URL without `lang` and `en`/`zh` for `lang=en`/`lang=zh` — whose `<head>` carries the series title, a description (how many articles, then the first article's excerpt) and the series image the list shows for that language, with `?series=<id>` (plus `lang`) as the canonical URL; other parameters such as `category` are ignored, so the list's own "Series home" links preview too. A well-formed series id with no series gets the 404 page. `site/robots.txt` lives at the main-site root; `site/sitemap.xml` and `site-eng/sitemap.xml` are regenerated by `scripts/build_articles.py` on every build and list every published article URL alongside the static pages so crawlers can discover articles without running JavaScript. The admin dashboards are both `noindex, nofollow` and Disallowed in `robots.txt`. |
| Accessibility | Every page has a visually-hidden skip link to `#main-content`, honours `prefers-reduced-motion` globally (including the landing canvas orb drift and parallax), and carries a single `h1` per page. Keyboard focus rings use a subtle accent outline. |
| Browser icons | A minimalist torii-inspired mark ships as `site/favicon.svg` (light theme) and `site/favicon-dark.svg` (dark theme), a multi-resolution `site/favicon.ico` (16/32/48 pixels) for legacy browser fallback, and a 180×180 `site/apple-touch-icon.png` with a cream backdrop for iOS home-screen saves. The engineering section references the same absolute `/favicon.*` URLs, so CloudFront serves them from the main-site bucket through the default cache behavior. Raster variants are regenerated from the SVG by `infra/build/generate_favicons.py` whenever the design changes (developer-side only, not part of CI). |
| Error pages | CloudFront rewrites both 403 and 404 responses from any origin to the branded `site/404.html` page with HTTP status 404 and a 10-second error cache. This covers the S3 `AccessDenied` XML that OAC returns for missing keys, normalising every "not found" to a consistent, styled HTML page. |
| Engineering content path | CloudFront routes `/engineer/*` to a separate S3 origin. Object keys in that bucket keep the `engineer/` prefix so the CloudFront cache key for engineering pages stays distinct from main-site pages that share a filename. |
| Engineering S3 bucket | A separate private S3 bucket holds the engineering section content, accessed through its own Origin Access Control on the same CloudFront distribution. |
| Cost control | The stack uses AWS-managed CloudFront cache policies and keeps flat-rate CloudFront plan handling as a deliberate console-managed step. |
| Shared asset caching | `scripts/fingerprint_assets.py` hashes every shared CSS/JS file under `site/assets/{css,js}/`, emits a content-addressed copy (`components.<hash>.css`), rewrites every HTML reference in both trees to point at the hashed name, and writes `site/assets/asset-manifest.json` so the deploy step can target the hashed files. The production deploy applies `Cache-Control: public, max-age=31536000, immutable` to fingerprinted paths only, so readers can cache them for a year while HTML pages stay on the short default TTL and always pick up the new hashed filenames on every deploy. The non-fingerprinted originals stay uploaded as a safety net. |

## Cost Estimate

This estimate is a rough order-of-magnitude view of the production stack cost as of April 16, 2026. It is meant for planning and discussion, not as a billing guarantee. Exact AWS charges still depend on region, monthly traffic shape, account-level free-tier eligibility, and whether the Route 53 hosted zone is attached to the CloudFront flat-rate plan.

### Fixed baseline

| Item | Assumption | Estimated cost |
| --- | --- | --- |
| Domain registration | Third-party registrar cost for `formoseaniap.com` | about `$15/year` or `$1.25/month` |
| CloudFront flat-rate plan | Free tier with one distribution (serves both the main site and the engineering section via path-based routing) | `$0/month` |
| Route 53 hosted zone | `$0` when attached to the CloudFront plan, otherwise standard Route 53 pricing applies | `$0` or about `$0.50/month` plus DNS queries |
| S3 site storage (main + engineering) | Both site buckets combined are well below the Free plan's included `5 GB` of S3 Standard credits. The engineering section adds a second bucket but no meaningful storage cost at current scale. | effectively `$0/month` at current size |
| Cognito admin login | Admin-only access pattern, expected to stay far below the standard MAU threshold for meaningful cost | effectively `$0/month` at current scale |
| CloudWatch dashboard and alarms | One dashboard and two alarms, which fit comfortably inside small-scale usage | effectively `$0/month` at current scale |
| SNS alarm email delivery | Only sends when alarms trigger | near `$0/month` unless alarms become noisy |

### Variable backend cost

The traffic-sensitive part of the stack is the backend behind CloudFront:

- `API Gateway HTTP API` handles analytics and admin requests.
- `Lambda` runs the collector and admin handlers.
- `DynamoDB` stores counters and uniqueness state.

The analytics collector writes more than one record per tracked view. Each collect request attempts two uniqueness writes and performs two counter updates (one pair for the entity key, one pair for the per-domain `SITE#ALL#<domain>` roll-up). The admin overview derives the combined site-wide totals from the two per-domain rows at query time rather than maintaining a third write-time aggregate.

Using AWS reference pricing as a working estimate:

- `API Gateway HTTP API`: about `$1.00 / 1M requests`
- `Lambda`: about `$0.30-$0.41 / 1M requests` assuming `128 MB` memory and `50-100 ms` average duration
- `DynamoDB on-demand`: about `$5.00 / 1M analytics collect requests` (4 write-capacity units per request at `$1.25 / 1M WCU`)

That gives a rough backend variable cost of about `~$6.3-$6.4 per 1M analytics collect requests`.

### Traffic scenarios

These scenarios assume the Route 53 zone is attached to the CloudFront plan, the CloudFront plan stays on the Free tier, and each analytics page view results in one collect request.

| Scenario | Analytics collect requests / month | Estimated backend usage | Estimated monthly total |
| --- | ---: | ---: | ---: |
| Small | `10,000` | about `$0.06` | about `$1.31/month` |
| Medium | `100,000` | about `$0.63-$0.64` | about `$1.88-$1.89/month` |
| Large | `1,000,000` | about `$6.30-$6.41` | about `$7.55-$7.66/month` |

If the Route 53 hosted zone is not attached to the CloudFront plan, add about `+$0.50/month` plus Route 53 DNS query charges.

### CloudFront plan note

CloudFront flat-rate plans no longer behave like the older pay-as-you-go CDN model:

- The Free plan includes `1M requests/month` and `100 GB/month` data transfer as its published allowance.
- AWS states there are no overage charges when you exceed the allowance.
- If usage stays materially above the allowance for multiple months, AWS may recommend upgrading the plan or may adjust delivery performance instead of billing request overages.

In practice, that means the predictable cost risk at this scale is mostly the regional backend usage, not CloudFront edge overages. If sustained traffic growth pushes the site past the Free plan's intended baseline, the next obvious planning step is to compare whether the `Pro` CloudFront plan at about `$15/month` is justified for performance headroom.

## CI/CD Design

| Workflow | Trigger | Purpose |
| --- | --- | --- |
| [`push-others.yml`](.github/workflows/push-others.yml) | `develop` and work branches | Validate the site, rebuild generated artifacts, and run Terraform validation plus optional plan on infra changes. |
| [`pr-validate.yml`](.github/workflows/pr-validate.yml) | Pull requests into `develop` or `main` | Re-run validation, attach a preview artifact, and optionally deploy a hosted preview after Terraform checks pass. |
| [`push-main.yml`](.github/workflows/push-main.yml) | Push to `main` | Re-run validation, wait at the protected `prod` environment, run production Terraform plan/apply, write runtime config, deploy both `site/` and `site-eng/` to their respective S3 buckets, and invalidate CloudFront. |

```mermaid
flowchart LR
  Dev[Work branch or develop] --> PushOthers[push-others.yml]
  PR[Pull request] --> PRValidate[pr-validate.yml]
  Main[main] --> PushMain[push-main.yml]

  PushOthers --> Validate1[Validate + optional Terraform plan]
  PRValidate --> Validate2[Validate + preview artifact or preview deploy]
  PushMain --> Gate[Protected prod environment]
  Gate --> TFApply[Terraform plan and apply]
  TFApply --> Deploy[Sync site + site-eng to S3]
  Deploy --> Invalidate[CloudFront invalidation]
```

Source: [`docs/assets/readme/cicd-pipeline.mmd`](docs/assets/readme/cicd-pipeline.mmd)

## GitHub Actions OIDC

The pipelines do not store long-lived AWS keys in GitHub. Each job requests a GitHub OIDC token, exchanges it with AWS STS, and receives short-lived credentials for a narrowly scoped IAM role.

```mermaid
flowchart LR
  GHA[GitHub Actions job] --> Token[GitHub OIDC token]
  Token --> STS[AWS STS AssumeRoleWithWebIdentity]
  STS --> PlanRole[Terraform plan role]
  STS --> ApplyRole[Terraform apply role]
  STS --> DeployRole[Production deploy role]
  STS --> PreviewRole[Preview role]

  PlanRole --> ReadOnly[Read-only Terraform plan access]
  ApplyRole --> TFWrite[Production Terraform changes]
  DeployRole --> Ship[Site sync + CloudFront invalidation]
  PreviewRole --> Preview[Preview S3 and optional preview CDN]
```

Source: [`docs/assets/readme/oidc-roles.mmd`](docs/assets/readme/oidc-roles.mmd)

| Role | Used by | Scope |
| --- | --- | --- |
| Terraform plan role | PR validation, branch validation, pre-promotion plan on `main` | Read-only access needed for live-state Terraform plans. |
| Terraform apply role | Protected production stage in `push-main.yml` | Applies Terraform against the production state. |
| Production deploy role | Protected production stage in `push-main.yml` | Syncs the built site to S3 and invalidates CloudFront. |
| Preview role | Optional preview stage in `pr-validate.yml` | Deploys PR previews when preview infrastructure is configured. |

## Repository Map

| Path | Purpose |
| --- | --- |
| `site/` | Static pages, assets, and generated runtime data for the main site. Canonical source of truth for the CSS and JS shared with `site-eng/`. |
| `site-eng/` | Static pages, assets, and generated runtime data for the engineering section at `/engineer/`. Shared CSS and JS are regenerated from `site/` by `scripts/sync_shared_assets.py` and are not tracked in git; `analytics.js` is the one shared-named file that deliberately stays tracked because it differs by a per-domain allow-list. |
| `content/` | Markdown articles and site metadata. |
| `design/` | HTML/CSS templates for images drawn for articles (summary cards, diagrams), rendered to PNG by `scripts/render_article_images.py`, and for the link-preview cards in `site/assets/og/`, rendered by `scripts/render_share_images.py`. Not deployed. |
| `scripts/` | Build, validation, migration, and local utility scripts. |
| `analytics_backend/` | Lambda handler code for analytics collection and admin reads. |
| `infra/` | Terraform for AWS hosting, analytics backend, auth, and domain resources. |
| `.github/` | Shared GitHub Actions and workflow definitions. |
| `docs/` | Operational notes, examples, and backlog/inbox planning files. |

## Local Development

### Prerequisites

- Python 3.14+ (standard library only — no pip dependencies needed for the build, audit, and preview scripts).
- Terraform 1.10+ if you intend to run Terraform locally.
- Google Chrome or Chromium only to re-render article images and link-preview cards.

### Running the preview

Run the site preview and the podcast proxy in separate terminals when working locally. The site preview serves `site/` as the web root, routes `/engineer/*` to `site-eng/`, and regenerates the shared `site-eng/` CSS and JS from `site/` on startup so a fresh clone has no missing files. The podcast proxy keeps the podcast page working locally without depending on production routing.

```bash
python3 scripts/site_preview.py
python3 scripts/podcast_proxy.py
```

Article pages need the generated article data, so run `python3 scripts/build_articles.py` before the first preview. Like CloudFront, the preview serves `article.html?id=<id>&lang=<lang>` from the article's pre-rendered copy and `articles.html?series=<id>` from the series' copy; if the template (`article.html` or `articles.html`) has changed since the last build, it serves the template instead and logs a reminder to rebuild.

### Rendering images

Summary cards and diagrams inside articles are drawn as HTML/CSS under `design/article-images/`, one folder per article, and rendered with headless Chrome into `name@2x.png` files next to the article's markdown. The rendered PNGs are committed with the article; CI does not run Chrome, and a unit test fails if a template's image is missing. The build shows an `@2x` image at half its pixel size, so it stays sharp on high-density screens. Conventions are in `design/article-images/README.md`.

```bash
python3 scripts/render_article_images.py
```

The link-preview cards in `site/assets/og/` work the same way: one 600×315 template per card under `design/share-images/`, rendered at 2x to 1200×630 PNG files that are committed. A unit test fails if a card is missing or a page's `og:image` names a card that does not exist. Conventions are in `design/share-images/README.md`.

```bash
python3 scripts/render_share_images.py
```

## Design Direction

This platform is intended to evolve toward a calmer and more opinionated visual identity, with design choices that reflect both engineering rigor and personal taste rather than a generic portfolio template.

### Style direction

Reference inspiration:

- [p5aholic.me](https://p5aholic.me/)
- [shoya-kajita.com](https://shoya-kajita.com/)
- [edwinle.com](https://edwinle.com/)

Design goals:

- Japanese-style minimalism
- Strong typography and whitespace
- Subtle animation and a calm visual tone
- Clear content hierarchy

### Development principles

- Keep it simple first, then iterate.
- Prefer maintainability over premature complexity.
- Build for long-term clarity and extensibility.
- Let the platform reflect both engineering rigor and personal style.

## Further Reading

- [infra/README.md](infra/README.md)
- [docs/aws-oidc-github-actions.md](docs/aws-oidc-github-actions.md)
- [docs/github-branching.md](docs/github-branching.md)
