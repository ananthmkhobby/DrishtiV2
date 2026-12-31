"""
Reading a photographed page for the buddy: clean the photo, read it OFFLINE first, and send only the hard lines to AI.

    photo -> page crop + straighten -> grayscale, even out the light -> offline OCR (RapidOCR, else Tesseract)
          -> per line: clear and plain?  keep it.   Faint, handwritten or full of notation?  ask AI about that line only
          -> notation tidy-up (powers, subscripts, roots, decimal points) -> lines with their confidence and source

Why per line: offline OCR is excellent on clean print and weak on handwriting and on layout-heavy math (powers,
subscripts, roots, fractions). The AI is strongest exactly there, so it is asked only about those lines, cropped and
magnified, with the offline guess as a hint. A page the offline reader cannot make sense of goes to AI whole.

Nothing here is a guarantee of letter-perfect output. Every line carries its confidence and where it came from so the
app can show "what I read" for checking, and a photo that is too poor is turned down with a reason instead of guessed at.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Protocol

import cv2
import numpy as np

from app.ocr.image_preprocessor import validate_frame
from app.ocr.practice_engine import auto_orient, crop_to_page

log = logging.getLogger(__name__)

ACCEPT_CONF = 0.90         # a plain offline line at or above this is trusted
ACCEPT_CONF_MATHY = 0.97   # a line with numbers and operators must clear a higher bar
HANDWRITING_CONF = 0.97    # handwriting is only trusted offline when the reader is nearly certain
PAGE_FALLBACK_SHARE = 0.6  # when this share of lines needs AI, one whole-page read is cheaper and better
MAX_CROPS_PER_CALL = 8
ROTATION_TRIGGER = 0.75    # try the other three rotations when the upright read is this weak (mean confidence)
MIN_PAGE_CHARS = 15        # fewer letters or digits than this means the page was not really read


class ScanError(Exception):
    """The photo cannot be used. `code` is a short machine reason; the message says what to do."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ─── Offline engines ─────────────────────────────────────────────────────────

@dataclass
class RawLine:
    text: str
    conf: float                      # 0..1
    box: tuple[int, int, int, int]   # x1, y1, x2, y2 in the image that was read


class OfflineEngine(Protocol):
    name: str

    def read(self, img_bgr: np.ndarray) -> list[RawLine]: ...


class RapidEngine:
    """RapidOCR (PP-OCR models on onnxruntime): small, fast on CPU, ships its models in the wheel."""

    name = "rapidocr"
    _lock = threading.Lock()
    _eng = None

    def read(self, img_bgr: np.ndarray) -> list[RawLine]:
        with self._lock:  # one engine, one caller at a time
            if RapidEngine._eng is None:
                logging.getLogger("RapidOCR").setLevel(logging.WARNING)
                from rapidocr import RapidOCR

                RapidEngine._eng = RapidOCR()
            res = RapidEngine._eng(img_bgr)
        if res is None or res.txts is None:
            return []
        out = []
        for txt, score, box in zip(res.txts, res.scores, res.boxes):
            pts = np.asarray(box)
            out.append(RawLine(str(txt), float(score), (int(pts[:, 0].min()), int(pts[:, 1].min()), int(pts[:, 0].max()), int(pts[:, 1].max()))))
        return _reading_order(out)


class TesseractEngine:
    """The fallback when RapidOCR is not installed. Fine on clean print, poor on handwriting."""

    name = "tesseract"

    def read(self, img_bgr: np.ndarray) -> list[RawLine]:
        import pytesseract

        d = pytesseract.image_to_data(img_bgr, config="--psm 6", output_type=pytesseract.Output.DICT)
        groups: dict[tuple, list[int]] = {}
        for i, word in enumerate(d["text"]):
            if word.strip() and float(d["conf"][i]) >= 0:
                groups.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(i)
        out = []
        for idx in groups.values():
            x1 = min(d["left"][i] for i in idx)
            y1 = min(d["top"][i] for i in idx)
            x2 = max(d["left"][i] + d["width"][i] for i in idx)
            y2 = max(d["top"][i] + d["height"][i] for i in idx)
            out.append(RawLine(" ".join(d["text"][i] for i in idx), sum(float(d["conf"][i]) for i in idx) / len(idx) / 100, (x1, y1, x2, y2)))
        return _reading_order(out)


def _reading_order(lines: list[RawLine]) -> list[RawLine]:
    return sorted(lines, key=lambda ln: ((ln.box[1] + ln.box[3]) // 2 // 12, ln.box[0]))  # rows 12 px tall, then left to right


_engine_cache: list = []


def get_engine() -> OfflineEngine | None:
    """The best offline reader installed here, or None."""
    if _engine_cache:
        return _engine_cache[0]
    eng: OfflineEngine | None = None
    try:
        import onnxruntime  # noqa: F401
        import rapidocr  # noqa: F401

        eng = RapidEngine()
    except ImportError:
        try:
            import pytesseract

            pytesseract.get_tesseract_version()
            eng = TesseractEngine()
        except Exception:
            eng = None
    _engine_cache.append(eng)
    return eng


# ─── Cleaning the photo ──────────────────────────────────────────────────────

def enhance(img_bgr: np.ndarray) -> np.ndarray:
    """
    Grayscale with uneven light removed (shadows, a lamp on one side), local contrast raised, noise softened, and the
    page scaled so small writing is large enough to read. Returned as 3-channel gray for the OCR engines.
    """
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    small = cv2.resize(gray, (max(8, w // 4), max(8, h // 4)), interpolation=cv2.INTER_AREA)
    k = max(3, (min(small.shape) // 6) | 1)
    background = cv2.resize(cv2.medianBlur(cv2.dilate(small, np.ones((5, 5), np.uint8)), k), (w, h), interpolation=cv2.INTER_LINEAR)
    flat = cv2.divide(gray, np.maximum(background, 1), scale=255)  # paper becomes white, ink stays dark
    flat = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(flat)
    flat = cv2.bilateralFilter(flat, 5, 40, 40)
    long_side = max(h, w)
    if long_side < 1600:
        s = 1600 / long_side
        flat = cv2.resize(flat, (int(w * s), int(h * s)), interpolation=cv2.INTER_CUBIC)
    elif long_side > 3200:
        s = 3200 / long_side
        flat = cv2.resize(flat, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(flat, cv2.COLOR_GRAY2BGR)


def _rotate_by(img: np.ndarray, deg: int) -> np.ndarray:
    return {0: img, 90: cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE), 180: cv2.rotate(img, cv2.ROTATE_180),
            270: cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)}[deg]


def _score(lines: list[RawLine]) -> float:
    """How much real text a read found: confidence times letters and digits, summed."""
    return sum(ln.conf * len(re.findall(r"[A-Za-z0-9]", ln.text)) for ln in lines)


def read_upright(engine: OfflineEngine, img: np.ndarray) -> tuple[list[RawLine], np.ndarray, int]:
    """
    Read the page, and if that goes badly try it turned 90/180/270 degrees (a notebook held sideways or upside down).
    Picks the turn that yields the most confident text. Returns (lines, image as read, degrees turned clockwise).
    """
    lines = engine.read(img)
    mean = sum(ln.conf for ln in lines) / len(lines) if lines else 0.0
    if lines and mean >= ROTATION_TRIGGER and _score(lines) >= MIN_PAGE_CHARS:
        return lines, img, 0
    h, w = img.shape[:2]
    s = 1000 / max(h, w)
    probe = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else img
    scores = {0: _score(engine.read(probe))}
    for deg in (90, 180, 270):
        scores[deg] = _score(engine.read(_rotate_by(probe, deg)))
    best = max(scores, key=scores.get)
    if best == 0 or scores[best] < scores[0] * 1.3:
        return lines, img, 0
    turned = _rotate_by(img, best)
    return engine.read(turned), turned, best


# ─── Which lines need AI ─────────────────────────────────────────────────────

_STEM = ("math", "physics", "chemistry")
_OPERATOR = re.compile(r"[=+×÷*/^√]|[\d)]\s*-\s*[\d(]|\d\s*[xX]\s*\d")
_RISK = (
    re.compile(r"[A-Za-z\)\]]\d"),               # x2, H2O, m2: a power or subscript read as a plain digit
    re.compile(r"(?<![A-Za-z])[Vv√]\s?[\d(]"),   # a square root read as the letter V
    re.compile(r"[\^_√∛∜∑∫∂πθΔ°±≤≥≠≈∞]"),        # notation worth a second pair of eyes
    re.compile(r"\d\s*/\s*\d"),                  # a fraction written on one line
    re.compile(r"\d\s+\.\s*\d|\d\s*\.\s+\d"),    # a decimal point with gaps: really a full stop?
)


def is_mathy(text: str, subject_key: str | None = None) -> bool:
    return bool(re.search(r"\d", text)) and (subject_key in _STEM or bool(_OPERATOR.search(text)))


def handwriting_score(gray: np.ndarray) -> float:
    """
    0..1 guess that a line crop is handwriting: printed letters sit on a straight baseline at a few fixed heights, pen
    strokes wander. Cheap and rough; it only ever ADDS caution (never removes it), so a wrong guess costs one AI call.
    """
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    parts = [stats[i] for i in range(1, n) if stats[i][cv2.CC_STAT_AREA] > 12 and stats[i][cv2.CC_STAT_HEIGHT] > 6]
    if len(parts) < 5:
        return 0.0
    bottoms = np.array([p[cv2.CC_STAT_TOP] + p[cv2.CC_STAT_HEIGHT] for p in parts], dtype=float)
    heights = np.array([p[cv2.CC_STAT_HEIGHT] for p in parts], dtype=float)
    jitter = float(np.std(bottoms) / max(np.median(heights), 1))  # baseline wander as a share of letter height
    return float(min(1.0, jitter / 0.6))


def reasons_for(text: str, conf: float, handwriting: float, subject_key: str | None = None) -> list[str]:
    """Why this offline line should be double-checked by AI (empty = trust it)."""
    out = []
    alnum = len(re.findall(r"[A-Za-z0-9]", text))
    mathy = is_mathy(text, subject_key)
    if conf < ACCEPT_CONF:
        out.append("low_confidence")
    if alnum < 2 and conf < 0.97:
        out.append("tiny")
    if handwriting >= 0.5 and conf < HANDWRITING_CONF:
        out.append("handwriting")
    if mathy and conf < ACCEPT_CONF_MATHY:
        out.append("notation")
    if mathy and any(r.search(text) for r in _RISK):
        out.append("notation")
    return sorted(set(out))


# ─── Tidying notation ────────────────────────────────────────────────────────

_SUP = str.maketrans("0123456789+-n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ")
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_FORMULAS = {"H2O", "CO2", "O2", "H2", "N2", "NH3", "CH4", "H2SO4", "HNO3", "CaCO3", "Na2CO3", "NaHCO3", "H2O2", "C6H12O6",
             "SO2", "SO3", "NO2", "Cl2", "C2H5OH", "C2H4", "C2H6", "CaCl2", "MgCl2", "K2CO3", "Fe2O3", "Al2O3", "P2O5"}
_FORMULA_SHAPE = re.compile(r"^(?:[A-Z][a-z]?\d*){2,}$|^[A-Z][a-z]?\d+$")


def normalize_notation(text: str, subject_key: str | None = None) -> str:
    """
    Writes what was read the way the page means it: x^2 -> x², H2O -> H₂O (chemistry), sqrt(16) -> √(16), 3 . 14 -> 3.14,
    5 x 5 -> 5 × 5, 25 oC -> 25 °C. Conservative: it only rewrites patterns that are unambiguous in context.
    """
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"\bsqrt\s*\(", "√(", t, flags=re.I)
    t = re.sub(r"\bsqrt\s*(\d)", r"√\1", t, flags=re.I)
    # x^2, x^-1, x^(2), x^n -> superscript; a longer exponent such as ^(n+1) is left as written
    t = re.sub(r"\s*\^\s*(?:\(\s*([+-]?\d+|n)\s*\)|([+-]?\d+|n)(?![\w(]))", lambda m: (m.group(1) or m.group(2)).translate(_SUP), t)
    t = re.sub(r"(?<=[A-Za-z)])_\s*(\d+)", lambda m: m.group(1).translate(_SUB), t)

    def formula(m: re.Match) -> str:
        tok = m.group(0)
        if "0" in tok and tok not in _FORMULAS:  # H20 -> H2O: a letter O read as a zero
            for i, c in enumerate(tok):
                if c == "0" and tok[:i] + "O" + tok[i + 1:] in _FORMULAS:
                    tok = tok[:i] + "O" + tok[i + 1:]
                    break
        if not any(c.isdigit() for c in tok) or not _FORMULA_SHAPE.match(tok):
            return tok
        if subject_key == "chemistry" or tok in _FORMULAS:
            return re.sub(r"(?<=[A-Za-z])(\d+)", lambda d: d.group(1).translate(_SUB), tok)
        return tok

    t = re.sub(r"(?<![A-Za-z0-9])[A-Z][A-Za-z0-9]*(?![A-Za-z0-9])", formula, t)
    if is_mathy(t, subject_key):
        t = t.replace("−", "-").replace("–", "-")
        # 3 . 14 is a decimal, not two sentences. But "1. 12 + 15" at the start of a line is question number 1:
        # the dot hugs the number and a space follows it.
        def decimal(m: re.Match) -> str:
            numbered = re.fullmatch(r"\d{1,2}", m.string[:m.start() + 1]) is not None and re.fullmatch(r"\d\.\s\d", m.group(0)) is not None
            return m.group(0) if numbered else f"{m.group(1)}.{m.group(2)}"

        t = re.sub(r"(\d)\s*\.\s*(\d)", decimal, t)
        t = re.sub(r"(?<=\d)[Oo](?=\d)", "0", t)                      # 1O0 -> 100
        t = re.sub(r"(?<=\d)[lI](?=\d)", "1", t)                      # 2l5 -> 215
        t = re.sub(r"(?<=\d)\s*[xX*]\s*(?=\d)", " × ", t)             # 5 x 5 -> 5 × 5
    t = re.sub(r"(?<=\d)\s*[oº˚]\s*(?=[CF]\b)", "°", t)                # 25 oC -> 25°C
    return t


# ─── The result ──────────────────────────────────────────────────────────────

@dataclass
class ScanLine:
    text: str
    conf: float
    source: str                                  # "offline" or "ai"
    reasons: list[str] = field(default_factory=list)  # why it was double-checked
    offline_text: str | None = None              # what the offline reader first saw, when AI changed it
    unclear: bool = False                        # the AI could not make it out either


@dataclass
class ScanResult:
    lines: list[ScanLine]
    engine: str
    rotation: int = 0
    ai_calls: int = 0
    page_fallback: bool = False
    blur: float = 0.0
    brightness: float = 0.0

    @property
    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines if ln.text)

    def as_dict(self) -> dict:
        return {
            "engine": self.engine, "rotation": self.rotation, "ai_calls": self.ai_calls, "page_fallback": self.page_fallback,
            "lines": [{"text": ln.text, "conf": round(ln.conf, 2), "source": ln.source, "reasons": ln.reasons,
                       "offline_text": ln.offline_text, "unclear": ln.unclear} for ln in self.lines],
        }


# ─── The AI step ─────────────────────────────────────────────────────────────

_NOTATION_RULES = (
    "Notation: powers as ^ (x^2), subscripts as _ (H_2O), square roots as sqrt(...), fractions as a/b, multiplication as ×, "
    "division as ÷. Keep every decimal point and full stop exactly where it is written. Transcribe exactly what is written, "
    "character by character; do not correct the writer and do not solve anything."
)


def _jpeg_b64(img: np.ndarray, line_height_target: int | None = None) -> str:
    h, w = img.shape[:2]
    if line_height_target:
        s = min(max(line_height_target / max(h, 1), 1.0), 4.0)
        if s > 1:
            img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_CUBIC)
    h, w = img.shape[:2]
    if max(h, w) > 2000:
        s = 2000 / max(h, w)
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
    if not ok:
        raise RuntimeError("could not encode crop")
    return base64.b64encode(buf.tobytes()).decode()


def _crop(img: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    h, w = img.shape[:2]
    x1, y1, x2, y2 = box
    padx, pady = int((x2 - x1) * 0.02) + 8, int((y2 - y1) * 0.25) + 6
    return img[max(0, y1 - pady):min(h, y2 + pady), max(0, x1 - padx):min(w, x2 + padx)]


def _parse_json(content: str) -> dict:
    m = re.search(r"\{.*\}", content or "", re.S)
    if not m:
        raise ValueError("no JSON in reply")
    return json.loads(m.group(0))


async def _ai_complete(client, model: str, prompt: str, images: list[str]) -> dict:
    r = await client.chat.completions.create(
        model=model, temperature=0, max_tokens=1800, timeout=40,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            *({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}", "detail": "high"}} for b in images),
        ]}],
    )
    return _parse_json(r.choices[0].message.content)


async def _ai_crops(client, model: str, page: np.ndarray, flagged: list[ScanLine], boxes: list[tuple], subject: str | None) -> int:
    """Ask AI about the flagged lines, a few crops per call. Updates the lines in place; returns how many calls were made."""
    calls = 0
    for start in range(0, len(flagged), MAX_CROPS_PER_CALL):
        group = []  # (position among the flagged lines, its crop); a box that falls outside the picture has nothing to show
        for i in range(start, min(start + MAX_CROPS_PER_CALL, len(flagged))):
            c = _crop(page, boxes[i])
            if c.size:
                group.append((i, c))
        if not group:
            continue
        hints = "\n".join(f'{n}: "{flagged[i].text}"' for n, (i, _) in enumerate(group))
        prompt = (
            f"These {len(group)} images are single lines cropped from a child's {subject or 'textbook or notebook'} page, in order. "
            f"A fast offline reader guessed each line (below); a guess may be wrong, especially digits, signs, powers, subscripts, "
            f"roots, fractions, decimal points and full stops. Read the ink itself.\n{_NOTATION_RULES}\n"
            'Return ONLY JSON: {"lines":[{"i":0,"text":"...","confidence":0-100,"legible":true}]} with one entry per image, '
            f'legible false if you cannot make the line out.\nOffline guesses:\n{hints}'
        )
        try:
            data = await _ai_complete(client, model, prompt, [_jpeg_b64(c, 160) for _, c in group])
        except Exception as exc:  # AI down or confused: keep the offline reading, the caller still has text to show
            log.warning("page read: AI crop call failed: %s", exc)
            continue
        calls += 1
        for item in data.get("lines", []):
            try:
                ln = flagged[group[int(item["i"])][0]]
            except (KeyError, ValueError, IndexError, TypeError):
                continue
            text = str(item.get("text", "")).strip()
            if item.get("legible", True) and text:
                ln.offline_text, ln.text, ln.source = ln.text, text, "ai"
                ln.conf = max(0.0, min(1.0, float(item.get("confidence", 70)) / 100))
            else:
                ln.unclear = True
    return calls


async def _ai_page(client, model: str, page: np.ndarray, subject: str | None) -> list[ScanLine]:
    prompt = (
        f"Transcribe all the readable text on this child's {subject or 'textbook or notebook'} page, line by line in reading order. "
        f"{_NOTATION_RULES} Describe a diagram in one short line in [brackets].\n"
        'Return ONLY JSON: {"lines":[{"text":"...","confidence":0-100}]}. If nothing is readable, return {"lines":[]}.'
    )
    data = await _ai_complete(client, model, prompt, [_jpeg_b64(page)])
    return [ScanLine(str(i["text"]).strip(), max(0.0, min(1.0, float(i.get("confidence", 70)) / 100)), "ai")
            for i in data.get("lines", []) if str(i.get("text", "")).strip()]


# ─── The pipeline ────────────────────────────────────────────────────────────

def straighten(img: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    """
    The photo made upright (a page upside down or on its side is turned by Tesseract's orientation check, then any small
    tilt is levelled), plus the same photo cropped to the page when a page edge was found that cuts away a real part of it.
    The crop is only a candidate: page-finding can latch onto a bright patch and throw writing away, so the caller reads
    both and keeps whichever yields more text.
    """
    upright = auto_orient(img)
    cropped = crop_to_page(upright)
    if cropped is upright or cropped.shape[0] * cropped.shape[1] >= 0.85 * upright.shape[0] * upright.shape[1]:
        return upright, None
    return upright, cropped


def _read_candidate(page: np.ndarray, engine: OfflineEngine):
    flat = enhance(page)
    raw, flat, turned = read_upright(engine, flat)
    return page, raw, flat, turned


def _offline_stage(img: np.ndarray, engine: OfflineEngine, subject_key: str | None):
    q = validate_frame(img)
    if not q.is_valid:
        raise ScanError("PAGE_" + (q.reason or "unusable").upper(), {
            "too_small": "That photo is too small to read. Hold the camera a little closer.",
            "too_blurry": "That photo is blurry. Hold still and let the camera focus, then try again.",
            "too_dark": "That photo is too dark. Turn on a light and try again.",
        }.get(q.reason or "", "I can't read that photo. Try again with the page flat and well lit."))
    upright, cropped = straighten(img)
    best = _read_candidate(upright, engine)
    if cropped is not None:
        alt = _read_candidate(cropped, engine)
        if _score(alt[1]) > _score(best[1]):
            best = alt
    page, raw, flat, turned = best
    page_read = _rotate_by(page, turned) if turned else page
    # the page and the enhanced copy are scaled differently; map boxes back to the colour page by ratio
    sx, sy = page_read.shape[1] / flat.shape[1], page_read.shape[0] / flat.shape[0]
    lines, boxes = [], []
    for ln in raw:
        x1, y1, x2, y2 = ln.box
        crop = flat[max(0, y1):y2, max(0, x1):x2]
        hw = handwriting_score(crop) if crop.size else 0.0
        text = normalize_notation(ln.text, subject_key)
        lines.append(ScanLine(text, ln.conf, "offline", reasons_for(text, ln.conf, hw, subject_key)))
        boxes.append((int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy)))
    return page_read, lines, boxes, turned, q


def scan_homework(data: bytes, subject: str | None) -> ScanResult:
    """Read even a single digit. Never invoke AI or apply the full-page text minimum."""
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    from app.ocr.practice_engine import _normalize_subject_key

    # Limit decoded size before OpenCV allocates the full frame.
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > 12_000_000:
                raise ScanError("PAGE_TOO_LARGE", "Try a smaller picture of your work.")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ScanError("PAGE_UNREADABLE", "I couldn't open that picture. Try again.") from exc
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ScanError("PAGE_UNREADABLE", "I couldn't open that picture. Try again.")
    engine = get_engine()
    if engine is None:
        raise ScanError("NO_LOCAL_READER", "The offline reader is unavailable on this device.")
    _, lines, _, turned, q = _offline_stage(img, engine, _normalize_subject_key(subject))
    lines = [line for line in lines if line.text.strip()]
    if not lines:
        raise ScanError("PAGE_UNCLEAR", "I couldn't see any writing. Move closer and try again.")
    return ScanResult(
        lines, engine.name, rotation=turned, blur=q.blur_score, brightness=q.brightness
    )


async def scan_page(
    data: bytes, *, api_key: str = "", model: str = "gpt-4o", subject: str | None = None,
    engine: OfflineEngine | None = None, client=None,
) -> ScanResult:
    """Read a photographed page. Raises ScanError when the photo is unusable or nothing could be read."""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ScanError("PAGE_UNREADABLE", "I couldn't open that picture. Try taking it again.")
    subject_key = None
    if subject:
        from app.ocr.practice_engine import _normalize_subject_key

        subject_key = _normalize_subject_key(subject)
    engine = engine or get_engine()
    if client is None and api_key:
        from app import llm_client

        client = llm_client.get_chat_client(api_key)
        model = llm_client.resolve_chat_model(model, vision=True)

    if engine is None:
        # No offline reader on this machine: the whole page goes to AI, as it did before this pipeline existed.
        if client is None:
            raise ScanError("PHOTO_NEEDS_AI", "I can't read photos yet. Ask a grown-up to set up the AI key.")
        page = (await asyncio.to_thread(straighten, img))[0]
        lines = await _ai_page(client, model, page, subject)
        return _finish(ScanResult(lines, "ai", ai_calls=1, page_fallback=True), subject_key)

    page, lines, boxes, turned, q = await asyncio.to_thread(_offline_stage, img, engine, subject_key)
    result = ScanResult(lines, engine.name, rotation=turned, blur=q.blur_score, brightness=q.brightness)

    flagged = [i for i, ln in enumerate(lines) if ln.reasons]
    if client is not None and flagged:
        if len(lines) < 2 or len(flagged) / len(lines) >= PAGE_FALLBACK_SHARE:
            try:
                whole = await _ai_page(client, model, page, subject)
                result.ai_calls += 1
                if whole:
                    result.lines, result.page_fallback = whole, True
            except Exception as exc:
                log.warning("page read: whole-page AI call failed: %s", exc)
        else:
            result.ai_calls += await _ai_crops(client, model, page, [lines[i] for i in flagged], [boxes[i] for i in flagged], subject)
    return _finish(result, subject_key)


def _finish(result: ScanResult, subject_key: str | None) -> ScanResult:
    for ln in result.lines:
        ln.text = normalize_notation(ln.text, subject_key)
        if ln.offline_text is not None and SequenceMatcher(None, ln.offline_text, ln.text).ratio() > 0.995:
            ln.offline_text = None  # the AI only agreed: nothing to show
    result.lines = [ln for ln in result.lines if ln.text]
    chars = len(re.findall(r"[A-Za-z0-9]", result.text))
    unclear = sum(ln.unclear for ln in result.lines)
    if chars < MIN_PAGE_CHARS or (result.lines and unclear / len(result.lines) >= 0.5):
        raise ScanError("PAGE_UNCLEAR", "I can't read that page clearly. Move a bit closer, add some light, and keep the page flat.")
    return result
