from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["viewer", "editor"]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    name: str


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class LoginOut(BaseModel):
    token: str
    user: UserOut


def _clean_title(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("Title cannot be empty")
    return value


class DocumentCreate(BaseModel):
    title: str = Field(default="Untitled document", max_length=200)
    content_html: str = Field(default="", max_length=1_000_000)

    _title = field_validator("title")(_clean_title)


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    content_html: str | None = Field(default=None, max_length=1_000_000)
    # Version the client last saw. If it is stale, the server answers 409.
    base_version: int | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        return None if v is None else _clean_title(v)


class ShareOut(BaseModel):
    user: UserOut
    role: Role
    created_at: datetime


class DocumentSummary(BaseModel):
    id: int
    title: str
    owner: UserOut
    role: Literal["owner", "viewer", "editor"]
    updated_at: datetime


class DocumentOut(DocumentSummary):
    content_html: str
    version: int
    shares: list[ShareOut] = []


class DocumentList(BaseModel):
    owned: list[DocumentSummary]
    shared: list[DocumentSummary]


class ShareIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    role: Role = "editor"
