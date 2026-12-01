"""API tests covering the riskiest logic: access control, sharing, concurrency,
sanitization and file import. Each test runs against a fresh SQLite database."""
import io
import os
import tempfile

import pytest

# Point the app at a throwaway database *before* importing it.
_tmp = tempfile.mkdtemp()
# Set TEST_DATABASE_URL to run the same suite against Postgres.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    with TestClient(app) as c:  # lifespan creates tables + seeds demo users
        yield c


def login(client, email):
    r = client.post("/api/auth/login", json={"email": email})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_requires_auth(client):
    assert client.get("/api/documents").status_code == 401
    bad = {"Authorization": "Bearer 1.forged-signature"}
    assert client.get("/api/documents", headers=bad).status_code == 401


def test_create_rename_edit_and_reopen(client):
    alice = login(client, "alice@ajaia.test")
    doc = client.post("/api/documents", json={"title": "  Q3   plan "}, headers=alice).json()
    assert doc["title"] == "Q3 plan" and doc["role"] == "owner"

    r = client.patch(f"/api/documents/{doc['id']}", headers=alice, json={
        "title": "Q3 roadmap",
        "content_html": "<h1>Goals</h1><p><strong>Ship</strong> <em>v1</em> <u>now</u></p>"
                        "<ul><li>one</li></ul><ol><li>two</li></ol>",
        "base_version": doc["version"],
    })
    assert r.status_code == 200

    reopened = client.get(f"/api/documents/{doc['id']}", headers=alice).json()
    assert reopened["title"] == "Q3 roadmap"
    for tag in ("<h1>", "<strong>", "<em>", "<u>", "<ul>", "<ol>"):
        assert tag in reopened["content_html"]


def test_sharing_flow_and_permissions(client):
    alice = login(client, "alice@ajaia.test")
    bob = login(client, "bob@ajaia.test")
    carol = login(client, "carol@ajaia.test")
    doc = client.post("/api/documents", json={"title": "Private"}, headers=alice).json()
    url = f"/api/documents/{doc['id']}"

    # Not shared yet: Bob cannot even see that it exists.
    assert client.get(url, headers=bob).status_code == 404

    # Alice shares with Bob (viewer) and Carol (editor).
    assert client.post(f"{url}/shares", headers=alice,
                       json={"email": "bob@ajaia.test", "role": "viewer"}).status_code == 200
    client.post(f"{url}/shares", headers=alice, json={"email": "carol@ajaia.test", "role": "editor"})

    bob_list = client.get("/api/documents", headers=bob).json()
    assert doc["id"] in [d["id"] for d in bob_list["shared"]]
    assert doc["id"] not in [d["id"] for d in bob_list["owned"]]

    # Viewer can read but not write; editor can write; neither can re-share or delete.
    assert client.get(url, headers=bob).json()["role"] == "viewer"
    assert client.patch(url, headers=bob, json={"content_html": "<p>x</p>"}).status_code == 403
    assert client.patch(url, headers=carol, json={"content_html": "<p>by carol</p>"}).status_code == 200
    assert client.post(f"{url}/shares", headers=carol,
                       json={"email": "bob@ajaia.test", "role": "editor"}).status_code == 403
    assert client.delete(url, headers=carol).status_code == 403

    # Revoking access removes the document from Bob's view.
    bob_id = client.get("/api/me", headers=bob).json()["id"]
    assert client.delete(f"{url}/shares/{bob_id}", headers=alice).status_code == 200
    assert client.get(url, headers=bob).status_code == 404


def test_stale_save_is_rejected_with_conflict(client):
    alice = login(client, "alice@ajaia.test")
    doc = client.post("/api/documents", json={}, headers=alice).json()
    url = f"/api/documents/{doc['id']}"
    first = client.patch(url, headers=alice, json={"content_html": "<p>a</p>", "base_version": doc["version"]})
    assert first.status_code == 200
    stale = client.patch(url, headers=alice, json={"content_html": "<p>b</p>", "base_version": doc["version"]})
    assert stale.status_code == 409


def test_html_is_sanitized(client):
    alice = login(client, "alice@ajaia.test")
    doc = client.post("/api/documents", headers=alice, json={
        "content_html": '<p onclick="x()">hi<script>alert(1)</script></p><a href="javascript:x()">l</a>',
    }).json()
    html = doc["content_html"]
    assert "script" not in html and "alert" not in html
    assert "onclick" not in html and "javascript:" not in html


def test_import_markdown_and_reject_unsupported(client):
    alice = login(client, "alice@ajaia.test")
    md = b"# Notes\n\nSome **bold** text\n\n- a\n- b\n"
    r = client.post("/api/documents/import", headers=alice,
                    files={"file": ("meeting-notes.md", io.BytesIO(md), "text/markdown")})
    assert r.status_code == 201
    body = r.json()
    assert body["title"] == "meeting-notes"
    assert "<h1>Notes</h1>" in body["content_html"] and "<strong>bold</strong>" in body["content_html"]

    bad = client.post("/api/documents/import", headers=alice,
                      files={"file": ("photo.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert bad.status_code == 400 and "Unsupported" in bad.json()["detail"]


def test_import_docx_keeps_structure(client):
    docx = pytest.importorskip("docx")  # python-docx is a dev-only dependency
    d = docx.Document()
    d.add_heading("Kickoff", level=1)
    p = d.add_paragraph("Agenda is ")
    p.add_run("final").bold = True
    d.add_paragraph("Item one", style="List Bullet")
    buf = io.BytesIO()
    d.save(buf)
    alice = login(client, "alice@ajaia.test")
    r = client.post("/api/documents/import", headers=alice,
                    files={"file": ("kickoff.docx", io.BytesIO(buf.getvalue()),
                                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert r.status_code == 201, r.text
    html = r.json()["content_html"]
    assert "<h1>Kickoff</h1>" in html and "<strong>final</strong>" in html and "<li>Item one</li>" in html


def test_import_into_existing_document_appends(client):
    alice = login(client, "alice@ajaia.test")
    doc = client.post("/api/documents", json={"content_html": "<p>first</p>"}, headers=alice).json()
    r = client.post(f"/api/documents/{doc['id']}/import", headers=alice,
                    files={"file": ("more.txt", io.BytesIO(b"second line"), "text/plain")})
    assert r.status_code == 200
    assert r.json()["content_html"] == "<p>first</p><p>second line</p>"


def test_export_markdown(client):
    alice = login(client, "alice@ajaia.test")
    doc = client.post("/api/documents", headers=alice,
                      json={"title": "Export me", "content_html": "<h2>Hi</h2><ul><li>x</li></ul>"}).json()
    r = client.get(f"/api/documents/{doc['id']}/export.md", headers=alice)
    assert r.status_code == 200
    assert "## Hi" in r.text and "- x" in r.text
