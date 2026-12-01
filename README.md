# Ajaia Docs — lightweight collaborative document editor

A small full stack document editor inspired by Google Docs: create, rename, edit and autosave rich-text documents, import files, and share documents with other users as **editor** or **viewer**.

- **Live app:** `<LIVE_URL>`
- **Walkthrough video:** see `VIDEO_URL.txt`
- **Stack:** FastAPI · SQLAlchemy · SQLite (local) / Postgres (prod) · Quill 1.3.7 · vanilla JS (no build step)

## Demo accounts (no passwords)

Auth is mocked on purpose: pick a seeded user on the sign-in screen.

| User | Email | Seeded state |
|---|---|---|
| Alice Martin | `alice@ajaia.test` | Owns "Welcome to Ajaia Docs" |
| Bob Chen | `bob@ajaia.test` | Has **edit** access to the welcome doc |
| Carol Diaz | `carol@ajaia.test` | Nothing shared yet — use her to test new shares |

**To test sharing:** open the app as Alice in one browser and as Bob or Carol in another (or in a private window). Share a doc from Alice → it shows up under **Shared with me** for the other user within a few seconds.

## Features

| Area | What works |
|---|---|
| Documents | Create, rename (inline title), edit, autosave (debounced), reopen, delete (owner only) |
| Formatting | Bold, italic, underline, strikethrough, H1–H3, bulleted & numbered lists, indent, quote, links |
| File upload | **Import as new doc** or **Import into current doc** (appends). Supported: `.txt`, `.md`, `.docx`, max 2 MB. Other types are rejected with a clear message |
| Sharing | Owner shares by user with **Can edit** / **Can view**, changes role, revokes access. Sidebar separates **My documents** from **Shared with me** |
| Persistence | Documents, titles, formatting (sanitized HTML) and shares in a relational DB |
| Collaboration safety | Optimistic concurrency (`version`): a stale save gets `409` and a "Reload latest" banner instead of silently overwriting. Open docs poll every 4 s to pick up collaborators' changes |
| Stretch | Export to Markdown |

Sample files to try the import flow are in [`samples/`](samples/).

## Run locally

Requires Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
# open http://localhost:8000
```

The SQLite database is created in `data/app.db` and seeded on first start. Delete that file to reset the demo.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///data/app.db` | Any Postgres URL (`postgres://…` / `postgresql://…`) works too |
| `SECRET_KEY` | `dev-secret-change-me` | Signs auth tokens. **Set it in production** |

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q                                   # 9 API tests
# optional browser smoke test (needs a running server on a fresh DB):
playwright install chromium
python scripts/e2e_smoke.py http://localhost:8000
```

The API tests cover the riskiest logic: auth required, create/rename/edit/reopen with formatting preserved, the full sharing permission matrix (owner / editor / viewer / no access → 404), revoking access, stale-save conflicts, HTML sanitization (XSS), and `.md` / `.docx` / `.txt` import. The Playwright script drives the real UI end to end (format, reload, share, import, viewer read-only, a collaborator's edit appearing for the owner) and produces the screenshots in `docs/screenshots/`.

## Deploy (Render, free)

1. Push this repo to GitHub.
2. Create a free Postgres database (e.g. [Neon](https://neon.tech)) and copy its connection string.
3. On Render: **New → Blueprint** → select the repo (uses `render.yaml`) and paste the connection string as `DATABASE_URL`.
4. Open the service URL. Health check: `/api/health`.

Note: Render's free tier sleeps after inactivity, so the first request can take ~30–50 s.

## Project layout

```
app/
  main.py      # API routes, permission checks, static hosting
  models.py    # User, Document, DocumentShare
  schemas.py   # Pydantic request/response models + validation
  auth.py      # mocked sign-in, HMAC-signed bearer tokens
  content.py   # HTML sanitization, file import (.txt/.md/.docx), Markdown export
  seed.py      # demo users + welcome doc
  db.py        # engine/session, SQLite ↔ Postgres
static/        # index.html, app.js, styles.css, vendored Quill
tests/         # pytest API tests
scripts/       # Playwright end-to-end smoke test
samples/       # files to try the import feature
docs/          # architecture note, AI workflow note, screenshots
```

## Known limitations

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#what-i-deliberately-cut) for the full list: no real-time co-editing (last-write protected by a version check rather than merged), mocked auth, `.docx` tables and images are not imported, no version history.
