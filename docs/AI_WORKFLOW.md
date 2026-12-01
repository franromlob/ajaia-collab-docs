# AI workflow note

## Tools used

- **Claude (Anthropic) as an agentic coding assistant**, running in the Claude in Chrome side panel with a sandboxed Linux workspace. I used it to read the brief, propose a scoped plan, generate code, run tests and drive a headless browser.
- **pytest + Playwright**, run by the agent, as the verification loop. Every claim of "it works" had to come from a passing test or a screenshot.

## How I worked with it

1. **Scoping first.** I had the assistant turn the brief into a feature/priority table and a time plan *before* any code was written. I picked the stack: Python/FastAPI, because it's my strongest backend, and a no-build frontend to reduce deployment risk.
2. **Decomposition.** I worked in vertical slices: data model + API + tests first, then the UI, then docs and deploy. This way each slice could be verified independently.
3. **Tests as the contract.** The permission matrix, conflict handling, sanitization and imports were written as API tests early. Code was only "done" when they passed.
4. **Real-browser verification.** A Playwright script drives the actual UI as two users (Alice and Bob) and saves screenshots. That's how I checked UX and not just the API.

## Where AI materially sped me up

- Boilerplate-heavy parts: SQLAlchemy models, Pydantic schemas, CRUD routes, CSS layout, the share dialog.
- The test suite and the Playwright script. Writing a two-user end-to-end flow by hand would have taken a large part of the timebox.
- The documentation skeletons (README, this note, the architecture note), which I then edited.

## What I changed or rejected

| AI output / first idea | Problem found | What I did |
|---|---|---|
| Load Quill from a CDN | The CDN was unreachable in the build sandbox, which is a reminder that prod also shouldn't depend on it | **Vendored** Quill into `static/vendor` |
| Quill 2 + `getSemanticHTML()` | Known whitespace (`&nbsp;`) issues in stored HTML | Used Quill **1.3.7**, which produces clean `<ul>`/`<ol>` HTML |
| Default Quill clipboard when reloading saved HTML | The browser test screenshot showed an **extra blank line** inserted before lists after reload | Set `clipboard.matchVisual: false` and re-verified via screenshot and stored HTML |
| Sort shares by `created_at` | Test failed: naive (SQLite) vs aware datetimes in the same session | Sort by primary key, which is deterministic and timezone-free |
| `bleach.clean(strip=True)` alone | It strips `<script>` tags but **keeps their text** (`alert(1)` would remain) | Remove dangerous blocks entirely before cleaning. Covered by a test |
| `JOIN … DISTINCT` to list owned + shared docs | DISTINCT over a large text column is wasteful on Postgres | Replaced with an `id IN (subquery)` |
| Client helper declared after first use | Runtime `TypeError` on boot (hoisting) | Restructured into a plain object defined first |
| "Real-time collaboration" via WebSockets | Too much risk for the timebox | Rejected: **optimistic versioning (409) + 4 s polling** instead. Documented as a tradeoff |

## How I verified correctness, UX and reliability

- **9 API tests** (`pytest -q`): auth, CRUD + formatting round-trip, full share/permission matrix including revocation, 409 conflicts, XSS sanitization, `.md` / `.docx` / `.txt` import, Markdown export.
- **Playwright end-to-end run** (`scripts/e2e_smoke.py`): formatting via the toolbar and keyboard shortcuts, reload persistence (asserting `<h1>/<strong>/<em>/<u>/<ul>/<ol>` survive), sharing, importing a Markdown file, the viewer's read-only state, and a collaborator's edit appearing for the owner. Zero console errors.
- **Manual review of screenshots** (`docs/screenshots/`) for layout and clarity of the owned / shared / role states.
- I read every generated file before accepting it, especially the permission checks in `app/main.py`, which are the highest-risk logic.
