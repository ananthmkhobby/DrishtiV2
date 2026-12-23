"""Circling the exact wrong number on a photo: the geometry is checked here with a stand-in for the vision model."""
import cv2
import numpy as np
import pytest

from app.ocr import error_mark as em


def _page(rows, w=1000, h=420):
    img = np.full((h, w, 3), 245, np.uint8)
    for y in range(110, h, 100):                                   # ruled lines
        cv2.line(img, (0, y), (w, y), (230, 200, 190), 2)
    boxes = []
    for i, row in enumerate(rows):
        x, y = 140, 90 + i * 100
        line = []
        for tok in row:
            (tw, th), _ = cv2.getTextSize(tok, cv2.FONT_HERSHEY_SIMPLEX, 1.6, 4)
            cv2.putText(img, tok, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (90, 40, 20), 4, cv2.LINE_AA)
            line.append((x, y - th, x + tw, y))
            x += tw + 34
        boxes.append(line)
    return img, boxes


def test_blobs_are_the_words_in_reading_order():
    img, boxes = _page([["84", "-", "29", "=", "65"], ["so", "65"]])
    found = em.find_blobs(img)
    assert len(found) == 7
    xs_first_row = [b[0] for b in found[:5]]
    assert xs_first_row == sorted(xs_first_row)                    # left to right
    assert found[5][1] > found[0][3] - 10                          # the second line comes after the first


def test_a_step_box_is_snapped_to_the_real_lines():
    img, _ = _page([["84", "-", "29", "=", "65"], ["so", "65"]])
    h = img.shape[0]
    # a box that floats between the two lines of writing, as a model's box often does
    box, n = em.snap_line_box(img, [100.0, 150 / h * 1000, 900.0, 215 / h * 1000])
    assert n >= 1 and box[1] < 215 / h * 1000
    # a box that covers both lines is reported as holding two
    both, n2 = em.snap_line_box(img, [100.0, 40 / h * 1000, 900.0, 300 / h * 1000])
    assert n2 == 2 and both[1] < 150 / h * 1000 < both[3] + 300


def _stub(monkeypatch, answers):
    replies = iter(answers)

    async def ask(client, model, content, timeout=25):
        return next(replies)

    monkeypatch.setattr(em, "_ask", ask)


@pytest.mark.asyncio
async def test_the_chosen_box_is_circled_when_the_second_look_agrees(monkeypatch):
    img, boxes = _page([["84", "-", "29", "=", "65"]])
    h, w = img.shape[:2]
    line = [boxes[0][0][0] / w * 1000 - 20, boxes[0][0][1] / h * 1000 - 20, boxes[0][-1][2] / w * 1000 + 20, boxes[0][-1][3] / h * 1000 + 20]
    crop, _, _ = em.crop_line(img, line)
    nums = em.find_blobs(crop)
    assert 5 <= len(nums) <= 6                                      # 84  -  29  =  65 (a stray stroke of a letter may stand alone)
    right = max(range(len(nums)), key=lambda i: nums[i][0]) + 1       # the last box on the line is the "65"
    _stub(monkeypatch, [{"found": True, "boxes": [right], "wrong_text": "65"}, {"inside": True}])
    res = await em.pinpoint(img, line, "84 - 29 = 65", "should be 55", "sk-test")
    assert res and res["kind"] == "exact" and res["token"] == "65"
    x1, y1, x2, y2 = res["box"]
    gt = boxes[0][4]
    cx, cy = (x1 + x2) / 2 / 1000 * w, (y1 + y2) / 2 / 1000 * h
    assert gt[0] <= cx <= gt[2] and gt[1] <= cy <= gt[3]            # the middle of the circle sits on the "65"


@pytest.mark.asyncio
async def test_no_mark_when_the_second_look_disagrees(monkeypatch):
    img, boxes = _page([["84", "-", "29", "=", "65"]])
    h, w = img.shape[:2]
    _stub(monkeypatch, [{"found": True, "boxes": [2], "wrong_text": "-"}, {"inside": False}])
    line = [boxes[0][0][0] / w * 1000 - 20, boxes[0][0][1] / h * 1000 - 20, boxes[0][-1][2] / w * 1000 + 20, boxes[0][-1][3] / h * 1000 + 20]
    assert await em.pinpoint(img, line, "84 - 29 = 65", "should be 55", "sk-test") is None


@pytest.mark.asyncio
async def test_whole_line_only_when_it_is_a_single_line(monkeypatch):
    one, b1 = _page([["84", "-", "29", "=", "65"]])
    h, w = one.shape[:2]
    line1 = [b1[0][0][0] / w * 1000 - 20, b1[0][0][1] / h * 1000 - 20, b1[0][-1][2] / w * 1000 + 20, b1[0][-1][3] / h * 1000 + 20]
    _stub(monkeypatch, [{"found": False}])
    res = await em.pinpoint(one, line1, "84 - 29 = 65", "all wrong", "sk-test")
    assert res and res["kind"] == "line" and res["box"] == [round(v, 1) for v in line1]
    two, b2 = _page([["84", "-", "29"], ["so", "65"]])
    h2 = two.shape[0]
    both = [100.0, 30 / h2 * 1000, 900.0, 220 / h2 * 1000]
    _stub(monkeypatch, [{"found": False}])
    assert await em.pinpoint(two, both, "84 - 29 so 65", "all wrong", "sk-test") is None      # which of two lines? do not guess


@pytest.mark.asyncio
async def test_odd_answers_from_the_model_are_ignored(monkeypatch):
    img, boxes = _page([["84", "-", "29", "=", "65"]])
    h, w = img.shape[:2]
    line = [boxes[0][0][0] / w * 1000 - 20, boxes[0][0][1] / h * 1000 - 20, boxes[0][-1][2] / w * 1000 + 20, boxes[0][-1][3] / h * 1000 + 20]
    for bad in ({"found": True, "boxes": [99]}, {"found": True, "boxes": [1, 3]}, {"found": True, "boxes": []},
                {"found": True, "boxes": [1, 2, 3, 4]}, {"found": True, "boxes": ["x"]}, None):
        _stub(monkeypatch, [bad])
        assert await em.pinpoint(img, line, "84 - 29 = 65", "should be 55", "sk-test") is None
    assert await em.pinpoint(img, line, "x", "y", "") is None       # no key, no call


# ─── The graded photo, and the mark reaching the child's screen ──────────────

import uuid  # noqa: E402

from app.models.practice_attempt import PracticeAttempt  # noqa: E402
from app.services import storage_service  # noqa: E402
from tests.test_family import H, V1, _four_question_world, real_auth  # noqa: E402,F401


@pytest.mark.asyncio
async def test_the_graded_photo_is_served_only_to_its_own_family(client, db):
    P, kid, st, qs, S = await _four_question_world(client, db)
    img, _ = _page([["84", "-", "29", "=", "65"]])
    ok, buf = cv2.imencode(".jpg", img)
    path = await storage_service.save_practice_attempt_image(st.session_id, str(uuid.uuid4()), buf.tobytes())
    a = PracticeAttempt(question_id=qs[0], session_id=st.session_id, station_id=st.id, status="complete", student_state="misconception",
                        image_path=path, error_step_index=0,
                        recognized_steps=[{"text": "84 - 29 = 65", "bbox": [100, 100, 900, 300],
                                           "mark": {"box": [700, 150, 800, 250], "kind": "exact", "token": "65"}}])
    db.add(a)
    await db.commit()
    got = await client.get(f"{V1}/practice-attempts/{a.id}/photo", headers=S)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg" and got.content[:2] == b"\xff\xd8"
    assert "no-store" in got.headers["cache-control"]
    # the mark travels with the attempt, in the same shape the screen draws
    body = (await client.get(f"{V1}/practice-attempts/{a.id}", headers=S)).json()
    assert body["recognized_steps"][0]["mark"] == {"box": [700, 150, 800, 250], "kind": "exact", "token": "65"}
    assert (await client.get(f"{V1}/practice-attempts/{a.id}/photo")).status_code in (401, 403)          # no sign-in, no photo
    gone = PracticeAttempt(question_id=qs[1], session_id=st.session_id, station_id=st.id, status="complete", image_path=None)
    db.add(gone)
    await db.commit()
    assert (await client.get(f"{V1}/practice-attempts/{gone.id}/photo", headers=S)).status_code == 404


def test_red_marker_on_grainy_wood_is_found_by_colour_and_black_pen_is_not():
    import cv2
    import numpy as np

    from app.ocr import error_mark as em

    rng = np.random.default_rng(1)
    wood = np.full((400, 900, 3), (190, 205, 215), np.uint8)
    wood[::6] = (170, 188, 200)                                   # grain: dark-ish, but not coloured
    wood = np.clip(wood.astype(int) + rng.integers(-8, 8, wood.shape), 0, 255).astype(np.uint8)
    red = wood.copy()
    for x in (150, 400, 560, 700):
        cv2.putText(red, "3" if x != 400 else "+", (x, 250), cv2.FONT_HERSHEY_SIMPLEX, 4, (30, 40, 220), 14)
    assert em.pen_colour_mask(wood) is None
    assert em.pen_colour_mask(red) is not None
    assert len(em.find_blobs(red)) == 4

    paper = np.full((300, 900, 3), 245, np.uint8)
    cv2.putText(paper, "3+13", (100, 200), cv2.FONT_HERSHEY_SIMPLEX, 4, (20, 20, 20), 10)
    assert em.pen_colour_mask(paper) is None                      # ordinary dark pen keeps the darkness mask
    assert len(em.find_blobs(paper)) >= 3
