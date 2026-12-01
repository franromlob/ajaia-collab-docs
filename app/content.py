"""HTML sanitization, file import and Markdown export.

Every piece of HTML that reaches the database passes through `sanitize_html`,
whether it came from the editor or from an uploaded file.
"""
import html
from pathlib import PurePath

import bleach
import mammoth
import markdown as md
from markdownify import markdownify

ALLOWED_TAGS = [
    "p", "br", "strong", "b", "em", "i", "u", "s",
    "h1", "h2", "h3", "ul", "ol", "li",
    "a", "blockquote", "pre", "code",
]
ALLOWED_ATTRIBUTES = {
    "a": ["href", "target", "rel"],
    # Quill stores indentation/alignment as classes (e.g. ql-indent-1, ql-align-center).
    "*": ["class"],
}
ALLOWED_PROTOCOLS = ["http", "https", "mailto"]

SUPPORTED_EXTENSIONS = {".txt", ".md", ".markdown", ".docx"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_CONTENT_CHARS = 1_000_000  # ~1 MB of HTML per document


class ImportErrorForUser(ValueError):
    """Raised with a message that is safe to show to the end user."""


def sanitize_html(raw: str) -> str:
    # Drop dangerous blocks entirely (bleach's strip=True would keep their inner text).
    cleaner = bleach.Cleaner(
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
        strip_comments=True,
    )
    for tag in ("script", "style", "iframe", "object"):
        raw = _remove_block(raw, tag)
    return cleaner.clean(raw)


def _remove_block(raw: str, tag: str) -> str:
    lower = raw.lower()
    out, i = [], 0
    while True:
        start = lower.find(f"<{tag}", i)
        if start == -1:
            out.append(raw[i:])
            return "".join(out)
        end = lower.find(f"</{tag}>", start)
        out.append(raw[i:start])
        if end == -1:
            return "".join(out)
        i = end + len(f"</{tag}>")


def text_to_html(text: str) -> str:
    """Plain text -> paragraphs. Blank lines separate paragraphs, single newlines become <br>."""
    blocks = [b for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]
    if not blocks:
        return "<p><br></p>"
    return "".join(
        "<p>" + "<br>".join(html.escape(line) for line in block.split("\n")) + "</p>"
        for block in blocks
    )


def file_to_html(filename: str, data: bytes) -> tuple[str, str]:
    """Convert an uploaded file to (suggested_title, sanitized_html)."""
    path = PurePath(filename or "")
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ImportErrorForUser(
            f"Unsupported file type '{ext or 'none'}'. Supported: .txt, .md, .docx"
        )
    if len(data) == 0:
        raise ImportErrorForUser("The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImportErrorForUser("File is too large (max 2 MB).")

    if ext == ".docx":
        try:
            import io
            result = mammoth.convert_to_html(io.BytesIO(data))
        except Exception as exc:  # corrupted / not really a docx
            raise ImportErrorForUser("Could not read this .docx file.") from exc
        body = result.value
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ImportErrorForUser("Text files must be UTF-8 encoded.") from exc
        if ext == ".txt":
            body = text_to_html(text)
        else:
            body = md.markdown(text, extensions=["extra", "sane_lists"])

    title = (path.stem or "Imported document").strip()[:200] or "Imported document"
    return title, sanitize_html(body) or "<p><br></p>"


def html_to_markdown(content_html: str) -> str:
    return markdownify(content_html, heading_style="ATX", bullets="-").strip() + "\n"
