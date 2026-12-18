# Repository Instructions

## Project Context

This is the owner's personal platform: the live site at https://www.formoseaniap.com/ (articles, projects, podcasts, artworks, about) plus a professional engineering portfolio at `/engineer/` under the same domain. Use this section as standing context instead of asking the user to re-explain the project; read the root `README.md` for full architecture, cost, and CI/CD detail.

- **Stack:** static HTML/CSS/JS with no frontend framework or bundler, built by standard-library Python 3.14+ scripts; AWS infrastructure in Terraform 1.10+ under `infra/`.
- **AWS hosting (`ap-northeast-1`):** private S3 buckets for `site/` and `site-eng/` behind a single CloudFront distribution (path-based routing sends `/engineer/*` to the engineering bucket), AWS WAF, CloudFront Functions, a Cognito-protected admin analytics page, and an analytics backend of API Gateway HTTP API + Lambda (`analytics_backend/`) + DynamoDB, with CloudWatch and SNS alarms. CloudFront is on the flat-rate Free plan, so only AWS-managed cache and response-header policies are allowed and distribution slots are scarce. Cloudflare is still the live DNS; Route 53 is the planned future DNS.
- **Source and CI/CD:** code lives on GitHub (`FormoSeanIap/formoseaniap-platform`). GitHub Actions authenticates to AWS through OIDC role assumption, with no long-lived keys. `push-others.yml` validates work branches and `develop`, `pr-validate.yml` validates PRs into `develop` or `main` (optional preview deploy), and `push-main.yml` waits at the protected `prod` environment, then runs Terraform plan/apply, syncs both sites to S3, and invalidates CloudFront. Shared steps live in `.github/actions/`.
- **Branching:** branch `feature/*`, `fix/*`, `chore/*`, or `docs/*` from `develop` and squash-merge back through a PR; release with a `develop` → `main` PR (merge commit). `hotfix/*` branches come from `main` and are back-merged into `develop`. Details: `docs/github-branching.md`.

### Repository Map

- `site/`: main site pages and assets; the canonical source of the CSS/JS shared with `site-eng/`.
- `site-eng/`: engineering section at `/engineer/`; shared CSS/JS is regenerated from `site/` and not tracked in git.
- `content/articles/**`: Markdown articles (`en.md` / `zh.md`), built into JSON, RSS, and sitemaps under `site/data/` and `site-eng/data/`. Article schema: `content/articles/README.md`.
- `analytics_backend/`: Lambda handlers for analytics collection and admin reads.
- `infra/`: Terraform for hosting, analytics backend, auth, and domain resources (see `infra/README.md`).
- `scripts/`: build, validation, preview, and migration utilities. `tests/`: `unittest` suite.
- `docs/`: operational notes, `backlog.md`, `inbox.md`, and the AWS OIDC policy examples under `docs/examples/`.
- `.codex/skills/`: repo-local skills (`static-site-ui-review`, `terraform-hygiene`). Agents that do not load them automatically should read the matching `SKILL.md` when a task touches the frontend or Terraform.

### Common Commands

```bash
python3 -m unittest discover -s tests -p 'test_*.py'   # test suite (CI installs boto3 first)
python3 scripts/sync_shared_assets.py && python3 scripts/build_articles.py   # regenerate artifacts; CI fails if generated output is not committed
python3 scripts/site_preview.py    # local preview of site/ with /engineer/ routed to site-eng/
python3 scripts/podcast_proxy.py   # local podcast feed proxy, run in a second terminal
python3 scripts/terraform_validate_strict.py   # required after any Terraform edit
```

## Working Rules

- Treat this repository's root directory as the default permission boundary for this repo. Do not read, write, search, or run commands outside this repository unless the user explicitly asks for it.
- After any code change, review the root `README.md`.
- Update `README.md` if the change affects setup, usage, commands, configuration, behavior, dependencies, or project structure.
- If no `README.md` update is needed, say that explicitly in the final response.
- Only update `content/articles/README.md` when the article-writing workflow or article structure changes.

## Terraform Hygiene

- For changes under `infra/**` or `.terraform.lock.hcl`, verify touched Terraform resources, arguments, and blocks against current provider or module documentation before editing.
- Prefer Terraform MCP for current provider or module docs; if the docs are ambiguous, inspect the initialized provider schema locally before changing Terraform syntax.
- After Terraform edits, run `python3 scripts/terraform_validate_strict.py`.
- Treat Terraform deprecation warnings as blocking. Do not leave deprecated settings in the repo even if plain `terraform validate` still exits successfully.

## AWS OIDC Policy Review

- When Terraform-managed AWS resources change, review whether these GitHub Actions OIDC permission policy examples still match the Terraform surface:
  - `docs/examples/aws-oidc-policy-terraform-plan.json`
  - `docs/examples/aws-oidc-policy-terraform-apply-prod.json`
- Default expectation:
  - `aws-oidc-policy-terraform-plan.json` needs read/list/describe access for every Terraform-managed AWS service refreshed during `terraform plan`
  - `aws-oidc-policy-terraform-apply-prod.json` needs create/update/delete/read access for every Terraform-managed AWS service managed during production apply
- Do not update `docs/examples/aws-oidc-policy-deploy-prod.json` unless the production deploy workflow changes what it does after Terraform, such as deploying to different buckets, invalidating different distributions, or calling additional AWS APIs.
- When changing GitHub Actions workflow triggers, environments, or role-assumption contexts, also review the matching OIDC trust policy examples under `docs/examples/`.

## Todo Capture

- Use `docs/inbox.md` for quick idea capture when the user explicitly asks to add a todo.
- Use `docs/backlog.md` for curated and actionable follow-up work.
- Default behavior:
  - If the user gives a rough idea only, add it to `docs/inbox.md`.
  - If the user gives enough detail to make the item actionable, or asks to organize/prioritize it, add or promote it to `docs/backlog.md`.
- Keep backlog entries concise and implementation-oriented: include a short summary, rough scope, and a practical definition of done.
- When completed work clearly satisfies an existing backlog item, update or remove the stale backlog entry instead of leaving it open.
- Do not put future todos in `README.md` unless the user explicitly wants public roadmap-style documentation there.

## Git Commit Rules

- Only create commits when explicitly asked.
- Keep each commit focused on one logical change.
- Do not mix unrelated modified files or hunks into the same commit.
- Before committing, review the staged diff and make sure only the intended changes are included.
- Run the smallest relevant verification for the staged changes before committing; if verification is not possible, say that explicitly.
- Use a concise commit message in `type(scope): summary` format when it fits the change; otherwise use a short imperative summary.
- Update `README.md` before committing when the staged changes affect setup, usage, commands, configuration, behavior, dependencies, or project structure.
- Do not amend existing commits unless explicitly requested.
