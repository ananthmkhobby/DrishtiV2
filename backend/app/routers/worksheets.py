"""
Worksheets: ask for one from a textbook chapter, or upload a model paper and get a similar one. The AI writes them in the
background; the parent's page polls until `status` is "ready". Parents only.
"""
import uuid

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import worksheet as ws_mod
from app.config import Settings, get_settings
from app.dependencies import DB, CurrentGuardian
from app.exceptions import ACIError
from app.models.child import Child
from app.models.worksheet import Worksheet
from app.uploads import read_limited

router = APIRouter(tags=["Worksheets"])
MAX_FILE = 15 * 1024 * 1024
MAX_FILES = 6


class FromChapterIn(BaseModel):
    query: str | None = Field(None, max_length=400)      # "worksheet for Science chapter 2, 15 questions"
    subject: str | None = Field(None, max_length=60)
    chapter: str | None = Field(None, max_length=120)    # a number ("2") or a name ("Chemical reactions")
    count: int | None = Field(None, ge=1, le=ws_mod.MAX_COUNT)
    child_id: uuid.UUID | None = None


def _out(w: Worksheet, full: bool = False) -> dict:
    d = {"id": str(w.id), "title": w.title, "subject": w.subject, "grade": w.grade, "chapter": w.chapter, "source": w.source, "status": w.status,
         "error": w.error, "question_count": w.question_count, "child_id": str(w.child_id) if w.child_id else None, "created_at": w.created_at}
    if full:
        d["questions"] = w.questions or []
    else:
        mix: dict[str, int] = {}
        for q in w.questions or []:
            mix[q.get("type", "")] = mix.get(q.get("type", ""), 0) + 1
        d["mix"] = mix
    return d


async def _child(db, parent_id: uuid.UUID, child_id: uuid.UUID | None) -> Child | None:
    if not child_id:
        return None
    c = await db.get(Child, child_id)
    if c is None or c.parent_id != parent_id:
        raise ACIError("NOT_FOUND", "Child not found", 404)
    return c


@router.post("/worksheets/chapter", status_code=202)
async def worksheet_from_chapter(body: FromChapterIn, db: DB, tid: CurrentGuardian, settings: Settings = Depends(get_settings)):
    kid = await _child(db, tid, body.child_id)
    kids = await ws_mod.kids_of(db, tid)
    req = ws_mod.parse_request(body.query or "", [k.name for k in kids])
    if body.subject:
        req.subject = body.subject.strip().title()
    if body.chapter:
        c = body.chapter.strip()
        if c.isdigit():
            req.chapter = c
        else:
            req.chapter, req.topic = None, " ".join(w for w in c.lower().split() if w)
    if body.count:
        req.count = body.count
    ws = await ws_mod.start_chapter(db, settings, tid, req, kid.id if kid else None)
    return _out(ws)


@router.post("/worksheets/model", status_code=202)
async def worksheet_from_model(
    db: DB, tid: CurrentGuardian, settings: Settings = Depends(get_settings),
    files: list[UploadFile] = File(...),
    subject: str = Form("", max_length=60),
    grade: str = Form("", max_length=20),
    title: str = Form("", max_length=200),
    count: int | None = Form(None, ge=1, le=ws_mod.MAX_COUNT),
    child_id: uuid.UUID | None = Form(None),
):
    if not files or len(files) > MAX_FILES:
        raise ACIError("BAD_FILES", f"Upload 1 to {MAX_FILES} files.", 400)
    kid = await _child(db, tid, child_id)
    data = [(await read_limited(f, MAX_FILE, "FILE_TOO_LARGE", status=400), f.filename or "") for f in files]

    async def scan(b: bytes) -> str:
        from app.routers import family

        return (await family._scan_photo(b, settings, subject or None)).text

    ws = await ws_mod.start_model(db, settings, tid, data, scan, subject.strip().title(), grade.strip() or (kid.grade if kid and kid.grade else ""),
                                  count, title.strip() or "Practice paper", kid.id if kid else None)
    return _out(ws)


@router.get("/worksheets")
async def list_worksheets(db: DB, tid: CurrentGuardian):
    rows = (await db.execute(select(Worksheet).where(Worksheet.parent_id == tid).order_by(Worksheet.created_at.desc()).limit(100))).scalars().all()
    return [_out(w) for w in rows]


async def _mine(db, tid: uuid.UUID, wid: uuid.UUID) -> Worksheet:
    w = await db.get(Worksheet, wid)
    if w is None or w.parent_id != tid:
        raise ACIError("NOT_FOUND", "Worksheet not found", 404)
    return w


@router.get("/worksheets/{worksheet_id}")
async def get_worksheet(worksheet_id: uuid.UUID, db: DB, tid: CurrentGuardian):
    return _out(await _mine(db, tid, worksheet_id), full=True)


@router.delete("/worksheets/{worksheet_id}", status_code=204)
async def delete_worksheet(worksheet_id: uuid.UUID, db: DB, tid: CurrentGuardian):
    w = await _mine(db, tid, worksheet_id)
    await db.delete(w)
    await db.commit()
