"""
Vision + deterministic-checking primitives for ThinkStep guided practice.

Gate A (capture quality)   -> reuses image_preprocessor.validate_frame
Gate B/C (step extraction) -> _run_step_extraction_vision (OpenAI vision)
Gate D (deterministic)     -> check_arithmetic_step (sympy)

Kept separate from app/ocr/ocr_engine.py: that module transcribes an entire
board for lecture capture; this one extracts ordered problem-solving steps
for ONE specific question and never needs the board-detection/diagram-crop
machinery lecture capture requires.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re

import cv2
import numpy as np

from app.ocr.image_preprocessor import ValidationResult, validate_frame

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Gate A — capture quality (thin re-export so callers only import this module)
# ---------------------------------------------------------------------------

def check_capture_quality(image_bgr: np.ndarray) -> ValidationResult:
    return validate_frame(image_bgr)


# ---------------------------------------------------------------------------
# Orientation correction — a student holding the device sideways/upside-down
# relative to the page is a common real capture mistake (reported
# 2026-09-24: a photo tilted ~45/90 degrees wasn't being read correctly).
# Run before capture-quality checks or any vision call, on BOTH the graded-
# attempt path (process_attempt) and the AI Tutor's own frame (tutor_turn).
# ---------------------------------------------------------------------------

def _rotate_cardinal(image_bgr: np.ndarray) -> np.ndarray:
    """
    Corrects a photo shot rotated a cardinal 90/180/270 degrees from upright,
    using Tesseract's OSD (orientation & script detection) on the text
    itself — the same signal a person uses to tell a sideways page from a
    right-side-up one. Requires the OPTIONAL `pytesseract`/`Pillow` deps
    (see pyproject.toml) and the `tesseract-ocr` system binary; on any
    failure (not installed, no OSD language data, too little text to judge
    from) this is a no-op — returns the image unchanged rather than
    blocking the pipeline over a best-effort correction.

    Only the four cardinal rotations are corrected here; the in-between
    angle is handled by deskew() below, which auto_orient runs afterwards.
    """
    try:
        import pytesseract
        from PIL import Image

        rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        osd = pytesseract.image_to_osd(Image.fromarray(rgb), output_type=pytesseract.Output.DICT)
        rotate_deg = int(osd.get("rotate", 0) or 0) % 360
        conf = float(osd.get("orientation_conf", 0) or 0)
    except Exception as exc:
        logger.info("auto_orient: OSD unavailable or failed (%s) — leaving image as-is", exc)
        return image_bgr

    # Low confidence (near-blank page, too little/unclear text) — don't
    # guess; a wrong flip on a legible-but-hard page is worse than leaving
    # a genuinely upright photo untouched.
    if rotate_deg == 0 or conf < 1.0:
        return image_bgr

    logger.info("auto_orient: correcting a %d-degree rotation (OSD confidence %.1f)", rotate_deg, conf)
    # OSD's "rotate" is the angle to rotate the image CLOCKWISE to correct
    # it (empirically verified against known rotations, not assumed).
    if rotate_deg == 90:
        return cv2.rotate(image_bgr, cv2.ROTATE_90_CLOCKWISE)
    if rotate_deg == 180:
        return cv2.rotate(image_bgr, cv2.ROTATE_180)
    if rotate_deg == 270:
        return cv2.rotate(image_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return image_bgr


_SKEW_WIDTH = 600  # estimate on a small copy; the angle does not depend on resolution
_SKEW_MIN_DEG = 1.5  # below this a tilt is not worth a resample
_SKEW_MIN_GAIN = 1.25  # the straightened page must be clearly "more lined up" than the original


def _rotate(img: np.ndarray, angle: float, expand: bool = False, border: int = 0) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    if expand:
        c, s = abs(m[0, 0]), abs(m[0, 1])
        nw, nh = int(h * s + w * c), int(h * c + w * s)
        m[0, 2] += nw / 2 - w / 2
        m[1, 2] += nh / 2 - h / 2
        w, h = nw, nh
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(border,) * 3)


def _skew_angle(image_bgr: np.ndarray) -> float:
    """
    Angle (degrees, -45..45) that rotates the page so its writing runs horizontally, or 0.0 when
    unsure. Rows of text (and ruled lines) make the ink "bunch up" into bands only when the page is
    level, so the angle with the most uneven row sums is the straight one (projection profile).
    """
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    gray = cv2.resize(gray, (_SKEW_WIDTH, max(1, int(h * _SKEW_WIDTH / w))))
    small = cv2.resize(image_bgr, (gray.shape[1], gray.shape[0]))
    sat = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1]
    # dark strokes (pencil, pen) OR vivid ink (marker). Faint texture like wood grain is too weak to pass either.
    ink = cv2.adaptiveThreshold(cv2.GaussianBlur(gray, (3, 3), 0), 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 30)
    ink = cv2.bitwise_or(ink, ((sat > 110) * 255).astype(np.uint8))
    if cv2.countNonZero(ink) < 0.002 * ink.size:
        return 0.0  # nothing written, nothing to judge by
    ink = cv2.resize(ink, (ink.shape[1] // 2, ink.shape[0] // 2), interpolation=cv2.INTER_AREA)

    def score(a: float) -> float:
        rows = _rotate(ink, a).sum(axis=1, dtype=np.float64)
        return float(np.sum(np.diff(rows) ** 2))

    best = max(np.arange(-45.0, 45.01, 1.5), key=score)
    best = max(np.arange(best - 1.5, best + 1.51, 0.25), key=score)
    if abs(best) < _SKEW_MIN_DEG or score(best) < _SKEW_MIN_GAIN * score(0.0):
        return 0.0
    return float(best)


def deskew(image_bgr: np.ndarray) -> np.ndarray:
    """Straighten a page photographed at an angle (up to 45 degrees either way). No-op when unsure or already level."""
    try:
        angle = _skew_angle(image_bgr)
    except Exception as exc:  # best effort, never blocks grading
        logger.info("deskew: failed (%s) - leaving image as-is", exc)
        return image_bgr
    if angle == 0.0:
        return image_bgr
    logger.info("deskew: straightening by %.2f degrees", angle)
    return _rotate(image_bgr, angle, expand=True, border=255)


_ROT_TTL = 300  # seconds a station's detected rotation is reused (the camera does not move that fast)
_rot_cache: dict[str, tuple[int, float, bool]] = {}  # station -> (deg, when, is_portrait)


def _valid_cache_key(cache_key: str | None) -> str | None:
    if not cache_key or cache_key == "None":
        return None
    return cache_key


def cache_station_rotation(cache_key: str | None, deg: int, image_bgr: np.ndarray) -> None:
    """Remember a confirmed rotation for this station (e.g. discovered by _retry_turned)."""
    import time

    key = _valid_cache_key(cache_key)
    if key is None or deg not in (0, 90, 180, 270):
        return
    is_portrait = bool(image_bgr.shape[0] > image_bgr.shape[1])
    now = time.monotonic()
    _orient_cache[key] = (deg, False, now, is_portrait)
    _rot_cache[key] = (deg, now, is_portrait)


def refresh_station_rotation(cache_key: str | None, deg: int, image_bgr: np.ndarray) -> None:
    """
    Extend an UNEXPIRED _rot_cache entry after a verified read ONLY when its stored degrees and
    portrait/landscape shape match the rotation just applied (never revives a stale or mismatched turn,
    and never touches _orient_cache).
    """
    import time

    key = _valid_cache_key(cache_key)
    if key is None or key not in _rot_cache:
        return
    cached_deg, cached_when, cached_portrait = _rot_cache[key]
    now = time.monotonic()
    is_portrait = bool(image_bgr.shape[0] > image_bgr.shape[1])
    if (now - cached_when) < _ROT_TTL and cached_deg == deg and cached_portrait == is_portrait:
        _rot_cache[key] = (cached_deg, now, cached_portrait)


async def _model_rotation(image_bgr: np.ndarray, api_key: str) -> int:
    """Ask a small vision model how far to turn the photo clockwise so the writing reads upright: 0/90/180/270."""
    try:
        from app import llm_client

        h, w = image_bgr.shape[:2]
        k = 640 / max(h, w)
        ok, buf = cv2.imencode(
            ".jpg",
            cv2.resize(image_bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else image_bgr,
            [cv2.IMWRITE_JPEG_QUALITY, 72, cv2.IMWRITE_JPEG_OPTIMIZE, 1],
        )
        if not ok:
            return 0
        client = llm_client.get_chat_client(api_key)
        model = llm_client.resolve_chat_model("gpt-4o-mini", vision=True)
        resp = await client.chat.completions.create(
            model=model, temperature=0, timeout=15, response_format={"type": "json_object"},
            messages=[{"role": "user", "content": [
                {"type": "text", "text": 'Handwriting on paper or a desk was photographed. How many degrees must the photo be turned CLOCKWISE '
                                         'so the writing reads upright (left to right, top to bottom)? Reply JSON: {"rotate": 0|90|180|270}. '
                                         "0 if it is already upright or there is no writing."},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode(), "detail": "low"}},
            ]}],
        )
        deg = int(json.loads(resp.choices[0].message.content or "{}").get("rotate", 0))
        return deg if deg in (0, 90, 180, 270) else 0
    except Exception as exc:
        logger.info("model_rotation: failed (%s) - assuming upright", exc)
        return 0


_GOOD_WORDS = 4.0        # about this many clearly read words and the page is already the right way up: leave it alone
_VARIANT_MARGIN = 1.6    # a turned or mirrored copy must read at least this much better (and 3 more words) to be chosen


def _readability(image_bgr: np.ndarray) -> float | None:
    """How much Tesseract can read with confidence (about one per clear word). Upright writing reads; turned or mirrored writing does not. None = no Tesseract."""
    try:
        import pytesseract
        from PIL import Image

        h, w = image_bgr.shape[:2]
        k = 1400 / max(h, w)   # small writing on a far-away page is lost below this
        small = cv2.resize(image_bgr, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else image_bgr
        data = pytesseract.image_to_data(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)), config="--psm 6", output_type=pytesseract.Output.DICT)
    except Exception:
        return None
    n = 0.0
    for t, c in zip(data.get("text", []), data.get("conf", [])):
        t = (t or "").strip()
        try:
            c = float(c)
        except (TypeError, ValueError):
            continue
        # Mirrored or turned writing still yields "words" from Tesseract, but at low confidence: so count confidence, not words.
        if c >= 60 and len(t) >= 2 and re.search(r"[A-Za-z0-9]", t):
            n += c / 100.0
    return n


def _turn(image_bgr: np.ndarray, deg: int, mirrored: bool) -> np.ndarray:
    out = cv2.flip(image_bgr, 1) if mirrored else image_bgr
    return {0: out, 90: cv2.rotate(out, cv2.ROTATE_90_CLOCKWISE), 180: cv2.rotate(out, cv2.ROTATE_180),
            270: cv2.rotate(out, cv2.ROTATE_90_COUNTERCLOCKWISE)}[deg]


_orient_cache: dict[str, tuple[int, bool, float, bool]] = {}  # station -> (turn, mirrored, when, is_portrait)


def _detect_applied_rotation(orig: np.ndarray, rotated: np.ndarray) -> int:
    """Which clockwise quarter-turn (0/90/180/270) turned `orig` into `rotated` (including square images)."""
    if rotated is orig:
        return 0
    if rotated.shape == orig.shape:
        if np.array_equal(rotated, orig):
            return 0
        if np.array_equal(rotated, cv2.rotate(orig, cv2.ROTATE_180)):
            return 180
        # Square images keep identical shape on 90/270 turns as well.
        if orig.shape[0] == orig.shape[1]:
            if np.array_equal(rotated, cv2.rotate(orig, cv2.ROTATE_90_CLOCKWISE)):
                return 90
            if np.array_equal(rotated, cv2.rotate(orig, cv2.ROTATE_90_COUNTERCLOCKWISE)):
                return 270
        return 0
    if rotated.shape[:2] == (orig.shape[1], orig.shape[0]):
        if np.array_equal(rotated, cv2.rotate(orig, cv2.ROTATE_90_CLOCKWISE)):
            return 90
        if np.array_equal(rotated, cv2.rotate(orig, cv2.ROTATE_90_COUNTERCLOCKWISE)):
            return 270
    return 0


def _clearly_better_readability(score: float, ref: float) -> bool:
    return score >= 3 and score >= ref * _VARIANT_MARGIN + 1


def _orient_sync_check(
    image_bgr: np.ndarray, key: str | None, is_portrait: bool,
) -> tuple[np.ndarray, float | None, bool, int, bool]:
    """
    Run Tesseract orientation + readability checks in a worker thread.
    Returns (oriented_img, base_score, resolved, applied_deg, applied_mirrored).
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    now = time.monotonic()
    if key is not None:
        hit = _orient_cache.get(key)
        if hit is not None:
            deg, mirrored, when, cached_portrait = hit
            if cached_portrait != is_portrait:
                _orient_cache.pop(key, None)
                _rot_cache.pop(key, None)
                hit = None
            elif now - when >= _ROT_TTL:
                _orient_cache.pop(key, None)
                hit = None
            else:
                if (deg, mirrored) == (0, False):
                    # One quick readability check confirms the page wasn't turned upside down
                    # since upright was cached, while still skipping OSD + 8-way search.
                    s_up = _readability(image_bgr)
                    if s_up is None or s_up >= _GOOD_WORDS:
                        return image_bgr, s_up, True, 0, False
                    _orient_cache.pop(key, None)
                    _rot_cache.pop(key, None)
                else:
                    cand = _turn(image_bgr, deg, mirrored)
                    # Keep the cached turn when Tesseract cannot read handwriting at all (0 on both),
                    # and drop it ONLY if the unturned photo reads clearly better (notebook turned back upright).
                    s_cand = _readability(cand)
                    if s_cand is None or s_cand >= 3:
                        return cand, s_cand, True, deg, mirrored
                    s_raw = _readability(image_bgr)
                    if s_raw is not None and s_raw >= 3 and s_raw > s_cand:
                        _orient_cache.pop(key, None)
                        _rot_cache.pop(key, None)
                    else:
                        return cand, s_cand, True, deg, mirrored

        if hit is None:
            # When the model already confirmed this station's rotation on handwriting (_rot_cache),
            # run ONLY 2 parallel readability checks (cached turn vs cached+180) instead of 8 serial
            # Tesseract passes. Catches any 180-degree flip on readable pages while staying ~6-10x faster.
            rot_hit = _rot_cache.get(key)
            if rot_hit is not None:
                r_deg, r_when, r_portrait = rot_hit
                if r_portrait != is_portrait or (now - r_when) >= _ROT_TTL:
                    _rot_cache.pop(key, None)
                else:
                    cand = _turn(image_bgr, r_deg, False)
                    flipped = _turn(image_bgr, (r_deg + 180) % 360, False)
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        s_cand, s_flip = list(pool.map(_readability, (cand, flipped)))
                    if s_flip is not None and _clearly_better_readability(s_flip, s_cand or 0.0):
                        _rot_cache.pop(key, None)
                    else:
                        return cand, s_cand, True, r_deg, False

    out = _rotate_cardinal(image_bgr)
    cardinal_deg = _detect_applied_rotation(image_bgr, out)
    base = _readability(out)
    if base is not None and base >= _GOOD_WORDS:
        if key is not None:
            # Cache the turn that was ACTUALLY applied (0 if already upright, else 90/180/270).
            _orient_cache[key] = (cardinal_deg, False, now, is_portrait)
        return out, base, True, cardinal_deg, False

    if base is not None:
        # Each Tesseract call spawns an external process (GIL-free): run the 7 remaining variants
        # in parallel across up to 4 workers while preserving deterministic tie-breaking order.
        variants = [
            (deg, mirrored)
            for mirrored in (False, True)
            for deg in (0, 90, 180, 270)
            if (deg, mirrored) != (cardinal_deg, False)
        ]
        with ThreadPoolExecutor(max_workers=4) as pool:
            scores = list(pool.map(lambda dm: _readability(_turn(image_bgr, dm[0], dm[1])), variants))

        best_s, best_key = base, (cardinal_deg, False)
        for dm, s in zip(variants, scores, strict=True):
            if s is not None and s > best_s:
                best_s, best_key = s, dm
        if best_key != (cardinal_deg, False) and _clearly_better_readability(best_s, base):
            logger.info("orient: turning %d degrees%s (reads %.0f words instead of %.0f)", best_key[0], ", mirrored" if best_key[1] else "", best_s, base)
            if key is not None:
                _orient_cache[key] = (best_key[0], best_key[1], now, is_portrait)
            return _turn(image_bgr, *best_key), best_s, True, best_key[0], best_key[1]
        if best_s >= 3:
            # Readable enough without a clearly better turn, but below _GOOD_WORDS: do not cache inconclusive upright.
            return out, best_s, True, cardinal_deg, False
        return out, best_s, False, cardinal_deg, False
    return out, None, False, cardinal_deg, False


async def orient_with_info(
    image_bgr: np.ndarray, api_key: str, cache_key: str | None,
) -> tuple[np.ndarray, int, bool]:
    """
    Like orient(), also returning (applied_deg, applied_mirrored) relative to `image_bgr` so
    downstream retries (_retry_turned) compose rotations relative to the raw photo.
    """
    import time

    key = _valid_cache_key(cache_key)
    is_portrait = bool(image_bgr.shape[0] > image_bgr.shape[1])
    out, _, resolved, applied_deg, applied_mirrored = await asyncio.to_thread(
        _orient_sync_check, image_bgr, key, is_portrait,
    )
    if resolved or not api_key:
        return await asyncio.to_thread(deskew, out), applied_deg, applied_mirrored

    if out is image_bgr and api_key:
        deg = None
        if key is not None:
            hit = _rot_cache.get(key)
            if hit is not None:
                c_deg, c_when, c_portrait = hit
                if c_portrait != is_portrait:
                    _rot_cache.pop(key, None)
                    _orient_cache.pop(key, None)
                elif time.monotonic() - c_when < _ROT_TTL:
                    deg = c_deg
        if deg is None:
            first, second = await asyncio.gather(_model_rotation(image_bgr, api_key), _model_rotation(image_bgr, api_key))
            agreed = first == second
            deg = first if agreed else 0
            if key is not None and agreed:
                now = time.monotonic()
                _rot_cache[key] = (deg, now, is_portrait)
                if deg:
                    _orient_cache[key] = (deg, False, now, is_portrait)
        if deg:
            logger.info("orient: model says turn %d degrees", deg)
            out = await asyncio.to_thread(_turn, image_bgr, deg, False)
            applied_deg = deg
    return await asyncio.to_thread(deskew, out), applied_deg, applied_mirrored


import contextvars

_last_orient_deg: contextvars.ContextVar[int] = contextvars.ContextVar("last_orient_deg", default=0)


async def orient(image_bgr: np.ndarray, api_key: str, cache_key: str | None) -> np.ndarray:
    """
    Upright the page whatever way it is held: turned 90/180/270, mirrored (a selfie camera), or tilted.
    """
    out, applied_deg, _ = await orient_with_info(image_bgr, api_key, cache_key)
    _last_orient_deg.set(applied_deg)
    return out


def auto_orient(image_bgr: np.ndarray) -> np.ndarray:
    """Make the page upright whatever way it is held: cardinal turn first (OSD), then the leftover tilt."""
    return deskew(_rotate_cardinal(image_bgr))


# ---------------------------------------------------------------------------
# Camera-mount correction — a DETERMINISTIC counterpart to auto_orient()
# above, for a specific, known physical setup: a camera fixed above the
# desk (e.g. clipped just below or above a laptop) looking straight DOWN
# at the notebook, rather than a normal front-facing camera propped up to
# face it. auto_orient()'s Tesseract-OSD guess is best-effort and can miss
# on a page with little text or low OSD confidence; a teacher who knows
# their station is desk-mounted can instead say so once (PracticeStation.
# camera_mount = "desk") and get the SAME correction applied every single
# capture, no guessing involved. The two are independent — apply_mount_
# correction, when its station is in desk mode, runs BEFORE auto_orient,
# since auto_orient's OSD reads more reliably once the gross rotation is
# already undone.
# ---------------------------------------------------------------------------

def apply_mount_correction(image_bgr: np.ndarray, camera_mount: str) -> np.ndarray:
    """
    "desk" mount: a plain 180° rotation, no mirror/flip — a ROTATION (turn
    the photo upside down) reads correctly once turned back the right way
    up, unlike a MIRROR (reflection), which never reads correctly no
    matter how you turn it. The first attempt at this (90° + a horizontal
    mirror) was wrong — corrected 2026-09-24 after live testing on the
    actual overhead-mounted setup confirmed a plain 180° is what's
    actually needed. (180° is direction-independent — rotating clockwise
    or counterclockwise by 180° lands on the identical result — so there's
    no direction ambiguity left to get wrong here, unlike the 90° case.)
    Any other value (including the default "front") is a no-op.
    """
    if camera_mount != "desk":
        return image_bgr
    return cv2.rotate(image_bgr, cv2.ROTATE_180)


# ---------------------------------------------------------------------------
# Page crop — an overhead camera sees the whole desk, and the page is often only half the photo. The vision API
# shrinks every image to 768 px on its short side, so desk pixels are pixels the handwriting loses. Find the paper
# (the big bright four-sided shape) and flatten it to fill the frame.
# ---------------------------------------------------------------------------

_PAGE_WORK_WIDTH = 500
_PAGE_MIN_AREA, _PAGE_MAX_AREA = 0.2, 0.92  # of the photo; larger means the page already fills it
_PAGE_MIN_CONTRAST = 25  # paper must be clearly brighter than the desk around it


def _order_corners(pts: np.ndarray) -> np.ndarray:
    """Top-left, top-right, bottom-right, bottom-left."""
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float32)


def find_page(image_bgr: np.ndarray) -> np.ndarray | None:
    """The page's four corners (in image pixels, ordered), or None when no clear page stands out from the desk."""
    h, w = image_bgr.shape[:2]
    k = _PAGE_WORK_WIDTH / w
    gray = cv2.cvtColor(cv2.resize(image_bgr, (_PAGE_WORK_WIDTH, max(1, int(h * k)))), cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))  # fill the writing in
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    c = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(c) / mask.size
    if not _PAGE_MIN_AREA <= area <= _PAGE_MAX_AREA:
        return None
    approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
    if len(approx) == 4:
        quad = approx.reshape(4, 2).astype(np.float32)
    else:  # a curled corner or an open notebook: accept its rotated box if the shape is nearly rectangular
        rect = cv2.minAreaRect(c)
        if cv2.contourArea(c) < 0.85 * rect[1][0] * rect[1][1]:
            return None
        quad = cv2.boxPoints(rect).astype(np.float32)
    inside = np.zeros_like(mask)
    cv2.fillPoly(inside, [quad.astype(np.int32)], 255)
    if gray[inside > 0].mean() - gray[inside == 0].mean() < _PAGE_MIN_CONTRAST:
        return None
    centre = quad.mean(axis=0)
    quad = centre + (quad - centre) * 1.02  # a little margin so writing at the edge is not cut
    quad /= k
    quad[:, 0] = quad[:, 0].clip(0, w - 1)
    quad[:, 1] = quad[:, 1].clip(0, h - 1)
    return _order_corners(quad)


def crop_to_page(image_bgr: np.ndarray) -> np.ndarray:
    """The page alone, flattened to a rectangle. Returns the same object when no page is found (callers check `is`)."""
    try:
        quad = find_page(image_bgr)
    except Exception as exc:  # best effort, never blocks grading
        logger.info("crop_to_page: failed (%s) - leaving image as-is", exc)
        return image_bgr
    if quad is None:
        return image_bgr
    tl, tr, br, bl = quad
    w = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    h = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    logger.info("crop_to_page: page found, %dx%d", w, h)
    return cv2.warpPerspective(image_bgr, cv2.getPerspectiveTransform(quad, dst), (w, h), flags=cv2.INTER_CUBIC)


# ---------------------------------------------------------------------------
# Bbox refinement — GPT-4o's own bbox estimate for "where on the page is
# this step" is frequently imprecise (vision-language models are good at
# WHAT is in an image, much weaker at exactly WHERE — a well-documented
# limitation, not a bug in the prompt), which is what actually produces the
# "marking isn't aligned with the writing" complaint (reported 2026-09-24).
# Ink-vs-paper contrast is a strong, reliable signal classical CV handles
# far better than an LLM's spatial guess, so snap the model's rough box to
# the actual dense-ink region found within a generous search window around
# it, instead of trusting the raw coordinates outright.
# ---------------------------------------------------------------------------

def refine_bbox(image_bgr: np.ndarray, bbox: list[float]) -> list[float]:
    """
    Tightens a [x1,y1,x2,y2] bbox (0-1000 normalized space) to the actual
    ink extent found near it. Falls back to the original bbox untouched on
    any failure or when nothing ink-like is found in the search window —
    this is a refinement, never a replacement the caller can't trust.
    """
    try:
        h, w = image_bgr.shape[:2]
        x1, y1, x2, y2 = bbox
        # Pixel-space box from the normalized coordinates.
        px1, py1 = x1 / 1000.0 * w, y1 / 1000.0 * h
        px2, py2 = x2 / 1000.0 * w, y2 / 1000.0 * h
        bw, bh = max(px2 - px1, 1.0), max(py2 - py1, 1.0)

        # Generous search window — the box only needs to be roughly right
        # for this to recover the real extent; padding much beyond the
        # model's guess would risk snapping onto a neighboring line instead.
        pad_x, pad_y = bw * 0.6, bh * 0.6
        sx1 = max(0, int(px1 - pad_x))
        sy1 = max(0, int(py1 - pad_y))
        sx2 = min(w, int(px2 + pad_x))
        sy2 = min(h, int(py2 + pad_y))
        if sx2 - sx1 < 4 or sy2 - sy1 < 4:
            return bbox

        window = image_bgr[sy1:sy2, sx1:sx2]
        gray = cv2.cvtColor(window, cv2.COLOR_BGR2GRAY) if window.ndim == 3 else window
        # Otsu picks the ink/background split automatically — works for
        # both dark pen on light paper and (after the same invert either
        # thresholding polarity would find) a photographed light-on-dark
        # crop; try the more common dark-ink-on-light-page polarity first.
        _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        ink_fraction = float(np.count_nonzero(mask)) / mask.size
        # A sane ink fraction for a line of handwriting in a padded window —
        # far outside this range means Otsu picked up the whole background
        # (near-0) or the whole window is dark (near-1, e.g. a shadow), not
        # actual text, so trust the model's original box instead.
        if ink_fraction < 0.01 or ink_fraction > 0.6:
            return bbox

        ys, xs = np.nonzero(mask)
        rx1, rx2 = int(xs.min()), int(xs.max())
        ry1, ry2 = int(ys.min()), int(ys.max())

        # Back to full-image pixel space, then to the normalized 0-1000
        # space the frontend already expects.
        fx1, fx2 = sx1 + rx1, sx1 + rx2
        fy1, fy2 = sy1 + ry1, sy1 + ry2
        return [
            round(fx1 / w * 1000, 1), round(fy1 / h * 1000, 1),
            round(fx2 / w * 1000, 1), round(fy2 / h * 1000, 1),
        ]
    except Exception as exc:
        logger.info("refine_bbox: failed (%s) — keeping the model's original box", exc)
        return bbox


# ---------------------------------------------------------------------------
# Column-level bbox targeting — given a step's already-detected region
# (typically already passed through refine_bbox above) PLUS a semantic
# place-value column name from Gate D/E-F's column_hint (see
# check_arithmetic_step/check_bare_expression_equality), finds the actual
# digit within that region for that specific column, instead of circling
# the whole line for a carry/borrow mistake that's really about one digit.
#
# Deliberately does NOT ask the vision model for per-digit coordinates —
# that just moves the "LLMs are weak at precise spatial localization"
# problem to a finer grain instead of solving it. The model only ever
# names WHICH column (a text/reasoning task it's actually reliable at);
# this function is what turns that into a real pixel position, the same
# division of labor refine_bbox already uses.
# ---------------------------------------------------------------------------

def _find_ink_column_runs(mask: np.ndarray, min_gap_px: int = 3, min_width_px: int = 3) -> list[tuple[int, int]]:
    """
    Vertical-projection digit segmentation: returns [(x_start, x_end), ...]
    left to right, one per contiguous run of ink-bearing columns in `mask`
    (a binary ink-vs-background image, ink = nonzero). Runs separated by
    fewer than `min_gap_px` blank columns are merged — avoids splitting one
    digit's own stroke gaps (the two humps of an '8', a dotted character)
    into multiple false columns. Runs narrower than `min_width_px` are
    dropped as noise (a stray speck, not a real digit).
    """
    col_has_ink = mask.any(axis=0)
    runs: list[tuple[int, int]] = []
    start = None
    gap = 0
    last_ink_x = -1
    for x, has_ink in enumerate(col_has_ink):
        if has_ink:
            if start is None:
                start = x
            last_ink_x = x
            gap = 0
        elif start is not None:
            gap += 1
            if gap > min_gap_px:
                runs.append((start, last_ink_x))
                start = None
    if start is not None:
        runs.append((start, last_ink_x))
    return [(s, e) for s, e in runs if (e - s + 1) >= min_width_px]


def locate_arithmetic_column(image_bgr: np.ndarray, step_bbox: list[float], column: str) -> list[float] | None:
    """
    Given a step's region (bbox, 0-1000 normalized) known to be a single
    line of column-aligned digits (an addition/subtraction row), finds the
    specific digit cluster for the named place-value `column`
    ("ones"/"tens"/"hundreds"/"thousands"/"ten_thousands" — see
    _PLACE_VALUE_NAMES) and returns ITS bbox.

    Digits are assumed read right-to-left starting from "ones" — standard
    place-value order for a plain integer line. Decimal points aren't
    handled in this version (a "tenths"/"hundredths" column always
    returns None here — the semantic reasoning can still name them, just
    without a precise pixel target yet); reliably telling a decimal point
    apart from a stray ink speck via a simple projection profile isn't
    safe enough to guess at without risking a wrong pixel target, so this
    stays conservative and lets the caller fall back to the step's whole
    bbox instead.

    Returns None (caller should fall back to the step's own bbox) whenever
    this can't locate the column with real confidence — too few digit
    clusters detected, the requested column is further left than what was
    actually found, or any processing failure.
    """
    if column not in _PLACE_VALUE_NAMES:
        return None
    try:
        h, w = image_bgr.shape[:2]
        x1, y1, x2, y2 = step_bbox
        px1, py1 = x1 / 1000.0 * w, y1 / 1000.0 * h
        px2, py2 = x2 / 1000.0 * w, y2 / 1000.0 * h
        bw, bh = max(px2 - px1, 1.0), max(py2 - py1, 1.0)

        # Tighter padding than refine_bbox's general search window — this
        # already trusts step_bbox to be a good estimate of the LINE (it's
        # typically already been through refine_bbox), the job here is
        # just splitting that line into its individual digits.
        pad_x, pad_y = bw * 0.1, bh * 0.2
        sx1 = max(0, int(px1 - pad_x))
        sy1 = max(0, int(py1 - pad_y))
        sx2 = min(w, int(px2 + pad_x))
        sy2 = min(h, int(py2 + pad_y))
        if sx2 - sx1 < 6 or sy2 - sy1 < 6:
            return None

        window = image_bgr[sy1:sy2, sx1:sx2]
        gray = cv2.cvtColor(window, cv2.COLOR_BGR2GRAY) if window.ndim == 3 else window
        _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        ink_fraction = float(np.count_nonzero(mask)) / mask.size
        if ink_fraction < 0.01 or ink_fraction > 0.6:
            return None  # same sanity range as refine_bbox — not actually text

        runs = _find_ink_column_runs(mask)
        if len(runs) < 2:
            return None  # not enough separated digits to confidently pick one out

        place_idx = _PLACE_VALUE_NAMES.index(column)
        if place_idx >= len(runs):
            return None  # this column doesn't exist in what was actually detected

        # Rightmost run = ones, next-to-rightmost = tens, etc.
        gx1, gx2 = runs[-(place_idx + 1)]
        col_mask = mask[:, gx1:gx2 + 1]
        rows_with_ink = np.where(col_mask.any(axis=1))[0]
        if len(rows_with_ink) == 0:
            return None
        gy1, gy2 = int(rows_with_ink.min()), int(rows_with_ink.max())

        fx1, fx2 = sx1 + gx1, sx1 + gx2
        fy1, fy2 = sy1 + gy1, sy1 + gy2
        return [
            round(fx1 / w * 1000, 1), round(fy1 / h * 1000, 1),
            round(fx2 / w * 1000, 1), round(fy2 / h * 1000, 1),
        ]
    except Exception as exc:
        logger.info("locate_arithmetic_column: failed (%s) — falling back to the step's own bbox", exc)
        return None


# ---------------------------------------------------------------------------
# Image encoding for the Vision API — public (not module-private) since
# practice_service.tutor_turn() reuses this exact resize/quality convention
# for the AI Tutor's own vision calls, so every vision call in this app
# encodes images the same way rather than drifting per call site.
# ---------------------------------------------------------------------------

def encode_for_vision(
    img: np.ndarray,
    target_min_dim: int | None = None,
    *,
    max_short_side: int = 768,
    max_long_side: int = 2048,
    quality: int = 80,
) -> str:
    """
    Encode a full page for the Vision API without wasteful upscaling.
    OpenAI's high-detail vision caps the long side at 2048 px and the short side at 768 px,
    so matching those exact bounds in color at quality 80 cuts payload ~3.5x cleanly.
    `target_min_dim` is kept for signature compatibility with older callers.
    """
    _ = target_min_dim
    h, w = img.shape[:2]
    result = img
    short_side, long_side = min(h, w), max(h, w)
    scale = 1.0
    if short_side > max_short_side:
        scale = min(scale, max_short_side / short_side)
    if long_side * scale > max_long_side:
        scale = min(scale, max_long_side / long_side)
    if scale < 1.0:
        result = cv2.resize(
            result,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    ok, buf = cv2.imencode(
        ".jpg", result, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_OPTIMIZE, 1],
    )
    if not ok:
        raise RuntimeError("cv2.imencode failed for vision encoding")
    return base64.b64encode(buf.tobytes()).decode("utf-8")


def encode_crop_for_vision(
    img: np.ndarray,
    *,
    target_height: int = 160,
    max_scale: float = 4.0,
    max_long_side: int = 1536,
    quality: int = 82,
) -> str:
    """
    Encode a magnified single-line crop (used by reread_step before blaming a child).
    Enlarges small crops up to `target_height` (capped at `max_scale` and `max_long_side`)
    so small digits and signs stay crisp.
    """
    h, w = img.shape[:2]
    result = img
    if h < target_height and h > 0:
        scale = min(max_scale, target_height / h)
        if max(h, w) * scale > max_long_side:
            scale = max_long_side / max(h, w)
        if scale > 1.0:
            result = cv2.resize(
                result,
                (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                interpolation=cv2.INTER_CUBIC,
            )
    rh, rw = result.shape[:2]
    if max(rh, rw) > max_long_side:
        sc = max_long_side / max(rh, rw)
        result = cv2.resize(
            result,
            (max(1, int(round(rw * sc))), max(1, int(round(rh * sc)))),
            interpolation=cv2.INTER_AREA,
        )
    ok, buf = cv2.imencode(
        ".jpg", result, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_OPTIMIZE, 1],
    )
    if not ok:
        raise RuntimeError("cv2.imencode failed for crop vision encoding")
    return base64.b64encode(buf.tobytes()).decode("utf-8")


_ZOOM_MIN_SHORT_SIDE = 1100  # below this the API's 768 px resize loses little, so halves would not help


def zoom_halves(img: np.ndarray) -> list[np.ndarray]:
    """Two overlapping halves (60% each) along the page's long side, or [] when the page is too small to gain."""
    h, w = img.shape[:2]
    if min(h, w) < _ZOOM_MIN_SHORT_SIDE:
        return []
    if h >= w:
        cut = int(h * 0.6)
        return [img[:cut], img[h - cut:]]
    cut = int(w * 0.6)
    return [img[:, :cut], img[:, w - cut:]]


# ---------------------------------------------------------------------------
# Subject normalization — shared by extraction (below) and validation
# (practice_service.py's _build_validate_system_prompt). Lives here rather
# than in practice_service.py since practice_service already depends on
# this module, not the other way around — practice_service imports
# _normalize_subject_key from here rather than duplicating it.
# ---------------------------------------------------------------------------

# Keyword match, not exact equality — question.subject is free text a
# teacher typed or an LLM generated ("Math", "Maths", "Grade 8 Mathematics"),
# never a closed enum. First match wins; order doesn't matter here since the
# keyword sets don't overlap. "social science"/"social studies" included
# under history — the common CBSE subject name that history questions are
# actually filed under, not a standalone civics/geography specialization.
_SUBJECT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "math": ("math",),  # matches math, maths, mathematics
    "physics": ("physics",),
    "chemistry": ("chemistry", "chemical"),
    "history": ("history", "social science", "social studies"),
    "language": (
        "english", "hindi", "tamil", "telugu", "kannada", "malayalam",
        "marathi", "gujarati", "punjabi", "bengali", "urdu", "sanskrit",
        "french", "spanish", "german", "language", "grammar", "literature",
    ),
}


def _normalize_subject_key(subject: str | None) -> str:
    """Maps free-text question.subject to one of the specialized rubric/
    extraction-addendum keys, or "other" (no addendum) for anything
    unrecognized. "other" is a real, intended outcome for subjects without
    a written specialization yet (biology, civics, geography, computer
    science, ...), not a failure case."""
    if not subject:
        return "other"
    s = subject.lower()
    for key, keywords in _SUBJECT_KEYWORDS.items():
        if any(kw in s for kw in keywords):
            return key
    return "other"


# ---------------------------------------------------------------------------
# Gates B/C — step extraction (OpenAI vision)
# ---------------------------------------------------------------------------

_STEP_EXTRACTION_PROMPT = """You are reading a student's handwritten work on ONE \
specific practice question, photographed from a notebook page. The question is:

"{question_text}"

Extract the student's written steps IN THE ORDER THEY APPEAR on the page, \
preserving spatial/top-to-bottom order. This works for any subject — math \
working, a labeled diagram, a written explanation, a chemical equation, \
whatever the student actually wrote.

Output ONLY a JSON object of this shape:
{{
  "steps": [
    {{"text": "<transcribed step, verbatim>", "bbox": [x1,y1,x2,y2], "confidence": <0-100 int>, "for": "this" | "other"}}
  ],
  "overall_confidence": <0-100 int>,
  "empty_reason": "<"none" if steps were found, otherwise "illegible" | "off_topic" | "blank">",
  "diagram_context": "<see rule below — a short factual description of the QUESTION's own labeled figure, or null>"
}}

bbox is [x1,y1,x2,y2] in a 0-1000 normalized coordinate space (top-left origin).
RULES:
- Confidence reflects YOUR certainty READING the text/handwriting — a page that \
is perfectly sharp and well-lit should get HIGH confidence even if it turns out \
to be the wrong page; legibility and topical relevance are different things and \
must not be conflated into one low number.
- Transcribe mathematical/scientific notation EXACTLY as written, preserving the \
distinction between visually similar constructs — a superscript exponent (x²) is \
NOT the same as a subscript (x₂) or a multiplication (x·2); an integral sign, a \
summation, a partial-derivative ∂, a vector arrow, a Δ, and a → are all distinct \
symbols with different meanings and must not be normalized into plain text that \
loses that distinction. This also covers: a limit expression (lim, with its \
"approaches" subscript and target value) vs a bare fraction; the infinity \
symbol ∞ vs a sideways 8 or the letter "x"; a matrix's bracket/row/column \
layout (transcribe every entry in its actual position, don't collapse it to a \
single line of numbers); degree (°) vs radian notation, and an angle name \
(∠ABC) vs a plain letter; and the exact named polygon/shape drawn or labeled \
(count vertices/sides rather than guessing from a common shape name). Where \
the handwritten form is genuinely ambiguous even at full resolution, \
transcribe your best reading and let a LOWER per-step confidence carry that \
uncertainty — don't silently pick whichever reading seems more \
"textbook-plausible" if the ink itself doesn't clearly support it.
- The question is given ONLY so you can tell whether the page is about it. It must never influence what you transcribe. Copy every digit, sign and \
word exactly as the ink shows, even when it is wrong, differs from the question, or you could work out a different answer. A child who wrote \
"3 + 13 = 26" under the question "3 x 13" wrote exactly that: never turn it into "3 x 13 = 39".
- Multiple questions on one notebook page: still transcribe every written step verbatim, and set "for" to "this" if the step belongs to THIS \
question's block of work or "other" if it clearly belongs to an earlier or separate question elsewhere on the page (for example a previously solved \
problem above or beside the current work). Select strictly by block of work, never by correctness: a miscopied or wrong version of THIS question \
is STILL "this", and anything uncertain MUST be tagged "this".
- Never invent steps that aren't actually written on the page.
- Do not solve the question yourself or add any step the student didn't write.
- If steps is empty, "empty_reason" MUST explain why, distinguishing three \
different cases a downstream system needs to react to differently:
  - "illegible": the photo itself is blurry, dark, glare-washed or too distant \
to read — a RECAPTURE would fix this.
  - "off_topic": the page is clearly legible but is not the student working on \
THIS question — e.g. a different topic, an unrelated textbook page, or a \
reference page rather than the student's own attempt. A recapture of the SAME \
page won't fix this; the student needs to be looking at the right page/question.
  - "blank": the page is legible and clearly blank or has no attempt started yet.
- "diagram_context": if the QUESTION ITSELF includes a labeled figure printed \
or drawn on the page — a circuit, a geometric figure, a graph, a labeled \
diagram — describe its labeled values/layout factually in one or two short \
sentences (e.g. "Series circuit: 12V battery, R1=4Ω, R2=2Ω" or "Right \
triangle, angle 30° at vertex B, hypotenuse 10cm"). This is about the \
QUESTION's own figure, never the student's written work — those stay in \
"steps" as usual, don't duplicate them here. Reason: a downstream grading \
step only sees the transcribed text, never the photo itself — without this, \
a diagram's own labeled values are invisible to it whenever the question's \
own text doesn't happen to restate every value. Set this to null when the \
page has no such figure, or when you're not confident enough in what its \
labels actually say to state it as fact — a wrong "diagram_context" would \
actively mislead grading, worse than leaving it null.
{subject_addendum}\
- Output ONLY the JSON object, no markdown fences, no other text."""

# =============================================================================
# Subject-specialized extraction guidance — what to pay EXTRA attention to
# while TRANSCRIBING, distinct from practice_service.py's validation
# addenda (which are about judging correctness AFTER transcription). Reuses
# _normalize_subject_key/_SUBJECT_KEYWORDS above, so "Math"/"Maths"/
# "Physics"/etc. route to the same subject bucket in both places. A
# misread symbol defeats even a perfect validation rubric downstream, so
# this exists as its own thing rather than folding into the extraction
# prompt's one generic notation-fidelity bullet (added 2026-09-25).
_MATH_EXTRACTION_ADDENDUM = (
    "- Math-specific: look extra carefully at fraction bars vs division "
    "signs, exponent/subscript placement, and degree (°) marks — these are "
    "the constructs most often lost in a quick transcription. For a "
    "matrix, transcribe EVERY entry in its row/column position, never "
    "collapse it to a flat list of numbers.\n"
)
_PHYSICS_EXTRACTION_ADDENDUM = (
    "- Physics-specific: transcribe unit symbols exactly as written (N, "
    "kg, m/s², Ω, ...) — never drop a unit or guess one that wasn't "
    "actually written. Preserve vector notation (an arrow or bold mark "
    "over a variable) as distinct from the same letter used as a scalar. "
    "Transcribe negative signs carefully — a physics sign error often "
    "starts as a misread minus sign, not a real calculation mistake.\n"
)
_CHEMISTRY_EXTRACTION_ADDENDUM = (
    "- Chemistry-specific: distinguish a SUBSCRIPT atom count (H₂O) from "
    "a SUPERSCRIPT ionic charge (Na⁺) — these look similar in handwriting "
    "but mean something completely different. Transcribe reaction arrows "
    "exactly (→ one-way vs ⇌ reversible), any state symbols (s)/(l)/(g)/(aq) "
    "if written, and coefficient placement in front of a formula (2H₂O, "
    "not H₂O2).\n"
)
_HISTORY_EXTRACTION_ADDENDUM = (
    "- History-specific: transcribe proper nouns — names, places, dates — "
    "exactly as written, even if a name looks misspelled or a date looks "
    "wrong to you. Do NOT silently \"correct\" it to the name/date you'd "
    "expect; transcribe what's actually on the page and let a lower "
    "confidence carry any genuine illegibility.\n"
)
_LANGUAGE_EXTRACTION_ADDENDUM = (
    "- Language-specific: transcribe EXACTLY as written, including any "
    "spelling, grammar, or punctuation errors the student actually made — "
    "do NOT auto-correct or clean up their language. Getting this right "
    "matters more here than for any other subject: grammar and spelling "
    "correctness is literally what gets graded downstream, so \"fixing\" it "
    "during transcription would make it impossible to grade accurately.\n"
)

_EXTRACTION_SUBJECT_ADDENDA: dict[str, str] = {
    "math": _MATH_EXTRACTION_ADDENDUM,
    "physics": _PHYSICS_EXTRACTION_ADDENDUM,
    "chemistry": _CHEMISTRY_EXTRACTION_ADDENDUM,
    "history": _HISTORY_EXTRACTION_ADDENDUM,
    "language": _LANGUAGE_EXTRACTION_ADDENDUM,
}

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


async def extract_steps(
    image_bgr: np.ndarray,
    question_text: str,
    api_key: str,
    timeout_sec: int = 30,
    subject: str | None = None,
    model: str = "gpt-4o",
    zoom: bool = False,
) -> dict:
    """
    Returns {"steps": [{"text","bbox","confidence"}...], "overall_confidence": float 0-1}

    zoom also sends two magnified, overlapping halves of the page (see zoom_halves) so small writing keeps its detail.
    On any failure returns {"steps": [], "overall_confidence": 0.0, "error": "..."}
    — caller (Gate B) treats overall_confidence 0 the same as "recapture needed",
    never as "student wrote nothing wrong".

    subject (question.subject, free text) selects an extraction addendum —
    what to pay EXTRA attention to while transcribing THIS subject's
    notation — via the same _normalize_subject_key routing
    practice_service.py's validation rubrics use. None/unrecognized is a
    real, intended outcome (no addendum, base prompt only), not a failure.
    """
    if not api_key:
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": "no_api_key"}

    try:
        from app import llm_client
        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model(model, vision=True)
    except ImportError:
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": "openai_client_unavailable"}
    except Exception as exc:
        logger.warning("Practice step extraction: client setup failed: %s", exc)
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": str(exc)}

    try:
        b64 = await asyncio.to_thread(encode_for_vision, image_bgr)
        halves = [await asyncio.to_thread(encode_for_vision, x) for x in zoom_halves(image_bgr)] if zoom else []
    except Exception as exc:
        logger.warning("Practice step extraction: encode failed: %s", exc)
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": "encode_failed"}

    subject_addendum = _EXTRACTION_SUBJECT_ADDENDA.get(_normalize_subject_key(subject), "")
    prompt = _STEP_EXTRACTION_PROMPT.format(question_text=question_text[:1000], subject_addendum=subject_addendum)
    if halves:
        side = "top and bottom" if image_bgr.shape[0] >= image_bgr.shape[1] else "left and right"
        prompt += (
            f"\n\nImage 1 is the whole page. Images 2 and 3 are the {side} halves of the SAME page, magnified and "
            "overlapping in the middle: read small or faint writing from them, but list each step only once, and give "
            "every bbox in image 1's coordinates."
        )

    try:
        resp = await client.chat.completions.create(
            model=resolved_model,
            temperature=0,
            timeout=timeout_sec,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        # "detail": "high" is not optional here — without it
                        # the API defaults to "auto", which can silently fall
                        # back to a much lower effective resolution regardless
                        # of how sharp the source photo actually is. That's a
                        # near-perfect match for "clear photo, reported
                        # illegible, wrong transcription" (reported
                        # 2026-09-19) — this is the SAME setting the main
                        # board-OCR path (ocr_engine.py) already uses for the
                        # same reason (reading handwritten text accurately);
                        # this call was just missing it.
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
                        *({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{h}", "detail": "high"}} for h in halves),
                    ],
                }
            ],
        )
        content = resp.choices[0].message.content or ""
    except Exception as exc:
        logger.warning("Practice step extraction: vision call failed: %s", exc)
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": str(exc)}

    match = _JSON_BLOCK.search(content)
    if not match:
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": "no_json_in_response"}

    try:
        data = json.loads(match.group(0))
    except (json.JSONDecodeError, ValueError):
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": "invalid_json"}

    raw_steps = data.get("steps") or []
    steps = []
    dropped_other: list[str] = []
    for s in raw_steps:
        if not isinstance(s, dict) or not s.get("text"):
            continue
        text = str(s["text"]).strip()
        if not text:
            continue
        step_for = str(s.get("for") or "this").strip().lower()
        if step_for == "other":
            dropped_other.append(text)
            continue
        conf = s.get("confidence", 0)
        try:
            conf = max(0.0, min(1.0, float(conf) / 100.0))
        except (TypeError, ValueError):
            conf = 0.5
        bbox = s.get("bbox")
        if not (isinstance(bbox, list) and len(bbox) == 4):
            bbox = None
        steps.append({"text": text, "bbox": bbox, "confidence": round(conf, 3)})
    if dropped_other:
        logger.info("Practice step extraction: dropped %d step(s) tagged for another question: %r", len(dropped_other), dropped_other)

    overall = data.get("overall_confidence", 0)
    try:
        overall = max(0.0, min(1.0, float(overall) / 100.0))
    except (TypeError, ValueError):
        overall = (sum(s["confidence"] for s in steps) / len(steps)) if steps else 0.0

    empty_reason = data.get("empty_reason", "none")
    if not steps and dropped_other:
        empty_reason = "off_topic"
    elif empty_reason not in ("none", "illegible", "off_topic", "blank", "error"):
        empty_reason = "illegible"  # unrecognized value — fail toward "ask for a recapture", not silence

    diagram_context = data.get("diagram_context")
    diagram_context = str(diagram_context).strip() if diagram_context else None

    return {
        "steps": steps, "overall_confidence": round(overall, 3), "empty_reason": empty_reason,
        "diagram_context": diagram_context,
    }


# ---------------------------------------------------------------------------
# Re-read before blaming — a misread digit or sign ("85" read as "86") turns correct work into a "mistake", the
# worst thing the coach can say. Before a step is marked wrong, look at that one line again, magnified.
# ---------------------------------------------------------------------------

_REREAD_PROMPT = """This is a magnified crop of ONE line of a student's handwritten work on the question:
"{question_text}"

A first reading of this line was: "{first}"
That reading may be wrong. Read the ink itself, character by character: digits, signs, exponents, decimal points,
units. Transcribe exactly what is written in the line at the centre of the crop (ignore cut-off lines above or below).
Do not fix the student's mistakes and do not solve anything.
Output ONLY JSON: {{"text": "<the line as written>", "confidence": <0-100 int>}}"""


def crop_step(image_bgr: np.ndarray, bbox: list[float]) -> np.ndarray | None:
    """The step's box (0-1000 coordinates) with room around it, or None for a degenerate box."""
    h, w = image_bgr.shape[:2]
    x1, y1, x2, y2 = (bbox[0] * w / 1000, bbox[1] * h / 1000, bbox[2] * w / 1000, bbox[3] * h / 1000)
    pw, ph = (x2 - x1) * 0.1 + 10, (y2 - y1) * 0.3 + 10
    x1, x2 = int(max(0, x1 - pw)), int(min(w, x2 + pw))
    y1, y2 = int(max(0, y1 - ph)), int(min(h, y2 + ph))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    return image_bgr[y1:y2, x1:x2]


async def reread_step(
    image_bgr: np.ndarray, bbox: list[float], question_text: str, first: str, api_key: str,
    model: str = "gpt-4o", timeout_sec: int = 20,
) -> tuple[str, float] | None:
    """(text, confidence 0-1) from a magnified look at one step, or None when it cannot be done."""
    crop = crop_step(image_bgr, bbox)
    if crop is None or not api_key:
        return None
    try:
        from app import llm_client

        b64 = await asyncio.to_thread(encode_crop_for_vision, crop)
        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model(model, vision=True)
        resp = await client.chat.completions.create(
            model=resolved_model, temperature=0, timeout=timeout_sec, response_format={"type": "json_object"},
            messages=[{"role": "user", "content": [
                {"type": "text", "text": _REREAD_PROMPT.format(question_text=question_text[:500], first=first[:300])},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
            ]}],
        )
        data = json.loads(resp.choices[0].message.content or "{}")
        text = str(data.get("text") or "").strip()
        conf = max(0.0, min(1.0, float(data.get("confidence", 0)) / 100))
    except Exception as exc:
        logger.info("reread_step: failed (%s)", exc)
        return None
    return (text, conf) if text else None


def _ink_mask(image_bgr: np.ndarray, region: list[float], pad: float = 150.0) -> np.ndarray | None:
    """A binary mask of the pen strokes inside a rough region (0-1000 of the photo), for measuring how the writing is tilted."""
    h, w = image_bgr.shape[:2]
    x1, y1, x2, y2 = region
    sx1, sy1 = int(max(0, x1 - pad) / 1000 * w), int(max(0, y1 - pad) / 1000 * h)
    sx2, sy2 = int(min(1000, x2 + pad) / 1000 * w), int(min(1000, y2 + pad) / 1000 * h)
    if sx2 - sx1 < 12 or sy2 - sy1 < 12:
        return None
    win = cv2.cvtColor(image_bgr[sy1:sy2, sx1:sx2], cv2.COLOR_BGR2GRAY)
    k = 360 / max(win.shape)
    if k < 1:
        win = cv2.resize(win, (max(1, int(win.shape[1] * k)), max(1, int(win.shape[0] * k))), interpolation=cv2.INTER_AREA)
    bg = cv2.GaussianBlur(cv2.dilate(win, np.ones((7, 7), np.uint8)), (0, 0), max(6.0, min(win.shape) / 6))
    diff = bg.astype(np.int16) - win.astype(np.int16)
    thr = max(14.0, min(40.0, 0.45 * float(np.percentile(diff, 99.7))))
    mask = (diff > thr).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask)
    keep = np.zeros_like(mask)
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if area >= 6 and max(bw, bh) <= 0.3 * min(win.shape):
            keep[lab == i] = 1
    return keep if keep.sum() >= 30 else None


def writing_tilt(mask: np.ndarray) -> float:
    """
    How far (degrees, -45 to 45) the writing is tilted from the picture's axes. The mask is turned through every angle and the one where
    the strokes pile up into the sharpest rows (or columns, if the page lies on its side) wins; written lines separate best when aligned.
    A pen stroke mask of two short lines is too sparse for a principal-axis fit, which is why this is a profile search.
    """
    h, w = mask.shape
    side = int(np.hypot(h, w)) + 2
    canvas = np.zeros((side, side), np.uint8)
    oy, ox = (side - h) // 2, (side - w) // 2
    canvas[oy : oy + h, ox : ox + w] = mask * 255
    best, best_angle = -1.0, 0.0
    for angle in range(-45, 45, 1):
        rot = cv2.warpAffine(canvas, cv2.getRotationMatrix2D((side / 2, side / 2), angle, 1.0), (side, side), flags=cv2.INTER_NEAREST)
        rows, cols = rot.sum(axis=1).astype(np.float64), rot.sum(axis=0).astype(np.float64)
        score = max(rows.var(), cols.var())
        if score > best:
            best, best_angle = score, float(angle)
    return best_angle


def rotate_expand(image_bgr: np.ndarray, angle: float) -> np.ndarray:
    """The image turned by `angle` degrees (counter-clockwise positive, as OpenCV does), grown so nothing is cut off, on white."""
    h, w = image_bgr.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(image_bgr, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))


async def straighten(image_bgr: np.ndarray, texts: list[str], api_key: str, model: str = "gpt-4o", known_upright: bool = False) -> np.ndarray:
    """
    The photo with its writing level and upright, for drawing a circle on. Two separate problems, solved separately: a labelled-cell look finds
    where the writing is, the strokes there give the tilt (modulo 90 degrees), and then a vote among the four quarter-turns picks the upright one.
    Returns the photo itself when nothing needed doing or a step could not be done.
    """
    out = image_bgr
    try:
        cells = await locate_lines(image_bgr, texts, api_key, model)
        if cells:
            region = [min(b[0] for b in cells), min(b[1] for b in cells), max(b[2] for b in cells), max(b[3] for b in cells)]
            mask = _ink_mask(image_bgr, region)
            if mask is not None:
                tilt = writing_tilt(mask)
                if abs(tilt) >= 3:
                    logger.info("straighten: writing tilted %.0f degrees", tilt)
                    out = rotate_expand(image_bgr, -tilt)
        turn = 0 if known_upright else await upright_degrees(out, api_key, model)   # a page just read cleanly is already the right way up: skip four vision calls
        if turn:
            out = cv2.rotate(out, {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}[turn])
    except Exception as exc:
        logger.info("straighten: failed (%s)", exc)
        return image_bgr
    return out


async def upright_degrees(image_bgr: np.ndarray, api_key: str, model: str = "gpt-4o") -> int:
    """
    Clockwise degrees (0, 90, 180 or 270) that stand the handwriting upright. Asking a vision model "how many degrees" is unreliable (it said 180
    for a page lying on its side), and reading the page works in every orientation, so the four turns are shown side by side, labelled, and
    the model is asked which one has the writing upright. It is asked four times with the pictures in a different order each time, and a turn is made only
    when one turn has at least two of the four votes and more than any other; otherwise 0.
    """
    if not api_key:
        return 0
    cands = {0: image_bgr, 90: cv2.rotate(image_bgr, cv2.ROTATE_90_CLOCKWISE), 180: cv2.rotate(image_bgr, cv2.ROTATE_180),
             270: cv2.rotate(image_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)}

    def sheet(order: list[int]) -> str:
        tiles = []
        for label, deg in zip("ABCD", order):
            im = cands[deg]
            k = 400 / max(im.shape[:2])
            im = cv2.resize(im, (max(1, int(im.shape[1] * k)), max(1, int(im.shape[0] * k))))
            canvas = np.full((444, 444, 3), 255, np.uint8)
            canvas[30 : 30 + im.shape[0], 2 : 2 + im.shape[1]] = im[:410, :440]
            cv2.putText(canvas, label, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 200), 2)
            tiles.append(canvas)
        return encode_for_vision(np.vstack([np.hstack(tiles[:2]), np.hstack(tiles[2:])]), target_min_dim=512)

    async def pick(order: list[int]) -> int | None:
        try:
            from app import llm_client

            client = llm_client.get_chat_client(api_key)
            resolved_model = llm_client.resolve_chat_model(model, vision=True)
            resp = await client.chat.completions.create(
                model=resolved_model, temperature=0, timeout=25, response_format={"type": "json_object"},
                messages=[{"role": "user", "content": [
                    {"type": "text", "text": "Four copies of the same photo of a handwritten page, each turned a different way and labelled A, B, C and D. "
                                             "Exactly one shows the handwriting upright (readable left to right, top to bottom, letters the right way up). "
                                             'Which one? JSON: {"upright": "A" | "B" | "C" | "D"}'},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + sheet(order), "detail": "high"}},
                ]}],
            )
            got = str(json.loads(resp.choices[0].message.content or "{}").get("upright", "")).strip().upper()
            return dict(zip("ABCD", order)).get(got)
        except Exception as exc:
            logger.info("upright_degrees: failed (%s)", exc)
            return None

    votes = [v for v in await asyncio.gather(pick([0, 90, 180, 270]), pick([180, 270, 0, 90]), pick([90, 180, 270, 0]), pick([270, 0, 90, 180])) if v is not None]
    tally = sorted(((votes.count(d), d) for d in set(votes)), reverse=True)
    logger.info("upright_degrees: votes %s", votes)
    if not tally or tally[0][0] < 2 or (len(tally) > 1 and tally[1][0] == tally[0][0]):
        return 0
    return tally[0][1]


def ink_lines(image_bgr: np.ndarray, region: list[float], pad: float = 150.0) -> list[list[float]]:
    """
    Every line of pen strokes inside a rough region (0-1000 of the photo), top to bottom, each as a tight box. Strokes are pixels clearly darker
    than the paper right around them, so uneven light across the page does not matter. Strokes whose heights overlap form one line. The region is
    widened by `pad` because it comes from coarse cells and can be a row out; the caller picks the line that is nearest where it expected one.
    """
    try:
        h, w = image_bgr.shape[:2]
        x1, y1, x2, y2 = region
        sx1, sy1 = int(max(0, x1 - pad) / 1000 * w), int(max(0, y1 - pad) / 1000 * h)
        sx2, sy2 = int(min(1000, x2 + pad) / 1000 * w), int(min(1000, y2 + pad) / 1000 * h)
        if sx2 - sx1 < 12 or sy2 - sy1 < 12:
            return []
        win = cv2.cvtColor(image_bgr[sy1:sy2, sx1:sx2], cv2.COLOR_BGR2GRAY)
        sigma = max(8.0, min(win.shape) / 6)
        bg = cv2.GaussianBlur(cv2.dilate(win, np.ones((15, 15), np.uint8)), (0, 0), sigma)   # dilate first so strokes do not pull the paper level down
        diff = bg.astype(np.int16) - win.astype(np.int16)
        thr = max(14.0, min(40.0, 0.45 * float(np.percentile(diff, 99.7))))   # faint pencil needs a lower bar than a dark pen
        ink = (diff > thr).astype(np.uint8)
        _, _, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(ink, np.ones((3, 3), np.uint8)))
        blobs = sorted(((x, y, x + bw, y + bh) for x, y, bw, bh, area in stats[1:]
                        if area >= 12 and max(bw, bh) <= 0.3 * min(win.shape)), key=lambda b: b[1])   # a pen stroke is small; a pipe or a page edge is not
        rows: list[list[tuple]] = []
        for b in blobs:
            if rows and b[1] <= max(r[3] for r in rows[-1]) + 4:     # starts inside (or just under) the previous row: same line
                rows[-1].append(b)
            else:
                rows.append([b])
        out = []
        for r in rows:
            # handwriting is one clump: keep the clump holding most strokes, and drop stray marks (a pipe, a stain) lying far to either side
            r = sorted(r, key=lambda t: t[0])
            gap = 2.2 * max(20.0, float(np.median([t[3] - t[1] for t in r])))
            clumps, cur = [], [r[0]]
            for t in r[1:]:
                if t[0] - max(c[2] for c in cur) > gap:
                    clumps.append(cur)
                    cur = [t]
                else:
                    cur.append(t)
            clumps.append(cur)
            best = max(clumps, key=lambda c: sum((t[2] - t[0]) * (t[3] - t[1]) for t in c))
            out.append([min(t[0] for t in best), min(t[1] for t in best), max(t[2] for t in best), max(t[3] for t in best)])
        return [[round((sx1 + r[0]) / w * 1000, 1), round((sy1 + r[1]) / h * 1000, 1), round((sx1 + r[2]) / w * 1000, 1), round((sy1 + r[3]) / h * 1000, 1)]
                for r in out]
    except Exception as exc:
        logger.info("ink_lines: failed (%s)", exc)
        return []


def nearest_line(lines: list[list[float]], cell_box: list[float]) -> list[float] | None:
    """The ink line whose middle is closest (vertically) to the middle of the coarse cell box."""
    if not lines:
        return None
    cy = (cell_box[1] + cell_box[3]) / 2
    return min(lines, key=lambda r: abs((r[1] + r[3]) / 2 - cy))


_CELLS = 10   # the photo is cut into _CELLS x _CELLS labelled cells


def _grid_image(image_bgr: np.ndarray) -> np.ndarray:
    """A copy cut into labelled cells (columns A-J, rows 1-10), the label small in each cell's corner so the writing stays readable."""
    h, w = image_bgr.shape[:2]
    k = 1000 / max(h, w)
    im = cv2.resize(image_bgr, (int(w * k), int(h * k))) if k < 1 else image_bgr.copy()
    H, W = im.shape[:2]
    for i in range(_CELLS + 1):
        x, y = int(i * W / _CELLS), int(i * H / _CELLS)
        cv2.line(im, (x, 0), (x, H - 1), (0, 140, 255), 1)
        cv2.line(im, (0, y), (W - 1, y), (0, 140, 255), 1)
    for r in range(_CELLS):
        for c in range(_CELLS):
            cv2.putText(im, f"{chr(65 + c)}{r + 1}", (int(c * W / _CELLS) + 3, int(r * H / _CELLS) + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 255), 1, cv2.LINE_AA)
    return im


def _cell_box(cells: list[str]) -> list[float] | None:
    """The 0-1000 box covering a list of cell labels like "F3", or None when none of them is a valid label."""
    cols, rows = [], []
    for c in cells:
        m = re.fullmatch(r"\s*([A-Ja-j])\s*(10|[1-9])\s*", str(c))
        if m:
            cols.append(ord(m.group(1).upper()) - 65)
            rows.append(int(m.group(2)) - 1)
    if not cols:
        return None
    n = 1000 / _CELLS
    return [min(cols) * n, min(rows) * n, (max(cols) + 1) * n, (max(rows) + 1) * n]


async def locate_lines(image_bgr: np.ndarray, texts: list[str], api_key: str, model: str = "gpt-4o", timeout_sec: int = 30) -> list[list[float]] | None:
    """
    Where each written line is, as a box (0-1000 of the photo). The extraction call returns placeholder-looking boxes ([100,200,300,250]) and
    a model cannot read coordinates off a bare photo, but it can say which labelled cell a piece of writing sits in. So the photo is cut into
    labelled cells and the model names the cells each line covers; the box is those cells. One box per text, or None when unusable. The
    caller tightens each box onto the ink.
    """
    if not api_key or not texts:
        return None
    try:
        from app import llm_client

        b64 = await asyncio.to_thread(encode_for_vision, _grid_image(image_bgr))
        listing = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model(model, vision=True)
        resp = await client.chat.completions.create(
            model=resolved_model, temperature=0, timeout=timeout_sec, response_format={"type": "json_object"},
            messages=[{"role": "user", "content": [
                {"type": "text", "text": "This photo is cut into cells by orange lines. Each cell has a small red label in its top-left corner: a column letter (A-J, left to right) "
                                         "and a row number (1-10, top to bottom), e.g. C4. These handwritten lines are on the page:\n" + listing + "\n"
                                         "For each line, list the labels of the cells that its handwriting touches. Reply ONLY JSON: "
                                         '{"lines": [["C4", "D4"], ...]} with one list per line, in the same order.'},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
            ]}],
        )
        lines = json.loads(resp.choices[0].message.content or "{}").get("lines") or []
        boxes = [_cell_box(x) if isinstance(x, list) else None for x in lines[: len(texts)]]
        return boxes if len(boxes) == len(texts) and all(boxes) else None
    except Exception as exc:
        logger.info("locate_lines: failed (%s)", exc)
        return None


_BLIND_PROMPT = """Copy the HANDWRITTEN lines on this page, top to bottom, exactly as written, character by character: every digit, every sign
(+ - x / = and so on), every letter. Ignore printed text. The writer may have made mistakes; copy them as they are. Do not correct, simplify,
complete or solve anything, and do not guess what they meant.
Output ONLY JSON: {"lines": ["<handwritten line 1>", "<line 2>", ...]}"""

_SKELETON_KEEP = re.compile(r"[0-9+*/]")   # handwriting blurs "=" and "-" and the dots, so only digits and + x / are compared


def math_skeleton(text: str) -> str:
    """Only the digits and the + x / signs of a line, with the look-alike signs made one: what must match for two readings to agree."""
    t = (text or "").lower().replace("\u00d7", "*").replace("\u00b7", "*").replace("\u00f7", "/").replace("\u2212", "-").replace("\u2013", "-").replace(":", "/")
    t = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", t)       # "3 x 13" is a multiplication, not the letter x
    return "".join(_SKELETON_KEEP.findall(t))


def _is_subsequence(small: str, big: str) -> bool:
    it = iter(big)
    return all(ch in it for ch in small)


async def blind_page_read(
    image_bgr: np.ndarray, api_key: str, model: str = "gpt-4o", timeout_sec: int = 30, *, is_crop: bool = False,
) -> list[str] | None:
    """The page's handwriting read by a model that is told neither the question nor the first reading, so it cannot lean toward the expected answer."""
    if not api_key:
        return None
    try:
        from app import llm_client

        encoder = encode_crop_for_vision if is_crop else encode_for_vision
        b64 = await asyncio.to_thread(encoder, image_bgr)
        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model(model, vision=True)
        resp = await client.chat.completions.create(
            model=resolved_model, temperature=0, timeout=timeout_sec, response_format={"type": "json_object"},
            messages=[{"role": "user", "content": [
                {"type": "text", "text": _BLIND_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
            ]}],
        )
        data = json.loads(resp.choices[0].message.content or "{}")
        lines = [str(x).strip() for x in (data.get("lines") or []) if str(x).strip()]
    except Exception as exc:
        logger.info("blind_page_read: failed (%s)", exc)
        return None
    return lines


async def verify_steps(
    image_bgr: np.ndarray,
    extraction: dict,
    api_key: str,
    model: str = "gpt-4o",
    *,
    blind_task: asyncio.Task | None = None,
    blind_lines: list[str] | None = None,
) -> dict:
    """
    The first reading is made knowing the question, and a vision model will quietly write the answer it expects ("3 + 13 = 26" read as
    "3 x 13 = 39"). So when the steps hold numbers, the page is read AGAIN with no question and no first reading. The digits and signs of
    the first reading must all appear, in order, in that blind reading. If they do not, the two readings disagree about what the child wrote,
    and nobody is marked on a guess: the step is flagged and the child is asked to rewrite it clearly. Never raises: on any failure the first
    reading stands.

    Optional `blind_task` (a speculative `blind_page_read` launched alongside extraction) or pre-fetched `blind_lines` (e.g. reused by the
    zoom path on the same image) avoids paying a second serial round-trip while preserving identical retry-on-empty and failure semantics.
    """
    steps = extraction.get("steps") or []
    first = "".join(math_skeleton(s.get("text", "")) for s in steps)
    if not api_key or not any(ch.isdigit() for ch in first):
        return extraction
    if blind_lines is not None:
        lines: list[str] | None = list(blind_lines)
    elif blind_task is not None:
        try:
            lines = await blind_task
        except Exception as exc:
            logger.info("verify_steps: overlapped blind read failed (%s)", exc)
            lines = None
    else:
        lines = await blind_page_read(image_bgr, api_key, model)
    if lines == []:  # an empty answer is a failed read, not a disagreement: ask once more
        lines = await blind_page_read(image_bgr, api_key, model)
    if not lines:  # still nothing: there is no second opinion to compare, so the first reading stands (unverified)
        return extraction
    blind = "".join(math_skeleton(x) for x in lines)
    extraction["blind_lines"] = lines
    if _is_subsequence(first, blind):
        for s in steps:
            s["verified"] = True
        return extraction
    logger.info("verify_steps: first read %r but a blind read of the page says %r", [s.get("text") for s in steps], lines)
    for s in steps:
        s["verified"] = False
    extraction["overall_confidence"] = min(float(extraction.get("overall_confidence", 1) or 1), 0.3)
    extraction["empty_reason"] = "illegible"
    extraction["steps_disagreed"] = True
    return extraction


# ---------------------------------------------------------------------------
# Gates B/C, spoken-answer variant — step extraction from a transcript
# ---------------------------------------------------------------------------
# For theory/conceptual questions answered out loud (STT) instead of
# photographed — same downstream shape as extract_steps ({"steps": [...],
# "overall_confidence", "empty_reason"}) so Gates D-H don't need to know
# which input type produced it. No bbox (there's no image to point at), and
# no vision call — this is a plain text LLM call, cheaper and faster than
# the vision path it substitutes for.

_TEXT_STEP_EXTRACTION_PROMPT = """You are reading a student's SPOKEN answer \
(already transcribed to text) to ONE specific practice question. The question is:

"{question_text}"

The student's transcribed answer:
"{transcript}"

Break the answer into an ORDERED list of the distinct claims/points/steps the \
student actually made, in the order they said them. This works for any \
subject — a step-by-step explanation, a list of reasons, a definition \
followed by an example, whatever the student actually said.

Output ONLY a JSON object of this shape:
{{
  "steps": [
    {{"text": "<one claim/point, in the student's own words, lightly cleaned up for filler words only>", "confidence": <0-100 int>}}
  ],
  "overall_confidence": <0-100 int>,
  "empty_reason": "<"none" if steps were found, otherwise "illegible" | "off_topic" | "blank">"
}}

RULES:
- Confidence reflects transcription clarity — a clean transcript should get \
HIGH confidence even if the content turns out to be off-topic or wrong; \
clarity and correctness are different things and must not be conflated.
- Never invent a point the student didn't actually say.
- Do not answer the question yourself or add reasoning the student didn't give.
- If steps is empty, "empty_reason" MUST explain why:
  - "illegible": the transcript is garbled/too fragmentary to make sense of \
— a RE-RECORD would fix this.
  - "off_topic": the transcript is clear but is not an attempt at THIS \
question — the student answered something else entirely.
  - "blank": the transcript is empty or just silence/noise, no real answer given.
- Output ONLY the JSON object, no markdown fences, no other text."""


async def extract_steps_from_text(
    transcript: str,
    question_text: str,
    api_key: str,
    timeout_sec: int = 30,
) -> dict:
    """
    Text-only counterpart to extract_steps, for a spoken answer. Returns the
    same shape ({"steps": [{"text","bbox": None,"confidence"}...],
    "overall_confidence"}) so callers (Gate D router, validate_step) don't
    need to branch on input type at all past this point.
    """
    if not transcript.strip():
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "blank"}
    if not api_key:
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "error": "no_api_key"}

    try:
        from app import llm_client

        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model("gpt-4o-mini", vision=False)
    except ImportError:
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "error": "openai_client_unavailable"}
    except Exception as exc:
        logger.warning("Practice text step extraction: client setup failed: %s", exc)
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "error": str(exc)}

    prompt = _TEXT_STEP_EXTRACTION_PROMPT.format(
        question_text=question_text[:1000], transcript=transcript[:4000],
    )

    try:
        resp = await client.chat.completions.create(
            model=resolved_model,
            temperature=0,
            timeout=timeout_sec,
            messages=[{"role": "user", "content": prompt}],
        )
        content = resp.choices[0].message.content or ""
    except Exception as exc:
        logger.warning("Practice text step extraction: LLM call failed: %s", exc)
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "error": str(exc)}

    match = _JSON_BLOCK.search(content)
    if not match:
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "error": "no_json_in_response"}
    try:
        data = json.loads(match.group(0))
    except (json.JSONDecodeError, ValueError):
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "error": "invalid_json"}

    raw_steps = data.get("steps") or []
    steps = []
    for s in raw_steps:
        if not isinstance(s, dict) or not s.get("text"):
            continue
        conf = s.get("confidence", 0)
        try:
            conf = max(0.0, min(1.0, float(conf) / 100.0))
        except (TypeError, ValueError):
            conf = 0.5
        steps.append({"text": str(s["text"]).strip(), "bbox": None, "confidence": round(conf, 3)})

    overall = data.get("overall_confidence", 0)
    try:
        overall = max(0.0, min(1.0, float(overall) / 100.0))
    except (TypeError, ValueError):
        overall = (sum(s["confidence"] for s in steps) / len(steps)) if steps else 0.0

    empty_reason = data.get("empty_reason", "none")
    if empty_reason not in ("none", "illegible", "off_topic", "blank", "error"):
        empty_reason = "illegible"

    return {"steps": steps, "overall_confidence": round(overall, 3), "empty_reason": empty_reason}


# ---------------------------------------------------------------------------
# Gate D — deterministic arithmetic/algebra check (sympy)
# ---------------------------------------------------------------------------

_EQUATION_RE = re.compile(r"^(.*?)=(.*)$")


def _clean_for_sympify(expr: str) -> str:
    expr = expr.strip()
    expr = expr.replace("^", "**").replace("÷", "/").replace("×", "*")
    return expr


def _parse_equation(step_text: str):
    """Returns (lhs, rhs) sympy expressions, or None if not a parseable equation."""
    from sympy.parsing.sympy_parser import (
        implicit_multiplication_application,
        parse_expr,
        standard_transformations,
    )

    m = _EQUATION_RE.match(step_text.strip())
    if not m:
        return None
    lhs_raw, rhs_raw = m.group(1).strip(), m.group(2).strip()
    if not lhs_raw or not rhs_raw:
        return None
    transformations = standard_transformations + (implicit_multiplication_application,)
    try:
        lhs = parse_expr(_clean_for_sympify(lhs_raw), transformations=transformations)
        rhs = parse_expr(_clean_for_sympify(rhs_raw), transformations=transformations)
    except Exception:
        return None
    return lhs, rhs


# ---------------------------------------------------------------------------
# Column-level pinpointing for an addition/subtraction arithmetic_error —
# WHICH place-value column (ones/tens/hundreds/...) the first wrong digit
# is in, not just "the equation is wrong". Pure digit comparison once both
# the correct and written integers are known — no LLM guessing involved,
# same reliability tier as the rest of Gate D. Feeds practice_engine.
# locate_arithmetic_column (below) and practice_service's Gate E/F, which
# together let the frontend circle the actual digit a carry/borrow mistake
# happened at instead of the whole line (reported 2026-09-24, in response
# to a proposal for LLM-driven per-digit bounding boxes — vision models are
# measurably weak at exactly that kind of fine-grained spatial guess, so
# the semantic "which column" reasoning is kept fully deterministic here,
# and only the final pixel lookup uses the actual photo — see
# locate_arithmetic_column).
# ---------------------------------------------------------------------------

_PLACE_VALUE_NAMES = ["ones", "tens", "hundreds", "thousands", "ten_thousands"]
_SIMPLE_ADD_SUB_EQ_RE = re.compile(r"^\s*(\d+)\s*([+\-])\s*(\d+)\s*=\s*(\d+)\s*$")


def _digits_lsb_first(n: int) -> list[int]:
    if n == 0:
        return [0]
    digits = []
    while n > 0:
        digits.append(n % 10)
        n //= 10
    return digits


def _digit_diff_column(written: int, correct: int) -> dict | None:
    """
    Which place-value column does `written` first diverge from `correct`,
    reading from the ones place upward — exactly where a carry/borrow slip
    actually shows up on the page. Returns None if the two numbers are
    negative, equal (nothing to point at), or the divergence is further
    left than _PLACE_VALUE_NAMES covers (a real but much rarer case —
    Gate E/F's own error_step_index still applies, this only adds the
    finer column pinpoint when it can name the column with confidence).
    """
    if written < 0 or correct < 0 or written == correct:
        return None
    correct_digits = _digits_lsb_first(correct)
    written_digits = _digits_lsb_first(written)
    for i in range(max(len(correct_digits), len(written_digits))):
        cd = correct_digits[i] if i < len(correct_digits) else 0
        wd = written_digits[i] if i < len(written_digits) else 0
        if cd != wd:
            if i >= len(_PLACE_VALUE_NAMES):
                return None
            return {"row": "answer", "column": _PLACE_VALUE_NAMES[i]}
    return None  # every digit matches despite written != correct — shouldn't happen, stay safe


def check_arithmetic_step(step_text: str) -> dict | None:
    """
    Gate D, single-step case: only fires for a CLOSED equation — both sides
    contain no free symbols (e.g. "2 + 2 = 4", "3/4 + 1/8 = 7/8"). This is
    unambiguous: a closed equation is either numerically true or it isn't.

    Deliberately returns None (defers to Gate E/F's LLM path) for anything
    with a free variable (e.g. "2x + 3 = 7") — that's a normal, VALID step in
    solving for x, not an identity, and treating "doesn't simplify to 0" as
    "wrong" for such a line was a real bug caught in testing: it flagged a
    correct step as an arithmetic error. Whether a step WITH unknowns is
    valid depends on the step before it — see check_step_transformation.
    """
    parsed = _parse_equation(step_text)
    if parsed is None:
        return None
    lhs, rhs = parsed
    if lhs.free_symbols or rhs.free_symbols:
        return None  # has unknowns — not this function's job, see check_step_transformation

    import sympy
    try:
        diff = sympy.simplify(lhs - rhs)
    except Exception:
        return None

    is_equal = diff == 0
    result = {
        "applicable": True,
        "verdict": "arithmetically_valid" if is_equal else "arithmetic_error",
        "lhs": str(lhs),
        "rhs": str(rhs),
        "detail": "lhs - rhs simplifies to 0" if is_equal else f"lhs - rhs simplifies to {diff}, not 0",
    }
    if not is_equal:
        # Best-effort column pinpoint for the simplest, most literal shape
        # — a plain "a op b = c" line — computed straight from the digits.
        # Silently absent (not an error) for anything this regex doesn't
        # match (algebra, fractions, multi-term expressions); those still
        # get the ordinary whole-line arithmetic_error, just without the
        # extra column precision.
        m = _SIMPLE_ADD_SUB_EQ_RE.match(step_text.strip())
        if m:
            a_str, op, b_str, written_str = m.groups()
            a, b, written = int(a_str), int(b_str), int(written_str)
            correct = a + b if op == "+" else a - b
            if correct >= 0:
                column_hint = _digit_diff_column(written, correct)
                if column_hint:
                    result["column_hint"] = column_hint
    return result


def check_bare_expression_equality(prev_step_text: str, curr_step_text: str) -> dict | None:
    """
    Gate D, bare-result case: handles a very common notebook pattern that
    the other two checks both miss — one line writes the expression (e.g.
    "2/3 + 1/3"), and the NEXT line is just the computed value with no
    repeated "=" sign at all (e.g. "21/3"). check_arithmetic_step requires
    its own line to contain "="; check_step_transformation requires BOTH
    lines to be equations sharing a variable — neither accepts a bare
    result, so a student who miscalculates 2/3+1/3 as 21/3 and writes only
    "21/3" underneath previously got no deterministic check at all and fell
    straight through to the LLM (confirmed as the root cause of a report
    that this exact mistake was still marked "on the right track").

    Deliberately requires NEITHER line to contain "=" — a line with "=" is
    already the other two functions' job. Only fires when both sides parse
    as closed (no free-symbol) expressions, same reasoning as
    check_arithmetic_step: an unknown makes "not equal" meaningless on its
    own (e.g. simplifying "2x" to "x + x" is a valid step but the two forms
    aren't numerically comparable without solving first).

    Also requires prev_step_text to itself contain an operator (+, -, *, /,
    ^) — i.e. actually look like something-to-be-computed, not just another
    bare number. Without this, two genuinely UNRELATED bare numbers (e.g.
    separate answers to two different sub-questions) would get flagged as
    "arithmetic_error" purely for not being equal to each other, which is
    exactly the false-accusation failure mode this whole gate exists to
    avoid — caught in testing before this ever reached a real classroom.
    """
    if "=" in prev_step_text or "=" in curr_step_text:
        return None  # one of these already has its own equation-based check
    prev_stripped, curr_stripped = prev_step_text.strip(), curr_step_text.strip()
    # Stacked column arithmetic ("47", "+38", "85") puts a binary operator at the start of a line:
    # "+38" is a second addend, not a standalone expression equal to "85".
    if re.match(r"^[+*/×÷^]", prev_stripped) or re.match(r"^[+*/×÷^]", curr_stripped):
        return None
    if not re.search(r"[+\-*/^×÷]", prev_stripped.lstrip("+-")):
        return None  # prev isn't a calculation (just another bare value) — not safely comparable

    import sympy
    from sympy.parsing.sympy_parser import (
        implicit_multiplication_application,
        parse_expr,
        standard_transformations,
    )

    transformations = standard_transformations + (implicit_multiplication_application,)
    try:
        prev_val = parse_expr(
            _clean_for_sympify(prev_step_text.strip()), transformations=transformations,
        )
        curr_val = parse_expr(
            _clean_for_sympify(curr_step_text.strip()), transformations=transformations,
        )
    except Exception:
        return None
    if prev_val.free_symbols or curr_val.free_symbols:
        return None

    try:
        diff = sympy.simplify(prev_val - curr_val)
    except Exception:
        return None

    is_equal = diff == 0
    prev_clean, curr_clean = prev_step_text.strip(), curr_step_text.strip()
    detail = (
        f"{prev_clean} simplifies to the same value as {curr_clean}"
        if is_equal
        else f"{prev_clean} evaluates to {sympy.simplify(prev_val)}, not {curr_clean}"
    )
    result = {
        "applicable": True,
        "verdict": "arithmetically_valid" if is_equal else "arithmetic_error",
        "detail": detail,
    }
    if not is_equal and isinstance(prev_val, sympy.Integer) and isinstance(curr_val, sympy.Integer):
        # sympy auto-evaluates a plain "47+38" parse straight to Integer(85)
        # — prev_val here IS the correct answer already, curr_val the
        # student's bare written result. Same column-pinpoint reasoning as
        # check_arithmetic_step, just sourced from the already-parsed
        # values instead of re-matching a regex.
        column_hint = _digit_diff_column(int(curr_val), int(prev_val))
        if column_hint:
            result["column_hint"] = column_hint
    return result


def check_step_transformation(prev_step_text: str, curr_step_text: str) -> dict | None:
    """
    Gate D, consecutive-step case: does curr_step follow legally from
    prev_step? Both must be equations in the same variable(s) — checks
    whether they have the same solution set (e.g. "2x + 3 = 7" -> "2x = 4"
    -> "x = 2" are all valid transformations of each other even though none
    is a universal identity).

    Returns None (defers to LLM) whenever the two steps aren't both clean,
    solvable equations in a shared variable — e.g. multi-variable systems,
    inequalities, or anything that failed to parse. Never guesses.
    """
    import sympy

    prev = _parse_equation(prev_step_text)
    curr = _parse_equation(curr_step_text)
    if prev is None or curr is None:
        return None

    prev_lhs, prev_rhs = prev
    curr_lhs, curr_rhs = curr
    # Text like "1 - cos 2x = 2 sin^2 x" can parse "cos"/"sin" as the function CLASS rather than an expression; that is not an
    # equation we can compare, so defer to the AI rather than crash the whole attempt.
    if not all(isinstance(e, sympy.Basic) for e in (prev_lhs, prev_rhs, curr_lhs, curr_rhs)):
        return None
    prev_vars = prev_lhs.free_symbols | prev_rhs.free_symbols
    curr_vars = curr_lhs.free_symbols | curr_rhs.free_symbols
    shared_vars = prev_vars & curr_vars
    if len(shared_vars) != 1 or prev_vars != curr_vars:
        return None  # only handle the common single-unknown case safely

    var = next(iter(shared_vars))
    try:
        prev_solutions = set(sympy.solve(sympy.Eq(prev_lhs, prev_rhs), var))
        curr_solutions = set(sympy.solve(sympy.Eq(curr_lhs, curr_rhs), var))
    except Exception:
        return None

    if not prev_solutions and not curr_solutions:
        return None  # both unsolvable (e.g. always-true/false) — not safe to compare

    same = prev_solutions == curr_solutions
    return {
        "applicable": True,
        "verdict": "arithmetically_valid" if same else "arithmetic_error",
        "detail": (
            f"same solution set for {var}: {prev_solutions}"
            if same
            else f"solution set changed for {var}: {prev_solutions} -> {curr_solutions}"
        ),
    }


_BARE_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_REDUCED_FRAC_RE = re.compile(r"^[+-]?(\d+)\s*/\s*(\d+)$")
_MATH_FUNC_WORDS = frozenset({"sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "sqrt", "abs", "exp", "pi"})
_SHORT_PROSE_WORDS = frozenset({"if", "is", "of", "to", "at", "by", "in", "on", "or", "so", "as", "be", "do", "no", "an", "we"})


_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:\b|\.))")


def _is_final_numeric_literal(raw: str) -> bool:
    """True for a bare integer/decimal (7, -4.5, 1,000) or a fraction already in lowest terms (3/4, -1/2, NOT 21/3)."""
    import math

    s = _THOUSANDS_COMMA_RE.sub("", (raw or "").strip())
    if _BARE_NUMBER_RE.match(s):
        return True
    m = _REDUCED_FRAC_RE.match(s)
    if m:
        num, den = int(m.group(1)), int(m.group(2))
        return den > 1 and math.gcd(num, den) == 1
    return False


def is_solved_assignment(step_text: str) -> bool:
    """
    True when `step_text` is a final bare variable assignment like `x = 7`, `x = -4.5`, `x = 1,000`,
    or a lowest-terms fraction `x = 3/4` (NOT an unsimplified calculation like `x = 21/3` or `x = 12 - 5`).
    Used by Gate D to avoid falsely flagging transitions after a solved answer (`x = 7` -> `x = 4`,
    quadratic roots `x = 2` -> `x = 3`, or `x = 3/4` -> `2x = 11 - 3`).
    """
    if not step_text or step_text.count("=") != 1:
        return False
    cleaned = _THOUSANDS_COMMA_RE.sub("", step_text)
    left_raw, right_raw = (p.strip() for p in cleaned.split("=", 1))
    parsed = _parse_equation(cleaned)
    if parsed is None:
        return False
    import sympy

    lhs, rhs = parsed
    if not (isinstance(lhs, sympy.Basic) and isinstance(rhs, sympy.Basic)):
        return False
    if isinstance(lhs, sympy.Symbol) and not rhs.free_symbols and _is_final_numeric_literal(right_raw):
        return True
    if isinstance(rhs, sympy.Symbol) and not lhs.free_symbols and _is_final_numeric_literal(left_raw):
        return True
    return False


def _extract_question_equations(question_text: str) -> list[str]:
    """Extract complete canonical equations from `question_text` with strict term/clause boundaries."""
    from app.ocr import hybrid_ocr

    norm = hybrid_ocr._normalize_glyphs(question_text)
    if "=" not in norm:
        return []

    def _is_prose_word(tok: str) -> bool:
        stripped = tok.strip("()[]{}.,")
        if not stripped or not stripped.isalpha():
            return False
        low = stripped.lower()
        if low in _MATH_FUNC_WORDS:
            return False
        return low in _SHORT_PROSE_WORDS or len(stripped) >= 3

    eqs: list[str] = []
    # Split on clause delimiters (: ; ? ! newline) and prose commas (NOT commas inside numbers like 1,000).
    for clause in re.split(r"[:;?!\n]+|,(?!\d)", norm):
        if "=" not in clause:
            continue
        tokens = clause.strip().split()
        n = len(tokens)
        used_eq_indices: set[int] = set()
        for idx, tok in enumerate(tokens):
            if "=" not in tok or idx in used_eq_indices:
                continue
            lo = idx
            while lo > 0 and not _is_prose_word(tokens[lo - 1]):
                lo -= 1
            hi = idx
            while hi + 1 < n and not _is_prose_word(tokens[hi + 1]):
                hi += 1
            for k in range(lo, hi + 1):
                if "=" in tokens[k]:
                    used_eq_indices.add(k)
            span = " ".join(tokens[lo:hi + 1]).strip().rstrip(".")
            canon = hybrid_ocr._canonical_math(span).lower()
            lhs, sep, rhs = canon.partition("=")
            if sep and lhs and rhs and len(canon) >= 3:
                eqs.append(canon)
    return eqs


def step_matches_question_equation(step_text: str, question_text: str) -> bool:
    """
    True ONLY when `step_text` equals a complete equation extracted from `question_text`
    (e.g. `3x + 2x = 10` matches `Solve: 3x + 2x = 10`, while fragment `2x = 10` or `x = 1`
    against `Solve: 5x = 15` does NOT match).
    """
    if not step_text or not question_text or "=" not in step_text or "=" not in question_text:
        return False
    from app.ocr import hybrid_ocr

    step_c = hybrid_ocr._canonical_math(step_text).lower()
    if len(step_c) < 3 or "=" not in step_c:
        return False
    return step_c in _extract_question_equations(question_text)
