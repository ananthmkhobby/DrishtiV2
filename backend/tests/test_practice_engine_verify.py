import asyncio

from app.ocr import practice_engine as pe


def test_skeleton_tells_plus_from_times():
    assert pe.math_skeleton("3 x 13 = 39") != pe.math_skeleton("3 + 13 = 26")
    assert pe.math_skeleton("3 × 13") == pe.math_skeleton("3*13")


def test_subsequence_check_catches_corrected_reading():
    first = pe.math_skeleton("3 x 13") + pe.math_skeleton("= 39")
    blind = pe.math_skeleton("3+13") + pe.math_skeleton("=26")
    assert not pe._is_subsequence(first, blind)
    assert pe._is_subsequence(pe.math_skeleton("3 + 13") + pe.math_skeleton("= 26"), blind)


def test_verify_flags_disagreement(monkeypatch):
    async def blind(img, key, model="gpt-4o", timeout_sec=30):
        return ["3+13", "=26"]
    monkeypatch.setattr(pe, "blind_page_read", blind)
    ex = {"steps": [{"text": "3 x 13"}, {"text": "= 39"}], "overall_confidence": 0.95}
    out = asyncio.run(pe.verify_steps(None, ex, "k"))
    assert out["overall_confidence"] <= 0.3 and out["steps_disagreed"] and out["empty_reason"] == "illegible"
    ok = {"steps": [{"text": "3 + 13"}, {"text": "= 26"}], "overall_confidence": 0.95}
    out = asyncio.run(pe.verify_steps(None, ok, "k"))
    assert out["overall_confidence"] == 0.95 and out["steps"][0]["verified"] is True


def test_ink_lines_finds_each_written_line():
    import numpy as np, cv2
    img = np.full((600, 900, 3), 225, np.uint8)
    cv2.putText(img, "3 + 13", (300, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (30, 20, 20), 6)
    cv2.putText(img, "= 26", (300, 400), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (30, 20, 20), 6)
    lines = pe.ink_lines(img, [200, 200, 800, 800])
    assert len(lines) == 2 and lines[0][1] < lines[1][1]
    assert pe.nearest_line(lines, [300, 600, 700, 700]) == lines[1]


def test_cell_box_reads_labels():
    assert pe._cell_box(["E3", "F3", "G4"]) == [400.0, 200.0, 700.0, 400.0]
    assert pe._cell_box(["zz"]) is None


def test_crop_matches_requires_the_steps_text():
    from app.services.practice_service import _crop_matches
    assert _crop_matches("3 + 13", ["3+13"])
    assert not _crop_matches("3 + 13", ["=26"])
    assert _crop_matches("Photosynthesis makes food", ["photosynthesis makes food"])


def test_writing_tilt_and_rotate_expand():
    import cv2
    import numpy as np
    img = np.full((400, 700, 3), 235, np.uint8)
    for i, word in enumerate(("3 + 13", "= 26")):
        cv2.putText(img, word, (120, 140 + i * 130), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (40, 30, 30), 7)
    tilted = pe.rotate_expand(img, 12)
    assert tilted.shape[0] > img.shape[0] and tilted.shape[1] > img.shape[1]    # grown, nothing cut off
    mask = pe._ink_mask(tilted, [0, 0, 1000, 1000], pad=0)
    assert mask is not None
    assert abs(pe.writing_tilt(mask) + 12) <= 3                                 # told to turn about -12 to level it


def test_trig_steps_do_not_crash_the_step_checker():
    from app.ocr import practice_engine as pe
    from app.services import practice_service as ps

    assert pe.check_step_transformation("1 - cos 2x = 2 sin^2 x", "Limit = 2 x (sin x / x)^2") is None
    ps.run_gate_d(["1 - cos 2x = 2 sin^2 x", "Limit = 2 x (sin x / x)^2", "= 2 x 1"], None)  # must not raise


def test_empty_blind_read_does_not_reject_the_first_reading(monkeypatch):
    import asyncio

    import numpy as np

    from app.ocr import practice_engine as pe

    calls = []

    async def empty(*a, **k):
        calls.append(1)
        return []

    monkeypatch.setattr(pe, "blind_page_read", empty)
    ext = {"steps": [{"text": "3 x 13 = 39"}], "overall_confidence": 0.95}
    out = asyncio.run(pe.verify_steps(np.zeros((10, 10, 3), np.uint8), ext, "key"))
    assert out["overall_confidence"] == 0.95 and not out.get("steps_disagreed")
    assert len(calls) == 2  # retried once


def test_a_page_on_its_side_is_read_once_turned(monkeypatch):
    import asyncio

    import numpy as np

    from app.ocr import practice_engine
    from app.services import practice_service as ps

    img = np.zeros((40, 100, 3), np.uint8)
    img[:, :50] = 255                       # left half white: tells the turns apart

    async def fake_extract(im, *a, **k):
        # Only the quarter turn that stands the sideways page up (wide image -> tall) reads.
        upright = im.shape[0] > im.shape[1] and im[0, 0].sum() == 0
        return {"steps": [{"text": "3 + 13", "bbox": [0, 0, 10, 10]}], "overall_confidence": 0.9} if upright else {"steps": [], "overall_confidence": 0.1, "empty_reason": "illegible"}

    async def fake_verify(im, ext, *a, **k):
        return ext

    monkeypatch.setattr(practice_engine, "extract_steps", fake_extract)
    monkeypatch.setattr(practice_engine, "verify_steps", fake_verify)
    monkeypatch.setattr(practice_engine, "refine_bbox", lambda im, b: b)

    class S:
        openai_api_key = "k"; practice_vision_model = "m"; practice_verify_model = "m"; practice_vision_zoom = False

    bad = {"steps": [], "overall_confidence": 0.1, "empty_reason": "illegible"}
    ext, out = asyncio.run(ps._retry_turned(img, bad, "q", "Maths", S()))
    assert ext["steps"][0]["text"] == "3 + 13" and out.shape[0] > out.shape[1]
    good = {"steps": [{"text": "x"}], "overall_confidence": 0.9}
    assert asyncio.run(ps._retry_turned(img, good, "q", "Maths", S()))[1] is img
    down = {"steps": [], "overall_confidence": 0.0, "empty_reason": "error"}
    assert asyncio.run(ps._retry_turned(img, down, "q", "Maths", S()))[1] is img
