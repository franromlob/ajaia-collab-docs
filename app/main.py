import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Response, UploadFile, status
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from . import schemas
from .auth import current_user, issue_token
from .content import (
    MAX_UPLOAD_BYTES,
    ImportErrorForUser,
    file_to_html,
    html_to_markdown,
    sanitize_html,
)
from .db import Base, SessionLocal, engine, get_db
from .models import Document, DocumentShare, User, utcnow
from .seed import seed

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(title="Ajaia Docs", version="1.0.0", lifespan=lifespan)


# ---------------------------------------------------------------- helpers

def _role_for(doc: Document, user: User) -> str | None:
    if doc.owner_id == user.id:
        return "owner"
    for share in doc.shares:
        if share.user_id == user.id:
            return share.role
    return None


def _load_doc(db: Session, doc_id: int, user: User) -> tuple[Document, str]:
    """Return the document and the caller's role. 404 if the caller has no access,
    so we never reveal that a document exists to someone it isn't shared with."""
    doc = db.scalar(
        select(Document)
        .where(Document.id == doc_id)
        .options(selectinload(Document.shares).selectinload(DocumentShare.user),
                 selectinload(Document.owner))
    )
    role = _role_for(doc, user) if doc else None
    if doc is None or role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc, role


def _require_edit(role: str) -> None:
    if role not in ("owner", "editor"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You have view-only access")


def _require_owner(role: str) -> None:
    if role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can do this")


def _summary(doc: Document, role: str) -> schemas.DocumentSummary:
    return schemas.DocumentSummary(
        id=doc.id, title=doc.title, owner=schemas.UserOut.model_validate(doc.owner),
        role=role, updated_at=doc.updated_at,
    )


def _full(doc: Document, role: str) -> schemas.DocumentOut:
    shares = [
        schemas.ShareOut(user=schemas.UserOut.model_validate(s.user), role=s.role,
                         created_at=s.created_at)
        for s in sorted(doc.shares, key=lambda s: s.id)
    ] if role == "owner" else []
    return schemas.DocumentOut(
        **_summary(doc, role).model_dump(),
        content_html=doc.content_html, version=doc.version, shares=shares,
    )


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "File is too large (max 2 MB).")
    return data


# ---------------------------------------------------------------- auth & users

@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/auth/login", response_model=schemas.LoginOut)
def login(body: schemas.LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown user. Use one of the demo accounts.")
    return schemas.LoginOut(token=issue_token(user.id), user=schemas.UserOut.model_validate(user))


@app.get("/api/users/demo", response_model=list[schemas.UserOut])
def demo_users(db: Session = Depends(get_db)):
    """Public list of seeded accounts so reviewers can pick one on the sign-in screen."""
    return db.scalars(select(User).order_by(User.id)).all()


@app.get("/api/me", response_model=schemas.UserOut)
def me(user: User = Depends(current_user)):
    return user


@app.get("/api/users", response_model=list[schemas.UserOut])
def list_users(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Directory used by the share dialog (everyone except the caller)."""
    return db.scalars(select(User).where(User.id != user.id).order_by(User.name)).all()


# ---------------------------------------------------------------- documents

@app.get("/api/documents", response_model=schemas.DocumentList)
def list_documents(user: User = Depends(current_user), db: Session = Depends(get_db)):
    shared_ids = select(DocumentShare.document_id).where(DocumentShare.user_id == user.id)
    docs = db.scalars(
        select(Document)
        .where(or_(Document.owner_id == user.id, Document.id.in_(shared_ids)))
        .options(selectinload(Document.shares), selectinload(Document.owner))
        .order_by(Document.updated_at.desc())
    ).all()
    owned, shared = [], []
    for doc in docs:
        role = _role_for(doc, user)
        (owned if role == "owner" else shared).append(_summary(doc, role))
    return schemas.DocumentList(owned=owned, shared=shared)


@app.post("/api/documents", response_model=schemas.DocumentOut, status_code=201)
def create_document(body: schemas.DocumentCreate, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    doc = Document(title=body.title, content_html=sanitize_html(body.content_html), owner_id=user.id)
    db.add(doc)
    db.commit()
    doc, role = _load_doc(db, doc.id, user)
    return _full(doc, role)


@app.get("/api/documents/{doc_id}", response_model=schemas.DocumentOut)
def get_document(doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc, role = _load_doc(db, doc_id, user)
    return _full(doc, role)


@app.patch("/api/documents/{doc_id}", response_model=schemas.DocumentOut)
def update_document(doc_id: int, body: schemas.DocumentUpdate, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    doc, role = _load_doc(db, doc_id, user)
    _require_edit(role)
    if body.title is None and body.content_html is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to update")
    # Optimistic concurrency: refuse to overwrite changes the client hasn't seen.
    if body.base_version is not None and body.base_version != doc.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This document was changed elsewhere (now version {doc.version}). Reload to get the latest.",
        )
    if body.title is not None:
        doc.title = body.title
    if body.content_html is not None:
        doc.content_html = sanitize_html(body.content_html)
    doc.version += 1
    doc.updated_at = utcnow()
    db.commit()
    return _full(doc, role)


@app.delete("/api/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc, role = _load_doc(db, doc_id, user)
    _require_owner(role)
    db.delete(doc)
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- file import / export

@app.post("/api/documents/import", response_model=schemas.DocumentOut, status_code=201)
async def import_as_new_document(file: UploadFile = File(...), user: User = Depends(current_user),
                                 db: Session = Depends(get_db)):
    data = await _read_upload(file)
    try:
        title, content = file_to_html(file.filename, data)
    except ImportErrorForUser as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    doc = Document(title=title, content_html=content, owner_id=user.id)
    db.add(doc)
    db.commit()
    doc, role = _load_doc(db, doc.id, user)
    return _full(doc, role)


@app.post("/api/documents/{doc_id}/import", response_model=schemas.DocumentOut)
async def import_into_document(doc_id: int, file: UploadFile = File(...),
                               user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Append the content of an uploaded file to the end of an existing document."""
    doc, role = _load_doc(db, doc_id, user)
    _require_edit(role)
    data = await _read_upload(file)
    try:
        _, content = file_to_html(file.filename, data)
    except ImportErrorForUser as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    doc.content_html = sanitize_html(doc.content_html + content)
    doc.version += 1
    doc.updated_at = utcnow()
    db.commit()
    return _full(doc, role)


@app.get("/api/documents/{doc_id}/export.md", response_class=PlainTextResponse)
def export_markdown(doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc, _ = _load_doc(db, doc_id, user)
    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", doc.title).strip("_") or "document"
    body = f"# {doc.title}\n\n{html_to_markdown(doc.content_html)}"
    return PlainTextResponse(
        body, media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}.md"'},
    )


# ---------------------------------------------------------------- sharing

@app.post("/api/documents/{doc_id}/shares", response_model=schemas.DocumentOut)
def share_document(doc_id: int, body: schemas.ShareIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    doc, role = _load_doc(db, doc_id, user)
    _require_owner(role)
    target = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No user with that email")
    if target.id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You already own this document")
    existing = next((s for s in doc.shares if s.user_id == target.id), None)
    if existing:
        existing.role = body.role  # re-sharing updates the role
    else:
        doc.shares.append(DocumentShare(user_id=target.id, role=body.role, user=target))
    db.commit()
    doc, role = _load_doc(db, doc_id, user)
    return _full(doc, role)


@app.delete("/api/documents/{doc_id}/shares/{user_id}", response_model=schemas.DocumentOut)
def unshare_document(doc_id: int, user_id: int, user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    doc, role = _load_doc(db, doc_id, user)
    _require_owner(role)
    share = next((s for s in doc.shares if s.user_id == user_id), None)
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This user does not have access")
    doc.shares.remove(share)
    db.commit()
    doc, role = _load_doc(db, doc_id, user)
    return _full(doc, role)


# ---------------------------------------------------------------- frontend
# Mounted last so /api/* routes take precedence.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
