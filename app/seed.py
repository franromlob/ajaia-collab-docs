"""Seed demo users (and one welcome document) on first start."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Document, DocumentShare, User

SEED_USERS = [
    ("alice@ajaia.test", "Alice Martin"),
    ("bob@ajaia.test", "Bob Chen"),
    ("carol@ajaia.test", "Carol Diaz"),
]

WELCOME_HTML = (
    "<h1>Welcome to Ajaia Docs</h1>"
    "<p>This document is owned by <strong>Alice</strong> and shared with "
    "<em>Bob</em> as an <u>editor</u>. Sign in as Bob to see it under "
    "<strong>Shared with me</strong>.</p>"
    "<h2>Try it</h2>"
    "<ul><li>Format text with the toolbar</li>"
    "<li>Import a .txt, .md or .docx file</li>"
    "<li>Share a document with Carol as a viewer</li></ul>"
)


def seed(db: Session) -> None:
    if db.scalar(select(User.id).limit(1)) is not None:
        return
    users = [User(email=e, name=n) for e, n in SEED_USERS]
    db.add_all(users)
    db.flush()
    alice, bob, _ = users
    welcome = Document(title="Welcome to Ajaia Docs", content_html=WELCOME_HTML, owner_id=alice.id)
    db.add(welcome)
    db.flush()
    db.add(DocumentShare(document_id=welcome.id, user_id=bob.id, role="editor"))
    db.commit()
