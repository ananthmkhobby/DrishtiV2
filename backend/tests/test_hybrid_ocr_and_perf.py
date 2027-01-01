"""
Tests for Phase 1 + Phase 2 performance & hybrid OCR optimizations:
  - Gate D column-sum safety ("47 / +38 / 85" must not false-accuse)
  - Exact numeric/sign matching in the unchanged-page guard ("x=6" vs "x=5", "12-5" vs "12+5", "x=-4" vs "x=4")
  - ai_usage.record (fixes missing helper in study_service) + no double-count + image byte metrics
  - Two-profile vision encoding (no upscaling for pages, magnification preserved for line crops)
  - Orientation cache (positive upright caching, None station skip, portrait/landscape invalidation, _retry_turned caching)
  - Free zoom-retry skip when zoom_halves is empty
  - Shared AsyncOpenAI client pooling + provider switch (ollama/gemini/custom explicit models, OpenAI-pinned moderation/TTS)
  - WebP accepted on /attempts and served with image/webp on /photo, while /scan stays JPEG/PNG only
  - Hybrid RapidOCR parallel verifier, unchanged-page zero-call shortcut, grounded box attachment & fast _mark_mistake
"""
from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
import pytest

from app import ai_usage, llm_client
from app.config import Settings, get_settings, validate_runtime_settings
from app.ocr import error_mark, hybrid_ocr, practice_engine
from app.services import practice_service
from app.uploads import image_extension, image_media_type, is_image, is_webp
from tests.test_process_attempt_solved_stops_capturing import _make_solvable_attempt


def _synthetic_page(lines: list[str], w: int = 1280, h: int = 960) -> np.ndarray:
    img = np.full((h, w, 3), 245, np.uint8)
    for i, line in enumerate(lines):
        cv2.putText(img, line, (120, 180 + i * 140), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (25, 25, 25), 5, cv2.LINE_AA)
    return img


# ─── 1. Gate D column-sum fix ───────────────────────────────────────────────

def test_gate_d_does_not_false_accuse_stacked_column_sum():
    # RapidOCR or vision returning column-sum lines separately must never produce a deterministic error.
    assert practice_engine.check_bare_expression_equality("+38", "85") is None
    assert practice_engine.check_bare_expression_equality("47", "+38") is None
    assert practice_engine.check_bare_expression_equality("×5", "40") is None
    assert practice_service.run_gate_d(["47", "+38", "85"], None) is None
    # Normal horizontal bare expression still gets checked deterministically.
    res = practice_service.run_gate_d(["47 + 38", "86"], None)
    assert res is not None and res["verdict"] == "arithmetic_error"


# ─── 2. Exact numeric/sign unchanged-page matching ──────────────────────────

def test_same_written_steps_catches_numeric_and_sign_fixes():
    # Fixing a digit, sign, inequality, grouping, or word must NOT be treated as unchanged work.
    assert not hybrid_ocr.same_written_steps(["3x = 18", "x = 5"], ["3x = 18", "x = 6"])
    assert not hybrid_ocr.same_written_steps(["12 + 5"], ["12 - 5"])
    assert not hybrid_ocr.same_written_steps(["x = 4"], ["x = -4"])
    assert not hybrid_ocr.same_written_steps(["3.14"], ["314"])
    assert not hybrid_ocr.same_written_steps(["2 + 3 = 5", "x = 5"], ["2 + 3 = 5"])
    assert not hybrid_ocr.same_written_steps(["sin 30 = 0.5"], ["cos 30 = 0.5"])
    assert not hybrid_ocr.same_written_steps(["3 > 5"], ["3 < 5"])
    assert not hybrid_ocr.same_written_steps(["2(3+4)"], ["23+4"])
    assert not hybrid_ocr.same_written_steps(["needs 3 things: sun"], ["needs 3 things: sunlight, water and air"])
    # Round 2 Must fix #2: Unicode superscripts, ratios, math symbols, and non-Latin scripts must not collapse.
    assert not hybrid_ocr.same_written_steps(["x³ = 4"], ["x² = 4"])
    assert not hybrid_ocr.same_written_steps(["3:4"], ["34"])
    assert not hybrid_ocr.same_written_steps(["5 गाय"], ["5 बकरी"])
    assert not hybrid_ocr.same_written_steps(["x² = 9"], ["x = 9"])
    # Round 3 Must fix: letter-digit order, Unicode digits, Unicode set/geometry symbols, mixed fractions & numeric commas.
    assert not hybrid_ocr.same_written_steps(["2x + 3 = 7"], ["2 + 3x = 7"])
    assert not hybrid_ocr.same_written_steps(["5 - 3x"], ["5x - 3"])
    assert not hybrid_ocr.same_written_steps(["3 = 18x"], ["3x = 18"])
    assert not hybrid_ocr.same_written_steps(["मेरे पास १२ सेब हैं"], ["मेरे पास १३ सेब हैं"])
    assert not hybrid_ocr.same_written_steps(["A ∪ B"], ["A ∩ B"])
    assert not hybrid_ocr.same_written_steps(["AB ∥ CD"], ["AB ⊥ CD"])
    assert not hybrid_ocr.same_written_steps(["2 1/2"], ["21/2"])
    assert not hybrid_ocr.same_written_steps(["x = 2, 3"], ["x = 23"])
    assert not hybrid_ocr.same_written_steps(["f'(x) = 2"], ["f(x) = 2"])
    assert not hybrid_ocr.same_written_steps(["A = 1"], ["a = 1"])
    # Astra Round 2: interior commas, Unicode prime, interior dots, semicolons, and negated prose.
    assert not hybrid_ocr.same_written_steps(["f(a,b)=2"], ["f(ab)=2"])
    assert not hybrid_ocr.same_written_steps(["A={a,b}"], ["A={ab}"])
    assert not hybrid_ocr.same_written_steps(["x′"], ["x"])
    assert not hybrid_ocr.same_written_steps(["x″"], ["x′"])
    assert not hybrid_ocr.same_written_steps(["a.b = 0"], ["ab = 0"])
    assert not hybrid_ocr.same_written_steps(["f(a;b) = 1"], ["f(ab) = 1"])
    assert not hybrid_ocr.same_written_steps(["The answer is positive"], ["The answer is not positive"])
    assert not hybrid_ocr.same_written_steps(["The answer is positive"], ["The answer is negative"])
    # Formatting / spacing / trailing period / split-line differences on the same math ARE unchanged.
    assert hybrid_ocr.same_written_steps(["23 + 48 = 61"], ["23+48=61"])
    assert hybrid_ocr.same_written_steps(["3 × 13 = 39"], ["3 x 13 = 39"])
    assert hybrid_ocr.same_written_steps(["x = 5."], ["x = 5"])
    assert hybrid_ocr.same_written_steps(["f′(x) = 2"], ["f'(x) = 2"])
    assert hybrid_ocr.same_written_steps(["f(a, b) = 2"], ["f(a,b)=2"])
    assert hybrid_ocr.same_written_steps(["2 + 3", "= 5"], ["2 + 3 = 5"])
    # Pure prose still tolerates minor handwriting OCR jitter.
    assert hybrid_ocr.same_written_steps(["I dont know help me"], ["I Dont lcnow help me"])


def test_crop_matches_rejects_partial_number_substring_and_allows_edge_line():
    assert not practice_service._crop_matches("x = 5", ["3x + 5 = 20"])
    assert practice_service._crop_matches("3 + 13", ["3+13"])
    # A stray cut-off line in the crop does not reject the matching target line.
    assert practice_service._crop_matches("3 + 13", ["prev", "3 + 13"])


def test_verify_with_local_ocr_is_strict_row_by_row_with_per_row_conf():
    # "x = 17" must NOT verify "x = 7", and "x = -4" must NOT verify "x = 4".
    ext7 = {"steps": [{"text": "x = 7"}]}
    ocr17 = hybrid_ocr.OcrPass(rows=[hybrid_ocr.OcrRow("x = 17", 0.99, [0, 0, 100, 50])], engine="rapidocr", elapsed_ms=10, level=True)
    assert not hybrid_ocr.verify_with_local_ocr(ext7, ocr17)

    ext4 = {"steps": [{"text": "x = 4"}]}
    ocr_neg4 = hybrid_ocr.OcrPass(rows=[hybrid_ocr.OcrRow("x = -4", 0.99, [0, 0, 100, 50])], engine="rapidocr", elapsed_ms=10, level=True)
    assert not hybrid_ocr.verify_with_local_ocr(ext4, ocr_neg4)

    # "x² = 9" must NOT verify against OCR row "x = 9", nor transposed variables, Hindi digits, or mixed numbers.
    ext_sq = {"steps": [{"text": "x² = 9"}]}
    ocr_plain = hybrid_ocr.OcrPass(rows=[hybrid_ocr.OcrRow("x = 9", 0.99, [0, 0, 100, 50])], engine="rapidocr", elapsed_ms=10, level=True)
    assert not hybrid_ocr.verify_with_local_ocr(ext_sq, ocr_plain)
    for a, b in (("2x + 3 = 7", "2 + 3x = 7"), ("5 - 3x", "5x - 3"), ("3 = 18x", "3x = 18"),
                 ("मेरे पास १२ सेब हैं", "मेरे पास १३ सेब हैं"), ("2 1/2", "21/2"), ("x = 2, 3", "x = 23")):
        ext = {"steps": [{"text": a}]}
        ocr_b = hybrid_ocr.OcrPass(rows=[hybrid_ocr.OcrRow(b, 0.99, [0, 0, 100, 50])], engine="rapidocr", elapsed_ms=10, level=True)
        assert not hybrid_ocr.verify_with_local_ocr(ext, ocr_b), f"{a!r} must not verify against {b!r}"

    # Mixed symbolic pages: every math/symbol step must match (not just numeric ones).
    mixed_ext = {"steps": [{"text": "x = 5"}, {"text": "A ∪ B"}]}
    mixed_ocr = hybrid_ocr.OcrPass(
        rows=[
            hybrid_ocr.OcrRow("x = 5", 0.99, [0, 0, 100, 50]),
            hybrid_ocr.OcrRow("A ∩ B", 0.99, [0, 80, 100, 130]),
        ],
        engine="rapidocr", elapsed_ms=10, level=True,
    )
    assert not hybrid_ocr.verify_with_local_ocr(mixed_ext, mixed_ocr)

    # Mixed prose + math pages: unchecked prose steps must also match strictly (never marked verified on disagreement).
    prose_ext = {"steps": [{"text": "x = 5"}, {"text": "The answer is positive"}]}
    prose_ocr_bad = hybrid_ocr.OcrPass(
        rows=[
            hybrid_ocr.OcrRow("x = 5", 0.99, [0, 0, 100, 50]),
            hybrid_ocr.OcrRow("The answer is negative", 0.99, [0, 80, 300, 130]),
        ],
        engine="rapidocr", elapsed_ms=10, level=True,
    )
    assert not hybrid_ocr.verify_with_local_ocr(prose_ext, prose_ocr_bad)
    assert not prose_ext["steps"][1].get("verified")
    prose_ocr_negated = hybrid_ocr.OcrPass(
        rows=[
            hybrid_ocr.OcrRow("x = 5", 0.99, [0, 0, 100, 50]),
            hybrid_ocr.OcrRow("The answer is not positive", 0.99, [0, 80, 300, 130]),
        ],
        engine="rapidocr", elapsed_ms=10, level=True,
    )
    assert not hybrid_ocr.verify_with_local_ocr(prose_ext, prose_ocr_negated)
    prose_ocr_ok = hybrid_ocr.OcrPass(
        rows=[
            hybrid_ocr.OcrRow("x = 5", 0.99, [0, 0, 100, 50]),
            hybrid_ocr.OcrRow("The answer is positive", 0.99, [0, 80, 300, 130]),
        ],
        engine="rapidocr", elapsed_ms=10, level=True,
    )
    assert hybrid_ocr.verify_with_local_ocr(prose_ext, prose_ocr_ok)
    assert all(s.get("verified") for s in prose_ext["steps"])

    # Raw confidence 0.8496 must not round up to 0.850 and clear the threshold.
    merged = hybrid_ocr._merge_rows([("x = 4", 0.8496, (0, 0, 100, 50), 0.0)], 500, 500)
    assert merged[0].conf < 0.85
    assert not hybrid_ocr.can_shortcut_ocr_pass(hybrid_ocr.OcrPass(rows=merged, engine="rapidocr", elapsed_ms=5, level=True))

    # Low-confidence math row (0.45) must NOT pass even when surrounded by 0.99 printed rows.
    ocr_low_math = hybrid_ocr.OcrPass(
        rows=[
            hybrid_ocr.OcrRow("Question 1", 0.99, [0, 0, 500, 50]),
            hybrid_ocr.OcrRow("x = 4", 0.45, [0, 100, 200, 150]),
            hybrid_ocr.OcrRow("Show your work", 0.99, [0, 200, 500, 250]),
        ],
        engine="rapidocr", elapsed_ms=10, level=True,
    )
    assert not hybrid_ocr.verify_with_local_ocr(ext4, ocr_low_math)


# ─── 3. ai_usage.record + image byte tracking ───────────────────────────────

def test_ai_usage_record_works_and_avoids_double_counting_without_id_reuse_bug():
    import gc

    tracker = ai_usage.start()
    resp = SimpleNamespace(
        model="gpt-4o",
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
    )
    ai_usage.record("read_page", "gpt-4o", resp)
    # Calling record twice on the same response object must not double-count.
    ai_usage.record("read_page", "gpt-4o", resp)
    assert tracker.summary()["calls"] == 1

    # 20 distinct short-lived responses must all be counted even across GC (no id() reuse collapse).
    for _ in range(20):
        r = SimpleNamespace(model="gpt-4o", usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))
        ai_usage.record("step", "gpt-4o", r)
        del r
        gc.collect()
    assert tracker.summary()["calls"] == 21


def test_ai_usage_counts_inline_images():
    raw = b"\xff\xd8\xff" + b"a" * 3000
    b64 = base64.b64encode(raw).decode()
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "read"},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
    ]}]
    n, size = ai_usage._count_images(msgs)
    assert n == 1 and size == len(raw)


# ─── 4. Two-profile image encoding ──────────────────────────────────────────

def test_encode_for_vision_caps_page_without_upscaling_and_cuts_size():
    page = _synthetic_page(["12 + 15 = 27", "3x + 4 = 19", "x = 5"], w=1280, h=960)
    b64 = practice_engine.encode_for_vision(page)
    raw = base64.b64decode(b64)
    decoded = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    # Short side capped at 768, never upscaled to 1024+.
    assert min(decoded.shape[:2]) == 768
    assert max(decoded.shape[:2]) <= 1536
    # Verify real byte reduction vs old Q92 upscaled encoding.
    old_up = cv2.resize(page, (1365, 1024), interpolation=cv2.INTER_LANCZOS4)
    _, old_buf = cv2.imencode(".jpg", old_up, [cv2.IMWRITE_JPEG_QUALITY, 92])
    assert len(raw) < len(old_buf.tobytes()) * 0.45


def test_encode_crop_for_vision_magnifies_thin_line_crop():
    thin_crop = np.full((60, 400, 3), 245, np.uint8)
    cv2.putText(thin_crop, "47 + 38 = 85", (10, 45), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 2)
    b64 = practice_engine.encode_crop_for_vision(thin_crop)
    decoded = cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[0] >= 150  # magnified close to 160 px height


# ─── 5. Orientation cache fixes ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_orient_caches_positive_upright_and_invalidates_on_shape_change(monkeypatch):
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    osd_calls = 0

    def fake_osd(im):
        nonlocal osd_calls
        osd_calls += 1
        return im

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", fake_osd)
    monkeypatch.setattr(practice_engine, "_readability", lambda im: 6.0)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    landscape = np.full((600, 800, 3), 240, np.uint8)
    portrait = np.full((800, 600, 3), 240, np.uint8)

    await practice_engine.orient(landscape, "", "st-cache")
    await practice_engine.orient(landscape, "", "st-cache")
    assert osd_calls == 1  # second call hit upright cache and skipped OSD!

    # Portrait/landscape flip must invalidate the cache.
    await practice_engine.orient(portrait, "", "st-cache")
    assert osd_calls == 2

    # station_id None ("None") must never share a cache entry.
    await practice_engine.orient(landscape, "", None)
    await practice_engine.orient(landscape, "", "None")
    assert osd_calls == 4


@pytest.mark.asyncio
async def test_orient_keeps_cached_model_turn_when_tesseract_reads_zero_on_handwriting(monkeypatch):
    """Round 2 Should fix #1: cached model turn must not be dropped when Tesseract reads 0 on handwriting."""
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    model_calls = 0

    async def fake_model_rot(im, key):
        nonlocal model_calls
        model_calls += 1
        return 180

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", lambda im: im)
    monkeypatch.setattr(practice_engine, "_readability", lambda im: 0.0)  # Tesseract installed, reads 0 on handwriting
    monkeypatch.setattr(practice_engine, "_model_rotation", fake_model_rot)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    img = np.zeros((600, 800, 3), np.uint8)
    img[:20, :] = 255
    for _ in range(4):
        out = await practice_engine.orient(img, "sk-test", "st-hw")
        assert np.array_equal(out, cv2.rotate(img, cv2.ROTATE_180))
    assert model_calls == 2  # asked twice on capture 1, cached for captures 2-4!


@pytest.mark.asyncio
async def test_orient_invalidates_upright_cache_when_page_is_flipped_upside_down(monkeypatch):
    """Round 2 Should fix #2: flipping a previously upright page upside down must re-orient immediately."""
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    upright = np.zeros((600, 800, 3), np.uint8)
    upright[:20, :] = 255
    upside_down = cv2.rotate(upright, cv2.ROTATE_180)

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", lambda im: im)
    monkeypatch.setattr(practice_engine, "_readability", lambda im: 6.0 if np.array_equal(im, upright) else 0.0)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    assert np.array_equal(await practice_engine.orient(upright, "", "st-upflip"), upright)
    assert practice_engine._orient_cache["st-upflip"][0] == 0
    # Now user flips notebook 180 deg: upright cache must invalidate and rotate back upright.
    fixed = await practice_engine.orient(upside_down, "", "st-upflip")
    assert np.array_equal(fixed, upright)
    assert practice_engine._orient_cache["st-upflip"][0] == 180


@pytest.mark.asyncio
async def test_orient_does_not_cache_inconclusive_read(monkeypatch):
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    calls = 0

    def weak_reads(im):
        nonlocal calls
        calls += 1
        return 3.0  # >= 3 (no model call), but below _GOOD_WORDS (4.0) -> inconclusive

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", lambda im: im)
    monkeypatch.setattr(practice_engine, "_readability", weak_reads)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    img = np.full((600, 800, 3), 240, np.uint8)
    await practice_engine.orient(img, "", "st-weak")
    assert "st-weak" not in practice_engine._orient_cache


@pytest.mark.asyncio
async def test_retry_turned_caches_discovered_rotation(monkeypatch):
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    img = np.zeros((40, 100, 3), np.uint8)

    async def fake_extract(im, *a, **k):
        if im.shape[0] > im.shape[1]:
            return {"steps": [{"text": "3 + 13 = 16", "bbox": [10, 10, 90, 50]}], "overall_confidence": 0.9}
        return {"steps": [], "overall_confidence": 0.1, "empty_reason": "illegible"}

    monkeypatch.setattr(practice_engine, "extract_steps", fake_extract)
    monkeypatch.setattr(practice_engine, "verify_steps", AsyncMock(side_effect=lambda im, ext, *a, **k: ext))
    monkeypatch.setattr(practice_engine, "refine_bbox", lambda im, b: b)

    s = SimpleNamespace(openai_api_key="sk-x", practice_vision_model="gpt-4o", practice_verify_model="gpt-4o", practice_vision_zoom=False)
    bad = {"steps": [], "overall_confidence": 0.1, "empty_reason": "illegible"}
    ext, out = await practice_service._retry_turned(img, bad, "q", "Maths", s, cache_key="st-rot")
    assert ext["steps"] and out.shape[0] > out.shape[1]
    assert "st-rot" in practice_engine._orient_cache
    assert practice_engine._orient_cache["st-rot"][0] == 90


@pytest.mark.asyncio
async def test_orient_caches_applied_cardinal_rotation_not_zero(monkeypatch):
    """Must fix #3: when _rotate_cardinal turns a sideways photo 90 deg, the next capture stays upright."""
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    sideways = np.zeros((800, 600, 3), np.uint8)
    sideways[10:20, 10:20] = 255  # asymmetry marker

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", lambda im: cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE))
    monkeypatch.setattr(practice_engine, "_readability", lambda im: 6.0 if im.shape[:2] == (600, 800) else 0.0)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    first = await practice_engine.orient(sideways, "", "st-cardinal")
    second = await practice_engine.orient(sideways, "", "st-cardinal")
    assert first.shape[:2] == (600, 800)
    assert second.shape[:2] == (600, 800)
    assert practice_engine._orient_cache["st-cardinal"][0] == 90

    # Square image rotated 90 deg must also be detected as 90 (not 0).
    sq = np.zeros((400, 400, 3), np.uint8)
    sq[10:40, 10:80] = 255
    assert practice_engine._detect_applied_rotation(sq, cv2.rotate(sq, cv2.ROTATE_90_CLOCKWISE)) == 90
    assert practice_engine._detect_applied_rotation(sq, cv2.rotate(sq, cv2.ROTATE_90_COUNTERCLOCKWISE)) == 270


@pytest.mark.asyncio
async def test_retry_turned_composes_base_rotation_to_fix_stale_180(monkeypatch):
    """Must fix #4: stale 180 entry + 180 retry must compose to 0 (upright), not restart 180."""
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    raw_upright = np.zeros((60, 100, 3), np.uint8)
    raw_upright[:10, :] = 255
    turned_180 = cv2.rotate(raw_upright, cv2.ROTATE_180)

    async def fake_extract(im, *a, **k):
        if np.array_equal(im, raw_upright):
            return {"steps": [{"text": "3 + 13 = 16", "bbox": [10, 10, 90, 50]}], "overall_confidence": 0.9}
        return {"steps": [], "overall_confidence": 0.1, "empty_reason": "illegible"}

    monkeypatch.setattr(practice_engine, "extract_steps", fake_extract)
    monkeypatch.setattr(practice_engine, "verify_steps", AsyncMock(side_effect=lambda im, ext, *a, **k: ext))
    monkeypatch.setattr(practice_engine, "refine_bbox", lambda im, b: b)

    s = SimpleNamespace(openai_api_key="sk-x", practice_vision_model="gpt-4o", practice_verify_model="gpt-4o", practice_vision_zoom=False)
    bad = {"steps": [], "overall_confidence": 0.1, "empty_reason": "illegible"}
    ext, out = await practice_service._retry_turned(
        turned_180, bad, "q", "Maths", s, cache_key="st-stale", base_deg=180, raw_image=raw_upright,
    )
    assert ext["steps"] and np.array_equal(out, raw_upright)
    assert practice_engine._orient_cache["st-stale"][0] == 0


@pytest.mark.asyncio
async def test_orient_invalidates_stale_cached_turn_when_page_is_turned_back(monkeypatch):
    """Must fix #4: a cached 180 turn is re-checked and cleared if the notebook is now upright."""
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    upright = np.zeros((600, 800, 3), np.uint8)
    upright[:20, :] = 255
    practice_engine.cache_station_rotation("st-flip", 180, upright)

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", lambda im: im)
    monkeypatch.setattr(practice_engine, "_readability", lambda im: 6.0 if np.array_equal(im, upright) else 0.0)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    out = await practice_engine.orient(upright, "", "st-flip")
    assert np.array_equal(out, upright)
    assert practice_engine._orient_cache["st-flip"][0] == 0


# ─── 6. Shared client & provider switch ─────────────────────────────────────

def test_provider_switch_requires_explicit_models_for_non_openai():
    s_missing = Settings(_env_file=None, llm_provider="ollama", ollama_base_url="http://localhost:11434")
    assert llm_client.effective_chat_api_key(s_missing) == ""
    with pytest.raises(RuntimeError, match="LLM_VISION_MODEL"):
        llm_client.resolve_chat_model("gpt-4o", vision=True, settings=s_missing)

    s_ok = Settings(
        _env_file=None,
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        llm_vision_model="qwen2.5vl:7b",
        llm_text_model="qwen2.5:7b",
    )
    assert llm_client.effective_chat_api_key(s_ok) == "ollama"
    assert llm_client.resolve_chat_model("gpt-4o", vision=True, settings=s_ok) == "qwen2.5vl:7b"
    assert llm_client.resolve_chat_model("gpt-4.1-mini", vision=False, settings=s_ok) == "qwen2.5:7b"
    assert llm_client._chat_base_url(s_ok) == "http://localhost:11434/v1"

    s_gem = Settings(
        _env_file=None,
        llm_provider="gemini",
        llm_api_key="gem-key",
        llm_vision_model="gemini-2.5-flash",
        llm_text_model="gemini-2.5-flash",
    )
    assert llm_client.effective_chat_api_key(s_gem) == "gem-key"
    assert "generativelanguage.googleapis.com" in llm_client._chat_base_url(s_gem)

    # Production rejects ollama provider.
    s_prod_ollama = Settings(
        _env_file=None,
        environment="production",
        skip_auth=False,
        jwt_secret_key="x" * 40,
        allowed_origins="https://app.example",
        llm_provider="ollama",
    )
    with pytest.raises(RuntimeError, match="ollama"):
        validate_runtime_settings(s_prod_ollama)


@pytest.mark.asyncio
async def test_shared_client_pools_real_clients_and_pins_openai_services():
    pytest.importorskip("openai")
    await llm_client.close_all()
    s = Settings(
        _env_file=None,
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        llm_vision_model="qwen2.5vl:7b",
        llm_text_model="qwen2.5:7b",
        openai_api_key="sk-openai-real",
    )
    c1 = llm_client.get_chat_client(settings=s)
    c2 = llm_client.get_chat_client(settings=s)
    assert c1 is c2
    assert "localhost:11434" in str(c1.base_url)

    # OpenAI-pinned client (moderation/Whisper/TTS) ignores ollama base_url.
    o1 = llm_client.get_openai_client(settings=s)
    o2 = llm_client.get_openai_client(settings=s)
    assert o1 is o2 and o1 is not c1
    assert "api.openai.com" in str(o1.base_url)
    await llm_client.close_all()


def test_non_openai_provider_never_receives_openai_api_key_and_gemini_requires_key():
    """Must fix #6 (Round 1 & Round 2): OPENAI_API_KEY must never go to any non-OpenAI host."""
    s_gem_no_key = Settings(
        _env_file=None,
        llm_provider="gemini",
        openai_api_key="sk-openai-secret",
        llm_api_key="",
        llm_vision_model="gemini-2.5-flash",
        llm_text_model="gemini-2.5-flash",
    )
    assert llm_client.effective_chat_api_key(s_gem_no_key) == ""
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        llm_client.get_chat_client("sk-openai-secret", settings=s_gem_no_key)
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        validate_runtime_settings(s_gem_no_key)

    # Round 2 Must fix #1: default provider="openai" WITH non-OpenAI LLM_BASE_URL must NEVER leak OPENAI_API_KEY!
    s_openrouter = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_base_url="https://openrouter.ai/api/v1",
        openai_api_key="sk-openai-secret",
        llm_api_key="",
    )
    assert llm_client.effective_chat_api_key(s_openrouter) == ""
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        llm_client.get_chat_client("sk-openai-secret", settings=s_openrouter)
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        validate_runtime_settings(s_openrouter)

    # Reverse case: with BOTH LLM_API_KEY (openrouter) and OPENAI_API_KEY set, moderation uses OPENAI_API_KEY!
    s_both = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_base_url="https://openrouter.ai/api/v1",
        openai_api_key="sk-openai-real",
        llm_api_key="sk-or-chat-only",
    )
    assert llm_client.effective_chat_api_key(s_both) == "sk-or-chat-only"
    chat_c = llm_client.get_chat_client(settings=s_both)
    openai_c = llm_client.get_openai_client("sk-or-chat-only", settings=s_both)
    assert chat_c.api_key == "sk-or-chat-only" and "openrouter.ai" in str(chat_c.base_url)
    assert openai_c.api_key == "sk-openai-real" and "api.openai.com" in str(openai_c.base_url)


def test_openai_base_url_env_cannot_redirect_pinned_openai_client(monkeypatch):
    """Round 3 Should fix #1: process-level OPENAI_BASE_URL must not redirect OPENAI_API_KEY."""
    pytest.importorskip("openai")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openrouter.ai/api/v1")
    s = Settings(_env_file=None, llm_provider="openai", openai_api_key="sk-openai-real")
    c_chat = llm_client.get_chat_client(settings=s)
    c_pinned = llm_client.get_openai_client(settings=s)
    assert "api.openai.com" in str(c_chat.base_url)
    assert "api.openai.com" in str(c_pinned.base_url)

    # Explicit non-OpenAI base_url override must also never carry OPENAI_API_KEY.
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        llm_client.get_chat_client(base_url="https://explicit.invalid/v1", settings=s)


@pytest.mark.asyncio
async def test_buddy_chat_falls_back_to_canned_without_openai_moderation_key(client, db, monkeypatch):
    """Must fix #7: Buddy chat must never run unmoderated when only a non-OpenAI chat key is set."""
    from tests.test_family import V1, _four_question_world

    _, kid, _, _, _ = await _four_question_world(client, db)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "gem-key")
    monkeypatch.setenv("LLM_VISION_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("LLM_TEXT_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    get_settings.cache_clear()
    try:
        with patch.object(llm_client, "get_chat_client", side_effect=AssertionError("must not call unmoderated chat")):
            res = await client.post(
                f"{V1}/kid/children/{kid['id']}/buddy/chat",
                json={"mode": "chat", "messages": [{"role": "user", "content": "hi"}]},
            )
        assert res.status_code == 200
        assert res.json()["reply"]
    finally:
        monkeypatch.setenv("LLM_PROVIDER", "openai")
        monkeypatch.setenv("LLM_API_KEY", "")
        monkeypatch.setenv("LLM_VISION_MODEL", "")
        monkeypatch.setenv("LLM_TEXT_MODEL", "")
        get_settings.cache_clear()


def test_client_pool_weakkey_does_not_reuse_across_closed_event_loops():
    """Should fix #8: distinct sequential event loops must never share a closed-loop client."""
    pytest.importorskip("openai")
    s = Settings(_env_file=None, llm_provider="openai", openai_api_key="sk-loop-test")
    clients = []
    for _ in range(6):
        async def _grab():
            c = llm_client.get_chat_client(settings=s)
            await c.close()
            return c
        clients.append(asyncio.run(_grab()))
    assert len({id(c) for c in clients}) == 6


# ─── 7. WebP uploads on /attempts, JPEG/PNG-only on /scan ───────────────────

def test_webp_magic_bytes_and_media_helpers():
    img = _synthetic_page(["12 + 15 = 27"], w=640, h=480)
    ok, buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, 72])
    assert ok
    webp_bytes = buf.tobytes()
    assert is_webp(webp_bytes) and is_image(webp_bytes)
    assert image_media_type(webp_bytes) == "image/webp"
    assert image_extension(webp_bytes) == "webp"


@pytest.mark.asyncio
async def test_attempts_accepts_webp_and_photo_serves_webp_while_scan_rejects_webp(client, db, monkeypatch):
    from tests.test_family import V1, _four_question_world

    _, _, st, _, S = await _four_question_world(client, db)
    img = _synthetic_page(["12 + 15 = 27"], w=640, h=480)
    ok, buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, 72])
    assert ok
    webp_bytes = buf.tobytes()

    # Prevent background processing from overwriting the uploaded WebP in this transport test.
    monkeypatch.setattr("app.routers.practice._run_attempt_background", AsyncMock())
    res = await client.post(
        f"{V1}/practice-stations/{st.id}/attempts",
        headers=S,
        files={"image": ("page.webp", webp_bytes, "image/webp")},
        data={"fresh": "1"},
    )
    assert res.status_code == 202
    attempt_id = res.json()["attempt_id"]

    photo = await client.get(f"{V1}/practice-attempts/{attempt_id}/photo", headers=S)
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/webp"
    assert is_webp(photo.content)

    # /scan must still reject WebP when local_homework_scan is enabled.
    monkeypatch.setenv("LOCAL_HOMEWORK_SCAN", "true")
    get_settings.cache_clear()
    try:
        scan_res = await client.post(
            f"{V1}/practice-stations/{st.id}/scan",
            headers={**S, "Content-Type": "image/webp"},
            content=webp_bytes,
        )
        assert scan_res.status_code == 400
        assert scan_res.json()["error"] == "INVALID_IMAGE_TYPE"
    finally:
        monkeypatch.setenv("LOCAL_HOMEWORK_SCAN", "false")
        get_settings.cache_clear()


# ─── 8. Hybrid RapidOCR parallel verifier, shortcut, grounded boxes & zoom skip ──

@pytest.mark.asyncio
async def test_hybrid_ocr_skips_model_verify_and_grounds_boxes_without_refine(db, monkeypatch):
    monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "true")
    get_settings.cache_clear()
    try:
        attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
        fake_pass = hybrid_ocr.OcrPass(
            rows=[hybrid_ocr.OcrRow(text="47 + 58 = 105", conf=0.96, box=[110.0, 200.0, 620.0, 260.0], tilt_deg=0.4)],
            engine="rapidocr",
            elapsed_ms=85.0,
            level=True,
        )
        verify_mock = AsyncMock(side_effect=AssertionError("model verify_steps must be skipped when RapidOCR agrees"))
        refine_mock = patch.object(practice_engine, "refine_bbox", side_effect=AssertionError("refine_bbox must be skipped on grounded box"))
        validate = AsyncMock(return_value={
            "validation_status": "solved", "error_step_index": None, "misconception_code": None,
            "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None,
        })
        with patch.object(hybrid_ocr, "run_local_ocr", new=AsyncMock(return_value=fake_pass)), \
             patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value={
                 "steps": [{"text": "47 + 58 = 105", "bbox": [100, 100, 900, 300], "confidence": 0.92}],
                 "overall_confidence": 0.92, "empty_reason": "none",
             })), \
             patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
             patch.object(practice_engine, "verify_steps", new=verify_mock), \
             refine_mock, \
             patch.object(practice_service, "validate_step", new=validate):
            result = await practice_service.process_attempt(attempt.id, db)

        assert result.student_state == "solved"
        assert result.recognized_steps[0]["bbox"] == [110.0, 200.0, 620.0, 260.0]
        assert result.recognized_steps[0]["bbox_grounded"] is True
        assert result.recognized_steps[0]["verified"] is True
        assert result.latency_ms_breakdown["verified_by"] == "rapidocr"
        assert result.latency_ms_breakdown["ocr_lines"] == ["47 + 58 = 105"]
    finally:
        monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "false")
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_hybrid_ocr_disagreement_falls_back_to_model_never_accuses(db, monkeypatch):
    monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "true")
    get_settings.cache_clear()
    try:
        attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
        # RapidOCR misread "105" as "106", while GPT read "105". Disagreement must fall back to model verify, NOT fail!
        disagree_pass = hybrid_ocr.OcrPass(
            rows=[hybrid_ocr.OcrRow(text="47 + 58 = 106", conf=0.92, box=[110.0, 200.0, 620.0, 260.0], tilt_deg=0.5)],
            engine="rapidocr",
            elapsed_ms=90.0,
            level=True,
        )
        verify_mock = AsyncMock(side_effect=lambda im, ext, *a, **k: ext)
        validate = AsyncMock(return_value={
            "validation_status": "solved", "error_step_index": None, "misconception_code": None,
            "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None,
        })
        with patch.object(hybrid_ocr, "run_local_ocr", new=AsyncMock(return_value=disagree_pass)), \
             patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value={
                 "steps": [{"text": "47 + 58 = 105", "bbox": [100, 100, 900, 300], "confidence": 0.92}],
                 "overall_confidence": 0.92, "empty_reason": "none",
             })), \
             patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
             patch.object(practice_engine, "verify_steps", new=verify_mock), \
             patch.object(practice_service, "validate_step", new=validate):
            result = await practice_service.process_attempt(attempt.id, db)

        assert verify_mock.await_count == 1
        assert result.student_state == "solved"
    finally:
        monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "false")
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_hybrid_ocr_unchanged_page_shortcut_makes_zero_vision_calls(db, monkeypatch):
    monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "true")
    get_settings.cache_clear()
    try:
        from app.models.practice_attempt import PracticeAttempt

        first, _ = await _make_solvable_attempt(db, station_status="capturing")
        first.status = "complete"
        first.student_state = "stuck"
        first.validation_status = "arithmetic_slip"
        first.validation_reason_code = "wrong_sum"
        first.error_step_index = 0
        first.recognized_steps = [{"text": "47 + 58 = 103", "bbox": [100, 200, 600, 260], "confidence": 0.9}]
        first.hint_level = 1
        first.hint_text = "Check the ones place again."
        first.recognized_steps = [{
            "text": "47 + 58 = 103", "bbox": [100, 200, 600, 260], "confidence": 0.9,
            "mark": {"box": [500, 200, 590, 260], "kind": "exact", "token": "103"},
        }]
        first.latency_ms_breakdown = {"ocr_lines": ["47 + 58 = 103"], "verified_by": "rapidocr"}
        await db.commit()

        second = PracticeAttempt(
            question_id=first.question_id, session_id=first.session_id, station_id=first.station_id,
            attempt_no=first.attempt_no + 1, input_type="image", image_path=first.image_path, status="processing",
        )
        db.add(second)
        await db.commit()

        # Page shifted down from y=200 to y=700; shortcut must strip old mark and use new OCR box!
        same_ocr = hybrid_ocr.OcrPass(
            rows=[hybrid_ocr.OcrRow(text="47+58=103", conf=0.94, box=[120.0, 700.0, 620.0, 760.0], tilt_deg=0.0)],
            engine="rapidocr", elapsed_ms=70.0, level=True,
        )
        extract_boom = AsyncMock(side_effect=AssertionError("extract_steps must not be called on unchanged OCR page"))
        with patch.object(hybrid_ocr, "run_local_ocr", new=AsyncMock(return_value=same_ocr)), \
             patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
             patch.object(practice_engine, "extract_steps", new=extract_boom):
            res = await practice_service.process_attempt(second.id, db)

        assert res.status == "complete"
        assert res.student_state == "stuck"
        assert res.hint_text == "Check the ones place again."
        assert res.validation_reason_code == "no_new_work_since_last_capture"
        assert res.latency_ms_breakdown["hybrid_shortcut"] == "unchanged_ocr"
        # Must fix #5: old mark stripped and bbox updated to the new photo's OCR coordinates.
        assert "mark" not in res.recognized_steps[0]
        assert res.recognized_steps[0]["bbox"] == [120.0, 700.0, 620.0, 760.0]

        # Must fix #1: fresh=True (child tapped Check) MUST bypass the local OCR shortcut!
        third = PracticeAttempt(
            question_id=first.question_id, session_id=first.session_id, station_id=first.station_id,
            attempt_no=second.attempt_no + 1, input_type="image", image_path=first.image_path, status="processing",
            latency_ms_breakdown={"fresh": True},
        )
        db.add(third)
        await db.commit()
        extract_ok = AsyncMock(return_value={
            "steps": [{"text": "47 + 58 = 105", "bbox": [100, 200, 600, 260], "confidence": 0.95}],
            "overall_confidence": 0.95, "empty_reason": "none",
        })
        validate_ok = AsyncMock(return_value={
            "validation_status": "solved", "error_step_index": None, "misconception_code": None,
            "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None,
        })
        with patch.object(hybrid_ocr, "run_local_ocr", new=AsyncMock(return_value=same_ocr)), \
             patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
             patch.object(practice_engine, "extract_steps", new=extract_ok), \
             patch.object(practice_engine, "verify_steps", new=AsyncMock(side_effect=lambda im, ext, *a, **k: ext)), \
             patch.object(practice_service, "validate_step", new=validate_ok):
            res3 = await practice_service.process_attempt(third.id, db)

        assert extract_ok.await_count == 1
        assert res3.student_state == "solved"

        # Must fix #1: low-confidence OCR row (0.30) must NOT trigger shortcut even when fresh=False.
        fourth = PracticeAttempt(
            question_id=first.question_id, session_id=first.session_id, station_id=first.station_id,
            attempt_no=third.attempt_no + 1, input_type="image", image_path=first.image_path, status="processing",
        )
        db.add(fourth)
        await db.commit()
        low_ocr = hybrid_ocr.OcrPass(
            rows=[hybrid_ocr.OcrRow(text="47 + 58 = 103", conf=0.30, box=[100.0, 200.0, 600.0, 260.0], tilt_deg=0.0)],
            engine="rapidocr", elapsed_ms=50.0, level=True,
        )
        extract_ok.reset_mock()
        with patch.object(hybrid_ocr, "run_local_ocr", new=AsyncMock(return_value=low_ocr)), \
             patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
             patch.object(practice_engine, "extract_steps", new=extract_ok), \
             patch.object(practice_engine, "verify_steps", new=AsyncMock(side_effect=lambda im, ext, *a, **k: ext)), \
             patch.object(practice_service, "validate_step", new=validate_ok):
            await practice_service.process_attempt(fourth.id, db)
        assert extract_ok.await_count == 1
    finally:
        monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "false")
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_webp_to_jpeg_orientation_commits_new_path_before_deleting_old_blob(db):
    """Must fix #8: DB must commit the new JPEG path before deleting the old WebP upload."""
    from app.services import storage_service as ss

    attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
    img = _synthetic_page(["12 + 15 = 27"], w=640, h=480)
    ok, buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, 72])
    assert ok
    webp_path = await ss.save_practice_attempt_image(attempt.session_id, str(attempt.id), buf.tobytes())
    assert webp_path.endswith(".webp")
    attempt.image_path = webp_path
    await db.commit()

    events: list[str] = []
    orig_commit = db.commit
    orig_delete = ss.delete_blob

    async def track_commit():
        if attempt.image_path and attempt.image_path.endswith(".jpg"):
            events.append("commit_jpg")
        return await orig_commit()

    async def track_delete(path):
        events.append(f"delete:{path.split('.')[-1]}")
        return await orig_delete(path)

    rotated_img = cv2.rotate(img, cv2.ROTATE_180)
    validate = AsyncMock(return_value={
        "validation_status": "solved", "error_step_index": None, "misconception_code": None,
        "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None,
    })
    with patch.object(db, "commit", side_effect=track_commit), \
         patch.object(ss, "delete_blob", side_effect=track_delete), \
         patch.object(practice_engine, "orient", new=AsyncMock(return_value=rotated_img)), \
         patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value={
             "steps": [{"text": "12 + 15 = 27", "bbox": [100, 100, 500, 200], "confidence": 0.95}],
             "overall_confidence": 0.95, "empty_reason": "none",
         })), \
         patch.object(practice_engine, "verify_steps", new=AsyncMock(side_effect=lambda im, ext, *a, **k: ext)), \
         patch.object(practice_service, "validate_step", new=validate):
        await practice_service.process_attempt(attempt.id, db)

    assert "commit_jpg" in events and "delete:webp" in events
    assert events.index("commit_jpg") < events.index("delete:webp")


@pytest.mark.asyncio
async def test_mark_mistake_skips_straighten_and_ground_step_when_box_is_grounded(monkeypatch):
    img = _synthetic_page(["84 - 29 = 65"], w=1000, h=420)
    step = {"text": "84 - 29 = 65", "bbox": [100.0, 250.0, 700.0, 480.0], "bbox_grounded": True, "bbox_level": True}
    q = SimpleNamespace(text="What is 84 - 29?", final_answer={"text": "55"})
    val = {"validation_status": "arithmetic_slip", "reason_code": "wrong_sum"}

    straighten_boom = AsyncMock(side_effect=AssertionError("straighten should be skipped for grounded level upright step"))
    ground_boom = AsyncMock(side_effect=AssertionError("_ground_step should be skipped for grounded step"))
    pinpoint_mock = AsyncMock(return_value={"box": [550.0, 260.0, 680.0, 470.0], "kind": "exact", "token": "65"})

    with patch.object(practice_engine, "straighten", new=straighten_boom), \
         patch.object(practice_service, "_ground_step", new=ground_boom), \
         patch.object(error_mark, "pinpoint", new=pinpoint_mock):
        mark = await practice_service._mark_mistake(
            img, step, q, val, "sk-test", "gpt-4o", steps=[step], idx=0, upright=True, use_local_ocr=True,
        )

    assert mark == {"box": [550.0, 260.0, 680.0, 470.0], "kind": "exact", "token": "65"}
    assert pinpoint_mock.await_count == 1


@pytest.mark.asyncio
async def test_zoom_retry_skipped_when_zoom_halves_empty(db):
    attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
    # Small image (default 640x480 in fixture) -> zoom_halves returns [].
    extract_mock = AsyncMock(return_value={
        "steps": [{"text": "47+58=105", "bbox": [100, 100, 900, 300], "confidence": 0.5}],
        "overall_confidence": 0.5, "empty_reason": "none",
    })
    validate = AsyncMock(return_value={
        "validation_status": "solved", "error_step_index": None, "misconception_code": None,
        "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None,
    })
    with patch.object(practice_engine, "extract_steps", new=extract_mock), \
         patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
         patch.object(practice_engine, "verify_steps", new=AsyncMock(side_effect=lambda im, ext, *a, **k: ext)), \
         patch.object(practice_service, "validate_step", new=validate):
        await practice_service.process_attempt(attempt.id, db)

    assert extract_mock.await_count == 1  # zoom retry was skipped because zoom_halves returned []


@pytest.mark.asyncio
async def test_zoom_replacement_clears_stale_local_verified_metadata(db, monkeypatch):
    """When zoomed extraction wins without local OCR agreement, verified_by must be cleared."""
    monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "true")
    get_settings.cache_clear()
    try:
        attempt, _ = await _make_solvable_attempt(db, station_status="capturing")
        tall = _synthetic_page(["47+58=105"], w=1200, h=1400)
        ok, buf = cv2.imencode(".jpg", tall, [cv2.IMWRITE_JPEG_QUALITY, 80])
        assert ok
        stale_ocr = hybrid_ocr.OcrPass(
            rows=[hybrid_ocr.OcrRow("47+58=103", 0.96, [100.0, 200.0, 600.0, 260.0], 0.0)],
            engine="rapidocr", elapsed_ms=40.0, level=True,
        )
        extract_mock = AsyncMock(side_effect=[
            {"steps": [{"text": "47+58=103", "bbox": [100, 200, 600, 260], "confidence": 0.5}],
             "overall_confidence": 0.5, "empty_reason": "none"},
            {"steps": [{"text": "47+58=105", "bbox": [100, 200, 600, 260], "confidence": 0.95}],
             "overall_confidence": 0.95, "empty_reason": "none"},
        ])
        validate = AsyncMock(return_value={
            "validation_status": "solved", "error_step_index": None, "misconception_code": None,
            "reason_code": "correct_final_answer", "confidence": 1.0, "source": "cloud", "column_hint": None,
        })
        with patch.object(hybrid_ocr, "run_local_ocr", new=AsyncMock(return_value=stale_ocr)), \
             patch.object(practice_engine, "orient", new=AsyncMock(side_effect=lambda im, *a, **k: im)), \
             patch.object(practice_engine, "extract_steps", new=extract_mock), \
             patch.object(practice_engine, "verify_steps", new=AsyncMock(side_effect=lambda im, ext, *a, **k: ext)), \
             patch.object(practice_service, "validate_step", new=validate):
            res = await practice_service.process_attempt(attempt.id, db, image_bytes=buf.tobytes())

        assert res.student_state == "solved"
        assert "verified_by" not in (res.latency_ms_breakdown or {})
    finally:
        monkeypatch.setenv("PRACTICE_HYBRID_OCR_ENABLED", "false")
        get_settings.cache_clear()


def test_local_ocr_timeout_falls_back_cleanly():
    import time

    class SlowEngine:
        name = "slow"

        def read(self, img):
            time.sleep(0.3)
            return []

    img = _synthetic_page(["12 + 15 = 27"], w=640, h=480)
    res = asyncio.run(hybrid_ocr.run_local_ocr(img, timeout_sec=0.05, engine=SlowEngine()))
    assert res is None
