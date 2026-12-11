"""
Textbook library. A parent uploads the soft copy (PDF) of a school textbook with its grade, subject and child; the
child can open and read it on the tablet; homework that names a chapter or exercise is matched against it.
"""
import asyncio
import io
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_, select

from app.config import Settings, get_settings
from app.dependencies import DB, AnyPrincipal, CurrentGuardian, family_id
from app.exceptions import ACIError
from app.models.child import Child
from app.models.textbook import Textbook
from app.textbook_text import clean_pages
from app.uploads import read_limited

router = APIRouter(tags=["Textbooks"])
MAX_BOOK_BYTES = 80 * 1024 * 1024
MAX_PAGES = 600


def _extract(data: bytes) -> list[str]:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return clean_pages([(page.extract_text() or "").strip() for page in pdf.pages[:MAX_PAGES]])


def _out(b: Textbook, child_name: str | None = None) -> dict:
    return {
        "id": str(b.id), "title": b.title, "subject": b.subject, "grade": b.grade, "publisher": b.publisher,
        "child_id": str(b.child_id) if b.child_id else None, "child_name": child_name,
        "pages": b.page_count, "size_mb": round(b.size_bytes / 1048576, 1),
        "searchable": any(t for t in b.pages_text),  # false for a scan with no text layer
        "added": b.created_at.isoformat() if b.created_at else None,
    }


async def _book_for(db, book_id: uuid.UUID, p) -> Textbook:
    b = await db.get(Textbook, book_id)
    if b is None or b.parent_id != family_id(p):
        raise ACIError("NOT_FOUND", "Book not found", 404)
    return b


@router.post("/textbooks", status_code=201)
async def upload_textbook(
    db: DB, p: AnyPrincipal, tid: CurrentGuardian, settings: Settings = Depends(get_settings),
    title: str = Form(..., min_length=1, max_length=200),
    subject: str = Form(..., min_length=1, max_length=100),
    grade: str = Form(..., min_length=1, max_length=20),
    child_id: uuid.UUID | None = Form(None),
    publisher: str | None = Form(None, max_length=160),
    file: UploadFile = File(...),
):
    if child_id:
        c = await db.get(Child, child_id)
        if c is None or c.parent_id != tid:
            raise ACIError("NOT_FOUND", "Child not found", 404)
    data = await read_limited(file, MAX_BOOK_BYTES, "FILE_TOO_LARGE", status=400)
    if data[:5] != b"%PDF-":
        raise ACIError("UNSUPPORTED_FILE", "Upload the book as a PDF.", 400)
    try:
        pages = await asyncio.to_thread(_extract, data)
    except Exception as exc:
        raise ACIError("PDF_UNREADABLE", "I couldn't open that PDF. It may be damaged or password-protected.", 400) from exc
    if not pages:
        raise ACIError("PDF_UNREADABLE", "That PDF has no pages.", 400)
    book_id = uuid.uuid4()
    folder = Path(settings.upload_dir) / "textbooks" / str(tid)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{book_id}.pdf"
    await asyncio.to_thread(path.write_bytes, data)
    b = Textbook(
        id=book_id, parent_id=tid, child_id=child_id, title=title.strip(), subject=subject.strip().title(), grade=grade.strip(),
        publisher=(publisher or "").strip() or None, file_path=str(path.relative_to(settings.upload_dir)),
        size_bytes=len(data), page_count=len(pages), pages_text=pages,
    )
    db.add(b)
    await db.commit()
    return _out(b)


@router.get("/textbooks")
async def list_textbooks(
    db: DB, p: AnyPrincipal, child_id: uuid.UUID | None = Query(None), subject: str | None = Query(None),
):
    """The family's books. With child_id: that child's books plus the ones shared with every child (what the tablet shows)."""
    q = select(Textbook).where(Textbook.parent_id == family_id(p))
    if child_id:
        q = q.where(or_(Textbook.child_id == child_id, Textbook.child_id.is_(None)))
    if subject:
        q = q.where(Textbook.subject == subject.strip().title())
    books = (await db.execute(q.order_by(Textbook.subject, Textbook.title))).scalars().all()
    names = {c.id: c.name for c in (await db.execute(select(Child).where(Child.parent_id == family_id(p)))).scalars()}
    return {"books": [_out(b, names.get(b.child_id)) for b in books]}


@router.get("/textbooks/{book_id}/file")
async def textbook_file(book_id: uuid.UUID, db: DB, p: AnyPrincipal, settings: Settings = Depends(get_settings)):
    b = await _book_for(db, book_id, p)
    path = Path(settings.upload_dir) / b.file_path
    if not path.is_file():
        raise ACIError("NOT_FOUND", "The file for this book is missing.", 404)
    return FileResponse(path, media_type="application/pdf", filename=re.sub(r"[^\w.-]+", "_", b.title) + ".pdf",
                        content_disposition_type="inline")


@router.get("/textbooks/{book_id}/search")
async def search_textbook(book_id: uuid.UUID, db: DB, p: AnyPrincipal, q: str = Query(..., min_length=2, max_length=100)):
    """Pages that mention the words, so a parent (or the homework matcher) can jump to "Exercise 12 B"."""
    b = await _book_for(db, book_id, p)
    words = [w for w in re.split(r"\W+", q.lower()) if w]
    hits = [i + 1 for i, t in enumerate(b.pages_text) if all(w in t.lower() for w in words)]
    return {"pages": hits[:50]}


@router.delete("/textbooks/{book_id}", status_code=204)
async def delete_textbook(book_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian, settings: Settings = Depends(get_settings)):
    b = await _book_for(db, book_id, p)
    (Path(settings.upload_dir) / b.file_path).unlink(missing_ok=True)
    await db.delete(b)
    await db.commit()
