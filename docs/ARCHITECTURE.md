# Architecture note

## Goal and framing

Ship the strongest **working, deployed** slice of a Google-Docs-like editor in ~4 hours. I optimized for: a coherent editing flow, correct access control, and a build reviewers can test without setup. That meant deliberately cutting real-time co-editing and real auth.

## Shape of the system

```
Browser (vanilla JS + Quill)  ──fetch JSON / multipart──▶  FastAPI  ──SQLAlchemy──▶  SQLite (local) / Postgres (prod)
        ▲                                                     │
        └──────────── static files served by the same app ◀───┘
```

One deployable service: FastAPI serves both `/api/*` and the static frontend. This means no CORS, one URL and one free Render service.

### Data model

| Table | Key fields | Notes |
|---|---|---|
| `users` | id, email, name | Seeded demo users |
| `documents` | id, title, content_html, **version**, owner_id, timestamps | `version` increments on every save |
| `document_shares` | document_id, user_id, role (`viewer`/`editor`) | Unique per (doc, user); re-sharing updates the role |

**Content format: sanitized HTML.** Quill produces it, it round-trips cleanly, imported files (Markdown → HTML, `.docx` → HTML via mammoth) land in the same format, and it converts easily to Markdown for export. I considered storing Quill Deltas (lossless for Quill) but rejected that: it couples storage to one editor library and makes imports and exports harder.

### Access control

All checks happen server-side in one place (`_load_doc` + `_require_edit` / `_require_owner`):

| Action | Owner | Editor | Viewer | No access |
|---|---|---|---|---|
| Read / export | ✅ | ✅ | ✅ | 404 |
| Edit / import into | ✅ | ✅ | 403 | 404 |
| Share / unshare / delete | ✅ | 403 | 403 | 404 |

Users without access get **404, not 403**, so the API doesn't reveal that a document exists.

### Saving and concurrency

- The client autosaves 800 ms after the last keystroke. It sends `base_version` with every save.
- If someone else saved in the meantime, the server returns **409** and the UI shows a "Reload latest" banner. It never silently overwrites another person's work.
- An open document polls every 4 s. When it has no unsaved local edits, it picks up collaborators' changes. This gives "near-live" updates without the cost of WebSockets/CRDTs.

### Security and validation

- **Every HTML write is sanitized** (bleach allowlist; `<script>/<style>/<iframe>` blocks are removed entirely; only `http`, `https` and `mailto` links are allowed). This covers editor saves *and* imported files.
- Uploads: extension allowlist (`.txt`, `.md`, `.docx`), 2 MB limit (checked on both client and server), UTF-8 check for text files, and friendly errors for corrupt `.docx` files.
- Pydantic validates titles (whitespace normalized, non-empty, ≤200 chars) and content size (≤1 MB).
- Auth tokens are HMAC-signed with `SECRET_KEY`, so a client can't impersonate another user by changing an ID.

## Key decisions and tradeoffs

| Decision | Why | Cost |
|---|---|---|
| FastAPI + vanilla JS, no frontend build | Fastest path to a reliable deploy; small surface to debug under time pressure | Less component structure than React; fine at this size |
| Quill **1.3.7**, vendored (not CDN) | Clean semantic HTML (`<ul>`/`<ol>`), stable API. Vendoring removes a runtime dependency on a third-party CDN | Older major version. Quill 2's `getSemanticHTML()` had whitespace issues, so I avoided it |
| Mocked auth (pick a seeded user) | The brief allows it; lets reviewers test sharing in seconds | Not production auth (see next steps) |
| Version check + polling instead of CRDT/OT | Prevents data loss with ~20 lines of code | Two people typing at the same moment: the second gets a conflict instead of a merge |
| SQLite locally, Postgres in prod via `DATABASE_URL` | Zero-setup local run; durable free hosting | `create_all` instead of migrations |

## What I deliberately cut

- Real-time co-editing (cursors, merging): highest complexity, lowest marginal value for a first slice.
- Real authentication, invitations by email to non-users, link sharing.
- Version history, comments, suggestion mode.
- `.docx` tables and images (mammoth output is sanitized down to text, headings, lists and emphasis). `.pdf` import.
- DB migrations (Alembic), rate limiting, pagination of the document list.

## What I'd build next (2–4 hours)

1. **Version history**: snapshot on save (throttled) and a restore UI. This builds on the existing `version` column.
2. **Real auth** (magic link or OAuth) and share-by-email invites for users who aren't registered yet.
3. **Live collaboration** with Yjs over WebSockets, replacing polling and the 409 flow with real merges.
4. Alembic migrations and a Playwright run in CI on every push.
