"""Page crop for the overhead camera, magnified halves, and re-reading a step before calling it a mistake."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
import pytest

from app.ocr import practice_engine
from app.services import practice_service
from tests.test_process_attempt_solved_stops_capturing import _make_solvable_attempt


def _desk_with_page() -> np.ndarray:
    """A dark desk with a tilted white page (about 40% of the photo) carrying a few lines of writing."""
    img = np.full((1536, 2048, 3), 70, np.uint8)
    img += np.random.default_rng(0).integers(0, 20, img.shape, dtype=np.uint8)
    page = np.array([[700, 250], [1450, 330], [1380, 1350], [620, 1270]], np.int32)
    cv2.fillPoly(img, [page], (235, 235, 235))
    for y in range(450, 1150, 120):
        cv2.line(img, (760, y), (1300, y + 40), (30, 30, 30), 6)
    return img


def test_crop_to_page_keeps_only_the_page():
    img = _desk_with_page()
    out = practice_engine.crop_to_page(img)
    assert out is not img
    h, w = out.shape[:2]
    assert 950 < h < 1150 and 700 < w < 850  # about the page's own size, not the desk's
    assert out.mean() > 180  # mostly paper now


def test_crop_to_page_leaves_a_photo_without_a_page_alone():
    noise = np.random.default_rng(1).integers(80, 200, (1200, 1600, 3), dtype=np.uint8)
    assert practice_engine.crop_to_page(noise) is noise


def test_zoom_halves_split_the_long_side_and_skip_small_pages():
    tall = np.zeros((2000, 1500, 3), np.uint8)
    top, bottom = practice_engine.zoom_halves(tall)
    assert top.shape[:2] == bottom.shape[:2] == (1200, 1500)
    assert practice_engine.zoom_halves(np.zeros((800, 1000, 3), np.uint8)) == []


@pytest.mark.asyncio
async def test_a_misread_step_is_read_again_before_it_is_called_a_mistake(db):
    attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
    validate = AsyncMock(side_effect=[
        {"validation_status": "arithmetic_slip", "error_step_index": 0, "misconception_code": None,
         "reason_code": "wrong_sum", "confidence": 0.9, "source": "cloud", "column_hint": None},
        {"validation_status": "solved", "error_step_index": None, "misconception_code": None,
         "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None},
    ])
    with patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value={
             "steps": [{"text": "47+58=106", "bbox": [100, 100, 900, 300], "confidence": 0.9}],
             "overall_confidence": 0.9, "empty_reason": "none"})), \
         patch.object(practice_engine, "_model_rotation", new=AsyncMock(return_value=0)), \
         patch.object(practice_engine, "reread_step", new=AsyncMock(return_value=("47+58=105", 0.95))), \
         patch.object(practice_service, "validate_step", new=validate):
        result = await practice_service.process_attempt(attempt.id, db)

    assert validate.await_count == 2
    assert result.student_state == "solved"
    assert result.recognized_steps[0]["text"] == "47+58=105"
    assert result.recognized_steps[0]["first_reading"] == "47+58=106"


@pytest.mark.asyncio
async def test_a_confirmed_mistake_is_not_graded_twice(db):
    attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
    validate = AsyncMock(return_value={
        "validation_status": "arithmetic_slip", "error_step_index": 0, "misconception_code": None,
        "reason_code": "wrong_sum", "confidence": 0.9, "source": "cloud", "column_hint": None})
    with patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value={
             "steps": [{"text": "47+58=103", "bbox": [100, 100, 900, 300], "confidence": 0.9}],
             "overall_confidence": 0.9, "empty_reason": "none"})), \
         patch.object(practice_engine, "_model_rotation", new=AsyncMock(return_value=0)), \
         patch.object(practice_engine, "reread_step", new=AsyncMock(return_value=("47 + 58 = 103", 0.9))), \
         patch.object(practice_service, "validate_step", new=validate):
        result = await practice_service.process_attempt(attempt.id, db)

    assert validate.await_count == 1
    assert result.student_state != "solved"
