"""Camera checks use a real station token and offline image preprocessing."""

import uuid

import cv2
import numpy as np
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.ocr import scan_pipeline
from app.security import create_station_token


@pytest.fixture
async def station(db, client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "skip_auth", False)
    monkeypatch.setattr(settings, "local_homework_scan", True)
    session = Session(id=uuid.uuid4(), teacher_id=uuid.uuid4(), status="active")
    question = PracticeQuestion(
        id=uuid.uuid4(), session_id=session.id, subject="Maths", text="2 + 2?", status="approved"
    )
    desk = PracticeStation(session_id=session.id, active_question_id=question.id, label="Ben")
    db.add_all([session, question, desk])
    await db.commit()
    token = create_station_token(desk.id, session.id)
    client.headers["Authorization"] = f"Bearer {token}"
    return desk


def _photo(extension=".jpg"):
    image = np.full((720, 1100, 3), 235, dtype=np.uint8)
    cv2.putText(image, "2 + 2 = 4", (80, 360), cv2.FONT_HERSHEY_SIMPLEX, 3, (30, 30, 30), 8)
    return cv2.imencode(extension, image)[1].tobytes()


class FakeEngine:
    name = "fake-homework"

    def read(self, image):
        return [scan_pipeline.RawLine("2 + 2 = 4", 0.93, (80, 180, 700, 430))]


@pytest.mark.parametrize("mime,extension", [("image/jpeg", ".jpg"), ("image/png", ".png")])
async def test_scan_reads_short_arithmetic_without_grading(
    client, db, station, monkeypatch, mime, extension
):
    monkeypatch.setattr(scan_pipeline, "get_engine", lambda: FakeEngine())
    base = f"/v1/practice-stations/{station.id}"
    before = (await client.get(base + "/progress")).json()
    assert before["local_homework_scan"] is True
    photo = _photo(extension)
    response = await client.post(base + "/scan", headers={"Content-Type": mime}, content=photo)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["ai_calls"] == 0
    (line,) = payload["lines"]
    assert (line["text"], line["conf"], line["source"]) == ("2 + 2 = 4", 0.93, "offline")

    # A stale client must not silently send the same page to the grader.
    old_client = await client.post(base + "/attempts", files={"image": ("page", photo, mime)})
    assert old_client.status_code == 409
    assert old_client.json()["error"] == "SCAN_ONLY"
    assert (await client.get(base + "/progress")).json() == before
    assert not await db.scalar(
        select(PracticeAttempt.id).where(PracticeAttempt.station_id == station.id)
    )


async def test_scan_is_scoped_to_the_station_token(client, db, station):
    sibling = PracticeStation(session_id=station.session_id, label="Asha")
    db.add(sibling)
    await db.commit()
    response = await client.post(
        f"/v1/practice-stations/{sibling.id}/scan",
        headers={"Content-Type": "image/jpeg"},
        content=_photo(),
    )
    assert response.status_code == 404
    assert response.json()["error"] == "STATION_NOT_FOUND"


@pytest.mark.parametrize(
    "body,code",
    [
        (b"not a photo", "INVALID_IMAGE_TYPE"),
        (b"\xff\xd8\xffnot an image", "PAGE_UNREADABLE"),
    ],
)
async def test_scan_rejects_invalid_image(client, station, body, code):
    response = await client.post(
        f"/v1/practice-stations/{station.id}/scan",
        headers={"Content-Type": "image/jpeg"},
        content=body,
    )
    assert response.status_code == 400
    assert response.json()["error"] == code


async def test_scan_is_not_available_when_disabled(client, station, monkeypatch):
    monkeypatch.setattr(get_settings(), "local_homework_scan", False)
    response = await client.post(f"/v1/practice-stations/{station.id}/scan")
    assert response.status_code == 404
    assert response.json()["error"] == "SCAN_DISABLED"
