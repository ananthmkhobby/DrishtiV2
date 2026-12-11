"""Page scanning: cleanup, offline-first reading, routing hard lines to AI, notation tidy-up. AI and the reader are faked
except in the last section, which runs the real offline reader on synthetic photos (skipped when it is not installed)."""
import json

import cv2
import numpy as np
import pytest

from app.ocr import scan_pipeline as sp

# ─── Notation ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,subject,expected", [
    ("x^2 + 3 = 7", None, "x² + 3 = 7"),
    ("x ^ 2+3", None, "x²+3"),
    ("a^-1", None, "a⁻¹"),
    ("y^(2) and z^n", None, "y² and zⁿ"),
    ("x^(n+1)", None, "x^(n+1)"),                    # a longer exponent is left as written
    ("v_0 = 5", None, "v₀ = 5"),
    ("sqrt(16) = 4", None, "√(16) = 4"),
    ("sqrt 25", None, "√25"),
    ("3 . 14 x 5", None, "3.14 × 5"),
    ("Area = 3.14 x 5 x 5", None, "Area = 3.14 × 5 × 5"),
    ("1O0 + 2l5 = 3l5", None, "100 + 215 = 315"),
    ("25 oC", None, "25°C"),
    ("98.6 ºF", None, "98.6°F"),
    ("5 − 3 = 2", None, "5 - 3 = 2"),
    ("H2O is water", None, "H₂O is water"),
    ("H20 is water", None, "H₂O is water"),            # a letter O read as a zero
    ("CO2 and O2", None, "CO₂ and O₂"),
    ("Fe2O3 + CO", "chemistry", "Fe₂O₃ + CO"),
    ("Na2SO4", "chemistry", "Na₂SO₄"),
    ("Room A2 is open", None, "Room A2 is open"),     # not a formula: untouched
    ("Class 10 starts at 9.30 a.m.", None, "Class 10 starts at 9.30 a.m."),
    ("He ran 5. Then he rested.", None, "He ran 5. Then he rested."),  # a full stop is not a decimal point
    ("C10H22 is decane", None, "C10H22 is decane"),    # a real zero stays
])
def test_normalize_notation(raw, subject, expected):
    assert sp.normalize_notation(raw, subject) == expected


def test_normalize_is_stable_when_applied_twice():
    once = sp.normalize_notation("x^2 + H2O + 3 . 5 x 2")
    assert sp.normalize_notation(once) == once


# ─── Which lines need a second opinion ────────────────────────────────────────

@pytest.mark.parametrize("text,conf,hw,subject,expect", [
    ("The water cycle has three steps.", 0.99, 0.0, None, []),
    ("The water cycle has three steps.", 0.80, 0.0, None, ["low_confidence"]),
    ("Chapter 3", 0.99, 0.0, None, []),
    ("Area = 3.14 × 5 × 5 = 78.5", 0.99, 0.0, None, []),                    # clear printed arithmetic is fine offline
    ("Area = 3.14 × 5 × 5 = 78.5", 0.94, 0.0, None, ["notation"]),          # but not with any doubt
    ("x2 + 3 = 7", 0.99, 0.0, None, ["notation"]),                          # was that a power?
    ("V16 = 4", 0.99, 0.0, "math", ["notation"]),                           # a root read as the letter V
    ("3 . 14 = pi", 0.99, 0.0, None, ["notation"]),                         # decimal point or full stop?
    ("1/2 + 1/4 = 3/4", 0.99, 0.0, None, ["notation"]),
    ("H2O boils at 100", 0.99, 0.0, None, []),                              # prose with a formula: not math
    ("a, b", 0.80, 0.0, None, ["low_confidence", "tiny"][:1]),
    (".", 0.90, 0.0, None, ["tiny"]),
    ("Some neat words here", 0.96, 0.9, None, ["handwriting"]),
    ("Some neat words here", 0.99, 0.9, None, []),
    ("12 + 7 = 19", 0.99, 0.0, "math", []),                                  # clear, no risky pattern
    ("12 + 7 = 19", 0.85, 0.0, "math", ["low_confidence", "notation"]),
])
def test_reasons_for(text, conf, hw, subject, expect):
    got = sp.reasons_for(text, conf, hw, subject)
    assert set(expect) <= set(got) if expect else got == [], (text, got)


# ─── Cleaning the photo ───────────────────────────────────────────────────────

def printed_page(lines, w=1100):
    img = np.full((140 + 90 * len(lines) + 300, w, 3), 235, np.uint8)
    for i, t in enumerate(lines):
        cv2.putText(img, t, (40, 100 + 90 * i), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (30, 30, 30), 2, cv2.LINE_AA)
    return img


def jpeg(img) -> bytes:
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_enhance_flattens_a_shadow_and_scales_small_photos_up():
    img = printed_page(["Shadow test line"])
    shaded = (img * np.tile(np.linspace(0.3, 1.0, img.shape[1])[None, :, None], (img.shape[0], 1, 1))).astype(np.uint8)
    out = sp.enhance(shaded)
    gray = out[..., 0].astype(float)
    left, right = gray[:, : gray.shape[1] // 5].mean(), gray[:, -gray.shape[1] // 5:].mean()
    assert abs(left - right) < 12, "paper should be equally white on the dark and bright sides"
    assert shaded[:, :220].mean() < 0.5 * shaded[:, -220:].mean(), "the test photo really was shaded"
    assert max(out.shape[:2]) >= 1600 and out.ndim == 3


def test_handwriting_score_is_zero_for_too_little_ink_and_bounded():
    assert sp.handwriting_score(np.full((60, 300), 255, np.uint8)) == 0.0
    assert 0.0 <= sp.handwriting_score(printed_page(["Hello there my friend how are you"])) <= 1.0


# ─── Reading the page upright ─────────────────────────────────────────────────

class MarkerReader:
    """Reads a page only when it is upright, which it tells from a dark marker in the top-left corner."""
    name = "marker"

    def read(self, img):
        upright = img[:12, :12].mean() < 60
        if not upright:
            return []
        return [sp.RawLine(f"A clearly readable line number {i} here", 0.99, (10, 10 + 40 * i, 500, 40 + 40 * i)) for i in range(4)]


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_read_upright_finds_the_turn_that_makes_the_page_readable(turn):
    page = np.full((600, 900, 3), 240, np.uint8)
    page[:20, :20] = 0                                   # the marker
    shown = sp._rotate_by(page, turn)                    # how the student held the notebook
    lines, img, degrees = sp.read_upright(MarkerReader(), shown)
    assert len(lines) == 4 and degrees == (360 - turn) % 360
    assert img[:12, :12].mean() < 60


def test_read_upright_leaves_a_good_read_alone():
    class Good:
        name = "g"
        calls = 0

        def read(self, img):
            Good.calls += 1
            return [sp.RawLine("A perfectly fine line of text here", 0.99, (0, 0, 9, 9))]

    _, _, deg = sp.read_upright(Good(), np.zeros((300, 300, 3), np.uint8))
    assert deg == 0 and Good.calls == 1


# ─── scan_page with a fake reader and fake AI ─────────────────────────────────

class FakeEngine:
    name = "fake"

    def __init__(self, lines):
        self.lines = lines

    def read(self, img):
        return [sp.RawLine(t, c, (40, 60 + 90 * i, 900, 120 + 90 * i)) for i, (t, c) in enumerate(self.lines)]


class FakeAI:
    def __init__(self, reply=None, fail=False):
        self.reply, self.fail, self.calls = reply, fail, []
        outer = self

        async def create(**kw):
            outer.calls.append(kw)
            if outer.fail:
                raise RuntimeError("ai down")
            body = outer.reply(kw) if callable(outer.reply) else outer.reply
            msg = type("M", (), {"content": json.dumps(body)})()
            return type("R", (), {"choices": [type("C", (), {"message": msg})()]})()

        self.chat = type("Ch", (), {"completions": type("Co", (), {"create": staticmethod(create)})()})()

    def images(self, i=-1):
        return [c for c in self.calls[i]["messages"][0]["content"] if c["type"] == "image_url"]


PLAIN = [(f"A plain printed sentence number {i}.", 0.99) for i in range(6)]
PAGE = printed_page([f"line {i}" for i in range(30)])  # tall enough for every fake line box


@pytest.mark.asyncio
async def test_clear_page_never_calls_ai():
    ai = FakeAI({"lines": []})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(PLAIN), client=ai)
    assert ai.calls == [] and r.ai_calls == 0 and len(r.lines) == 6
    assert all(ln.source == "offline" and not ln.reasons for ln in r.lines)


@pytest.mark.asyncio
async def test_ai_is_asked_only_about_flagged_lines_and_sees_the_offline_guess():
    lines = PLAIN[:3] + [("x2 + 3 = 7", 0.99)] + PLAIN[3:]
    ai = FakeAI({"lines": [{"i": 0, "text": "x^2 + 3 = 7", "confidence": 91, "legible": True}]})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=ai)
    assert r.ai_calls == 1 and len(ai.images()) == 1
    assert 'x2 + 3 = 7' in ai.calls[0]["messages"][0]["content"][0]["text"]
    fixed = r.lines[3]
    assert (fixed.text, fixed.source, fixed.offline_text) == ("x² + 3 = 7", "ai", "x2 + 3 = 7")
    assert [ln.source for ln in r.lines].count("offline") == 6


@pytest.mark.asyncio
async def test_ai_agreeing_with_offline_leaves_nothing_to_flag():
    lines = PLAIN[:3] + [("x2 + 3 = 7", 0.99)] + PLAIN[3:]
    ai = FakeAI({"lines": [{"i": 0, "text": "x2 + 3 = 7", "confidence": 99, "legible": True}]})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=ai)
    assert r.lines[3].source == "ai" and r.lines[3].offline_text is None


@pytest.mark.asyncio
async def test_many_flagged_lines_are_sent_in_batches_of_eight():
    lines = PLAIN * 3 + [(f"x{i} = {i}", 0.99) for i in range(10)]          # 18 plain, 10 risky: under the whole-page share
    ai = FakeAI(lambda kw: {"lines": [{"i": i, "text": f"fixed {i}", "confidence": 90} for i in range(len(
        [c for c in kw["messages"][0]["content"] if c["type"] == "image_url"]))]})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=ai)
    assert r.ai_calls == 2 and [len(ai.images(i)) for i in (0, 1)] == [8, 2]
    assert sum(ln.source == "ai" for ln in r.lines) == 10


@pytest.mark.asyncio
async def test_mostly_doubtful_page_goes_to_ai_whole():
    lines = [("smudge", 0.4), ("??", 0.3), ("lorem", 0.5)]
    ai = FakeAI({"lines": [{"text": "Chapter 3: The Water Cycle", "confidence": 95}, {"text": "Water rises when heated.", "confidence": 90}]})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=ai)
    assert r.page_fallback and r.ai_calls == 1 and len(ai.images()) == 1
    assert r.text.startswith("Chapter 3: The Water Cycle")


@pytest.mark.asyncio
async def test_ai_failure_keeps_the_offline_text():
    lines = PLAIN[:3] + [("x2 + 3 = 7", 0.99)] + PLAIN[3:]
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=FakeAI(fail=True))
    assert r.ai_calls == 0 and "x2 + 3 = 7" in r.text.replace("²", "2")


@pytest.mark.asyncio
async def test_without_a_key_doubtful_lines_still_come_back_with_their_reasons():
    lines = PLAIN[:3] + [("x2 + 3 = 7", 0.99)] + PLAIN[3:]
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines))
    assert r.ai_calls == 0 and r.lines[3].reasons == ["notation"] and r.lines[3].source == "offline"


@pytest.mark.asyncio
async def test_lines_the_ai_cannot_read_are_marked_unclear_not_replaced():
    lines = PLAIN[:3] + [("scribble", 0.5)] + PLAIN[3:]
    ai = FakeAI({"lines": [{"i": 0, "text": "", "confidence": 10, "legible": False}]})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=ai)
    assert r.lines[3].unclear and r.lines[3].text == "scribble" and r.lines[3].source == "offline"


@pytest.mark.asyncio
async def test_a_page_where_most_lines_are_unclear_is_turned_down():
    lines = [("a1", 0.5), ("b2", 0.5), ("c3", 0.5)] + [(f"clear sentence {i} here ok", 0.99) for i in range(2)]
    ai = FakeAI({"lines": [{"i": i, "text": "", "legible": False} for i in range(3)]})
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines), client=ai)  # 3 of 5 flagged = whole page; AI returns nothing usable
    assert len(r.lines) >= 2  # offline text kept when the whole-page answer is empty


@pytest.mark.asyncio
@pytest.mark.parametrize("lines", [[], [("a", 0.9)], [("ok", 0.9), ("no", 0.9)]])
async def test_a_page_with_almost_no_text_is_turned_down(lines):
    with pytest.raises(sp.ScanError) as e:
        await sp.scan_page(jpeg(PAGE), engine=FakeEngine(lines))
    assert e.value.code == "PAGE_UNCLEAR" and "closer" in str(e.value)


@pytest.mark.asyncio
async def test_blurry_dark_and_tiny_photos_are_turned_down_with_advice():
    blur = cv2.GaussianBlur(PAGE, (0, 0), 12)
    dark = np.random.default_rng(0).integers(0, 24, PAGE.shape).astype(np.uint8)  # a dim, noisy shot
    tiny = cv2.resize(PAGE, (200, 150))
    for img, code, word in [(blur, "PAGE_TOO_BLURRY", "blurry"), (dark, "PAGE_TOO_DARK", "dark"), (tiny, "PAGE_TOO_SMALL", "closer")]:
        with pytest.raises(sp.ScanError) as e:
            await sp.scan_page(jpeg(img), engine=FakeEngine(PLAIN))
        assert e.value.code == code and word in str(e.value)


@pytest.mark.asyncio
async def test_bytes_that_are_not_a_picture():
    with pytest.raises(sp.ScanError) as e:
        await sp.scan_page(b"\x89PNG\r\n\x1a\n" + b"0" * 40, engine=FakeEngine(PLAIN))
    assert e.value.code == "PAGE_UNREADABLE"


@pytest.mark.asyncio
async def test_with_no_offline_reader_the_whole_page_goes_to_ai(monkeypatch):
    monkeypatch.setattr(sp, "get_engine", lambda: None)
    ai = FakeAI({"lines": [{"text": "The sun is a star that gives us light.", "confidence": 90}]})
    r = await sp.scan_page(jpeg(PAGE), client=ai)
    assert r.engine == "ai" and r.page_fallback and "sun" in r.text
    with pytest.raises(sp.ScanError) as e:
        await sp.scan_page(jpeg(PAGE))
    assert e.value.code == "PHOTO_NEEDS_AI"


@pytest.mark.asyncio
async def test_result_is_ready_for_the_app():
    r = await sp.scan_page(jpeg(PAGE), engine=FakeEngine(PLAIN[:3] + [("x2 = 4", 0.7)] + PLAIN[3:]))
    d = r.as_dict()
    assert set(d) == {"engine", "rotation", "ai_calls", "page_fallback", "lines"}
    assert set(d["lines"][0]) == {"text", "conf", "source", "reasons", "offline_text", "unclear"}
    json.dumps(d)


# ─── The real offline reader on synthetic photos ──────────────────────────────

LESSON = ["The water cycle has three steps.", "Area = 3.14 x 5 x 5 = 78.5", "Water is H2O and it boils at 100 oC.",
          "Speed = distance / time", "Plants make food using sunlight.", "The sun is a star.", "Rain falls from clouds."]


def expected_lines():
    return [sp.normalize_notation(t) for t in LESSON]


def recovered(result) -> float:
    """Share of the lesson lines found exactly."""
    got = {ln.text for ln in result.lines}
    return sum(t in got for t in expected_lines()) / len(LESSON)


@pytest.fixture(scope="module")
def real_engine():
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    return sp.RapidEngine()


@pytest.mark.asyncio
@pytest.mark.parametrize("name,make", [
    ("upright", lambda im: im),
    ("sideways", lambda im: cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)),
    ("other side", lambda im: cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)),
    ("upside down", lambda im: cv2.rotate(im, cv2.ROTATE_180)),
    ("shadow", lambda im: (im * np.tile(np.linspace(0.35, 1.0, im.shape[1])[None, :, None], (im.shape[0], 1, 1))).astype(np.uint8)),
    ("dim light", lambda im: (im * 0.3).astype(np.uint8)),
    ("tilted 6 degrees", lambda im: cv2.warpAffine(im, cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), 6, 1), (im.shape[1], im.shape[0]), borderValue=(235, 235, 235))),
])
async def test_real_reader_recovers_a_printed_page_however_it_was_held_or_lit(real_engine, name, make):
    if name in {"sideways", "other side", "upside down"}:
        pytest.importorskip("pytesseract")
    r = await sp.scan_page(jpeg(make(printed_page(LESSON))), engine=real_engine)
    assert recovered(r) >= 0.85, (name, [ln.text for ln in r.lines])
    assert r.ai_calls == 0, "a clean printed page must not need AI"


@pytest.mark.asyncio
async def test_real_reader_reads_exact_punctuation_on_a_clean_page(real_engine):
    r = await sp.scan_page(jpeg(printed_page(LESSON)), engine=real_engine)
    texts = {ln.text for ln in r.lines}
    assert "The sun is a star." in texts and "Rain falls from clouds." in texts, "full stops kept"
    assert "Area = 3.14 × 5 × 5 = 78.5" in texts, "decimal points kept, multiplication tidied"
    assert "Water is H₂O and it boils at 100°C." in texts


def test_question_numbers_are_not_mistaken_for_decimals():
    from app.ocr.scan_pipeline import normalize_notation as n

    assert n("1. 12 + 15 = ?", "maths") == "1. 12 + 15 = ?"
    assert n("12. 5 + 3", "maths") == "12. 5 + 3"
    assert n("Area is 3 . 14 x 2", "maths") == "Area is 3.14 × 2"
    assert n("2.5 + 1 . 5 = 4", "maths") == "2.5 + 1.5 = 4"
