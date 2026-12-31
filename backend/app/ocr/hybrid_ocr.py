"""
Hybrid offline OCR (RapidOCR) helpers for the live guided-practice pipeline.

RapidOCR never grades a child's handwriting alone by default (synthetic testing showed
fragmented column sums like "47 / +38 / 85" can cause false accusations when fed directly
to deterministic checks). Instead, RapidOCR runs alongside vision extraction to:
  1. Act as a zero-cost, zero-bandwidth blind second reader in verify_steps (skipping the
     full-page gpt-4o blind read only when every numeric step is matched row-by-row in order
     at high per-row confidence with exact digits, signs, symbols and variables).
  2. Supply tight, pixel-grounded bounding boxes for matched steps (skipping refine_bbox
     expansion and skipping locate_lines / upright_degrees / _ground_step vision calls in
     _mark_mistake when the page is upright and level).
  3. Detect unchanged pages locally on non-forced auto-captures (comparing high-confidence
     RapidOCR rows against a prior RapidOCR-verified attempt with exact digit/symbol matching).

Runs on a dedicated single-worker executor so timed-out OCR calls never pile up or starve
the shared default thread pool. Any timeout, busy worker, missing engine, or disagreement
falls back cleanly to the model path — local OCR disagreement alone never flags a child's work.
"""
from __future__ import annotations

import asyncio
import difflib
import logging
import math
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from app.ocr import scan_pipeline

logger = logging.getLogger(__name__)

_MIN_LOCAL_VERIFY_ROW_CONF = 0.85
_MIN_SHORTCUT_ROW_CONF = 0.85
_LEVEL_MAX_DEG = 3.5

# Harmless formatting quotes ignored when comparing math/symbolic lines (keep ASCII `'` and
# Unicode primes ′/″/‴ for derivatives like f'(x) != f(x) and x′ != x, plus semicolons and
# interior commas like f(a,b) != f(ab) and A={a,b} != A={ab}). Everything else non-space
# (case-sensitive letters, Unicode numbers, operators, symbols, combining marks, and spaces
# between two digits) is kept IN EXACT WRITTEN ORDER.
_IGNORED_QUOTES = frozenset('"“”‘`')
_MATH_PUNCT = frozenset("+-*/=^<>%!:()[]{}'\u2032\u2033\u2034\u2016\\\u2030")
_SUP_MAP = {
    "⁰": "^0", "¹": "^1", "²": "^2", "³": "^3", "⁴": "^4",
    "⁵": "^5", "⁶": "^6", "⁷": "^7", "⁸": "^8", "⁹": "^9",
    "⁺": "^+", "⁻": "^-", "ⁿ": "^n",
}
_SUB_MAP = {
    "₀": "_0", "₁": "_1", "₂": "_2", "₃": "_3", "₄": "_4",
    "₅": "_5", "₆": "_6", "₇": "_7", "₈": "_8", "₉": "_9",
}
_SUP_SUB_RE = re.compile("[" + "".join(_SUP_MAP) + "".join(_SUB_MAP) + "]")
_TRAIL_SENTENCE_DOT = re.compile(r"(?<!\.)\.\s*$")

_ocr_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hybrid-ocr")
_ocr_busy_lock = threading.Lock()
_ocr_busy = False


@dataclass
class OcrRow:
    text: str
    conf: float
    box: list[float]  # [x1, y1, x2, y2] in 0..1000 of the exact image passed to run_local_ocr
    tilt_deg: float = 0.0


@dataclass
class OcrPass:
    rows: list[OcrRow]
    engine: str
    elapsed_ms: float
    level: bool


def _is_unicode_num(ch: str) -> bool:
    return unicodedata.category(ch).startswith("N")


def _has_math_or_symbol(text: str) -> bool:
    """True when the line has any Unicode number, Unicode symbol (S*), or math/logic operator."""
    for ch in text or "":
        if ch in _MATH_PUNCT:
            return True
        cat = unicodedata.category(ch)
        if cat.startswith("N") or cat.startswith("S"):
            return True
    return False


def _normalize_glyphs(text: str) -> str:
    t = (
        (text or "")
        .strip()
        .replace("\u00d7", "*")
        .replace("\u00b7", "*")
        .replace("\u00f7", "/")
        .replace("\u2212", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\uff1d", "=")
        .replace("\u2264", "<=")
        .replace("\u2265", ">=")
        .replace("\u2260", "!=")
        .replace("\u2032", "'")
        .replace("\u2033", "''")
        .replace("\u2034", "'''")
    )
    # Map Unicode superscripts/subscripts to explicit ^n / _n (e.g. x² -> x^2, x³ -> x^3, H₂O -> H_2O).
    t = _SUP_SUB_RE.sub(lambda m: _SUP_MAP.get(m.group(0)) or _SUB_MAP[m.group(0)], t)
    t = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", t)
    # Remove only a single trailing sentence period (e.g. "x = 5." -> "x = 5"), while keeping
    # decimals ("3.14"), interior dots ("a.b = 0"), and ellipses ("1, 2, ...") intact.
    t = _TRAIL_SENTENCE_DOT.sub("", t)
    t = re.sub(r"\s+", " ", t)
    return t


def _canonical_math(text: str) -> str:
    """
    Single ordered canonical string preserving letters, Unicode digits, combining marks, and
    symbols in their exact written order. Drops ordinary whitespace and quotes, while preserving
    a single space between two adjacent numbers ("2 1/2" != "21/2") and any interior comma
    ("f(a,b)=2" != "f(ab)=2", "A={a,b}" != "A={ab}", "x = 2, 3" != "x = 23").
    """
    norm = _normalize_glyphs(text)
    out: list[str] = []
    n = len(norm)
    for i, ch in enumerate(norm):
        if ch in _IGNORED_QUOTES:
            continue
        if ch == ",":
            prev_ch = out[-1] if out else ""
            j = i + 1
            while j < n and norm[j].isspace():
                j += 1
            next_ch = norm[j] if j < n else ""
            if prev_ch and next_ch:
                out.append(",")
            continue
        if ch.isspace():
            prev_ch = out[-1] if out else ""
            next_ch = norm[i + 1] if i + 1 < n else ""
            if prev_ch and next_ch and _is_unicode_num(prev_ch) and _is_unicode_num(next_ch):
                out.append(" ")
            continue
        out.append(ch)
    return "".join(out)


def _prose_words(text: str) -> list[str]:
    words: list[str] = []
    for tok in (text or "").split():
        cleaned = "".join(
            ch for ch in tok.lower()
            if ch.isalnum() or unicodedata.category(ch).startswith("M")
        )
        if cleaned:
            words.append(cleaned)
    return words


def _normalize_prose_line(text: str) -> str:
    return "".join(_prose_words(text))


def same_line_text(a: str, b: str, *, prose_ratio: float = 0.88) -> bool:
    """
    True when two readings represent the same written line.
    Lines with any Unicode number, symbol (S*), or math operator require an EXACT ordered match
    of the single canonical string (preserving letter-digit positions, case, primes, signs,
    scripts, mixed-number spaces and interior commas). Pure-prose lines allow minor OCR spelling
    jitter only when word count matches and every short word matches exactly.
    """
    a_math = _has_math_or_symbol(a or "")
    b_math = _has_math_or_symbol(b or "")
    if a_math or b_math:
        if not (a_math and b_math):
            return False
        ca, cb = _canonical_math(a), _canonical_math(b)
        return bool(ca) and ca == cb
    wa, wb = _prose_words(a), _prose_words(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    if len(wa) != len(wb):
        return False
    for xa, xb in zip(wa, wb, strict=True):
        if xa == xb:
            continue
        if min(len(xa), len(xb)) <= 3:
            return False
        if difflib.SequenceMatcher(None, xa, xb).ratio() < 0.60:
            return False
    pa, pb = "".join(wa), "".join(wb)
    return difflib.SequenceMatcher(None, pa, pb).ratio() >= prose_ratio


def same_written_steps(curr_texts: list[str], prev_texts: list[str]) -> bool:
    """
    Exact step-list comparison for the unchanged-page guard.
    - When line counts match: compares line by line via same_line_text.
    - When the vision model splits one equation across two lines ("2 + 3 = 5" vs ["2 + 3", "= 5"]):
      joins both sides and requires exact same_line_text match on the combined content (so adding
      a new line or changing any digit, sign, symbol or word still returns False).
    """
    curr = [t.strip() for t in curr_texts if t and t.strip()]
    prev = [t.strip() for t in prev_texts if t and t.strip()]
    if not curr or not prev:
        return False
    if len(curr) == len(prev):
        return all(same_line_text(a, b) for a, b in zip(curr, prev, strict=True))
    return same_line_text(" ".join(curr), " ".join(prev))


def _merge_rows(
    raw_items: list[tuple[str, float, tuple[int, int, int, int], float]],
    img_w: int,
    img_h: int,
) -> list[OcrRow]:
    """
    Merge RapidOCR boxes sitting on the same horizontal row (e.g. "12+15" and "= 27")
    into single reading-order rows with 0..1000 normalized union boxes.
    """
    if not raw_items or img_w <= 0 or img_h <= 0:
        return []
    items = sorted(raw_items, key=lambda it: (it[2][1] + it[2][3]) / 2.0)
    groups: list[list[tuple[str, float, tuple[int, int, int, int], float]]] = []
    for item in items:
        _, _, (x1, y1, x2, y2), _ = item
        placed = False
        for grp in groups:
            gy1 = min(g[2][1] for g in grp)
            gy2 = max(g[2][3] for g in grp)
            overlap = min(y2, gy2) - max(y1, gy1)
            min_h = max(1, min(y2 - y1, gy2 - gy1))
            if overlap >= 0.45 * min_h:
                grp.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])

    groups.sort(key=lambda g: sum((it[2][1] + it[2][3]) / 2.0 for it in g) / len(g))
    rows: list[OcrRow] = []
    for grp in groups:
        grp.sort(key=lambda it: it[2][0])
        text = " ".join(it[0].strip() for it in grp if it[0].strip()).strip()
        if not text:
            continue
        # Conservative per-row confidence: min fragment confidence so a low-conf math fragment
        # is never masked by a 0.99 printed label on the same row.
        conf = min(it[1] for it in grp)
        x1 = min(it[2][0] for it in grp)
        y1 = min(it[2][1] for it in grp)
        x2 = max(it[2][2] for it in grp)
        y2 = max(it[2][3] for it in grp)
        tilt = max((abs(it[3]) for it in grp), default=0.0)
        box = [
            round(max(0.0, min(1000.0, x1 / img_w * 1000.0)), 1),
            round(max(0.0, min(1000.0, y1 / img_h * 1000.0)), 1),
            round(max(0.0, min(1000.0, x2 / img_w * 1000.0)), 1),
            round(max(0.0, min(1000.0, y2 / img_h * 1000.0)), 1),
        ]
        # Keep raw float confidence (no early rounding that could push 0.8496 over a 0.85 threshold).
        rows.append(OcrRow(text=text, conf=float(conf), box=box, tilt_deg=round(tilt, 2)))
    return rows


def _read_with_angles(engine: scan_pipeline.OfflineEngine, image_bgr: np.ndarray) -> tuple[list[OcrRow], bool]:
    """Run local OCR engine and collect row boxes + tilt estimates from quad polygons when available."""
    h, w = image_bgr.shape[:2]
    if isinstance(engine, scan_pipeline.RapidEngine):
        with engine._lock:
            if scan_pipeline.RapidEngine._eng is None:
                logging.getLogger("RapidOCR").setLevel(logging.WARNING)
                from rapidocr import RapidOCR

                scan_pipeline.RapidEngine._eng = RapidOCR()
            res = scan_pipeline.RapidEngine._eng(image_bgr)
        if res is None or res.txts is None:
            return [], True
        raw_items = []
        for txt, score, quad in zip(res.txts, res.scores, res.boxes, strict=False):
            pts = np.asarray(quad, dtype=float)
            x1, y1 = int(pts[:, 0].min()), int(pts[:, 1].min())
            x2, y2 = int(pts[:, 0].max()), int(pts[:, 1].max())
            tilt = 0.0
            if pts.shape == (4, 2):
                dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
                if abs(dx) > 1e-3 or abs(dy) > 1e-3:
                    tilt = math.degrees(math.atan2(dy, dx))
                    if tilt > 90:
                        tilt -= 180
                    elif tilt < -90:
                        tilt += 180
            raw_items.append((str(txt), float(score), (x1, y1, x2, y2), tilt))
        rows = _merge_rows(raw_items, w, h)
        level = all(abs(r.tilt_deg) <= _LEVEL_MAX_DEG for r in rows) if rows else False
        return rows, level

    raw = engine.read(image_bgr)
    raw_items = [(ln.text, ln.conf, ln.box, 0.0) for ln in raw]
    rows = _merge_rows(raw_items, w, h)
    # Non-polygon engines don't report quad tilt: stay conservative and report level=False.
    return rows, False


async def run_local_ocr(
    image_bgr: np.ndarray,
    *,
    timeout_sec: float = 2.0,
    engine: scan_pipeline.OfflineEngine | None = None,
) -> OcrPass | None:
    """
    Run offline OCR on a dedicated single-thread executor with a strict timeout.
    If a previous OCR call is still running (e.g. timed out on a slow container), skips OCR
    immediately instead of queuing behind it or starving the shared default thread pool.
    """
    global _ocr_busy
    eng = engine if engine is not None else scan_pipeline.get_engine()
    if eng is None:
        return None
    with _ocr_busy_lock:
        if _ocr_busy:
            logger.info("hybrid_ocr: worker busy; skipping local OCR and falling back to model")
            return None
        _ocr_busy = True

    def _run_guarded() -> tuple[list[OcrRow], bool]:
        global _ocr_busy
        try:
            return _read_with_angles(eng, image_bgr)
        finally:
            with _ocr_busy_lock:
                _ocr_busy = False

    t0 = time.monotonic()
    loop = asyncio.get_running_loop()
    try:
        rows, level = await asyncio.wait_for(
            loop.run_in_executor(_ocr_executor, _run_guarded),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError:
        logger.info("hybrid_ocr: local OCR timed out after %.2fs; falling back to model", timeout_sec)
        return None
    except Exception as exc:
        logger.info("hybrid_ocr: local OCR failed (%s); falling back to model", exc)
        return None
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    if not rows:
        return None
    return OcrPass(rows=rows, engine=eng.name, elapsed_ms=elapsed_ms, level=level)


def can_shortcut_ocr_pass(ocr_pass: OcrPass | None) -> bool:
    """Only allow unchanged-page shortcut when every detected OCR row cleared the confidence floor."""
    return bool(ocr_pass and ocr_pass.rows and all(r.conf >= _MIN_SHORTCUT_ROW_CONF for r in ocr_pass.rows))


def _row_matches_step(step_text: str, row_text: str) -> bool:
    """Strict match for verifying or grounding a step onto an OCR box (same ordered comparator as same_line_text)."""
    return same_line_text(step_text, row_text, prose_ratio=0.85)


def match_step_to_row(
    step_text: str,
    rows: list[OcrRow],
    *,
    min_index: int = 0,
    min_conf: float = 0.0,
) -> tuple[int, OcrRow] | None:
    """
    Find a UNIQUE row in `rows[min_index:]` matching `step_text` strictly (and clearing `min_conf`).
    Returns (row_index, row) or None if zero or multiple rows match (never guesses between duplicates).
    """
    hits = [
        (i, r) for i, r in enumerate(rows)
        if i >= min_index and r.conf >= min_conf and _row_matches_step(step_text, r.text)
    ]
    return hits[0] if len(hits) == 1 else None


def _verify_step_matches_row(step_text: str, row_text: str) -> bool:
    """
    Exact match for local OCR verification before skipping the model blind read:
    - Math/symbolic lines require exact ordered _canonical_math equality.
    - Pure-prose lines require exact normalized word-list equality (zero fuzzy tolerance, so
      "The answer is positive" can never verify "The answer is negative" or "...not positive").
    """
    a_math = _has_math_or_symbol(step_text or "")
    b_math = _has_math_or_symbol(row_text or "")
    if a_math or b_math:
        if not (a_math and b_math):
            return False
        ca, cb = _canonical_math(step_text), _canonical_math(row_text)
        return bool(ca) and ca == cb
    wa, wb = _prose_words(step_text), _prose_words(row_text)
    return bool(wa) and wa == wb


def verify_with_local_ocr(extraction: dict, ocr_pass: OcrPass | None) -> bool:
    """
    Use RapidOCR as a strict row-by-row blind second reader for pages containing numeric math.
    Returns True (and marks every step verified=True) ONLY when EVERY non-empty step on the page
    (math, symbolic, AND prose) matches a distinct OCR row in page order with exact content and
    per-row confidence >= 0.85.
    Returns False otherwise — NEVER flags the child on local OCR disagreement (caller falls back
    to the model blind read).
    """
    if ocr_pass is None or not ocr_pass.rows:
        return False
    steps = extraction.get("steps") or []
    has_any_number = any(
        any(_is_unicode_num(ch) for ch in str(s.get("text") or ""))
        for s in steps
    )
    if not has_any_number:
        return False
    # Verify EVERY non-empty step in order (math, symbolic, AND prose) so unchecked prose steps
    # like "The answer is positive" vs "The answer is negative" are never falsely marked verified.
    non_empty_steps = [s for s in steps if str(s.get("text") or "").strip()]
    if not non_empty_steps:
        return False

    cursor = 0
    for step in non_empty_steps:
        text = str(step.get("text") or "").strip()
        # Match strictly in order; allow first matching row at or after cursor with high confidence.
        matched = next(
            (
                (i, r) for i, r in enumerate(ocr_pass.rows)
                if i >= cursor and r.conf >= _MIN_LOCAL_VERIFY_ROW_CONF and _verify_step_matches_row(text, r.text)
            ),
            None,
        )
        if matched is None:
            return False
        cursor = matched[0] + 1

    for s in steps:
        s["verified"] = True
    extraction["blind_lines"] = [r.text for r in ocr_pass.rows]
    extraction["verified_by"] = ocr_pass.engine
    return True


def attach_grounded_boxes(extraction: dict, ocr_pass: OcrPass | None) -> int:
    """
    Replace LLM placeholder bboxes with pixel-grounded RapidOCR boxes wherever a step uniquely
    matches an OCR row in top-to-bottom page order. Returns the number of grounded steps.
    Steps marked `bbox_grounded=True` must NOT be passed through refine_bbox (which expands tight
    boxes into neighbouring lines).
    """
    if ocr_pass is None or not ocr_pass.rows:
        return 0
    steps = extraction.get("steps") or []
    grounded = 0
    cursor = 0
    for step in steps:
        text = str(step.get("text") or "").strip()
        if not text:
            continue
        found = match_step_to_row(text, ocr_pass.rows, min_index=cursor)
        if found is None:
            continue
        row_idx, row = found
        step["bbox"] = list(row.box)
        step["bbox_grounded"] = True
        step["bbox_level"] = ocr_pass.level
        cursor = row_idx + 1
        grounded += 1
    return grounded
