"""
Pinpointing a child's mistake on their photo, so the screen can circle exactly the number or symbol that is wrong.

A language model is good at WHAT is wrong and weak at WHERE it is on a whole page. So the work is split:
  1. the page read already found each line's box (and snapped it to the ink);
  2. here the one wrong line is cut out and enlarged, every word or number on it is boxed and NUMBERED from the ink, and the
     model is asked only which numbers hold the wrong characters. Picking a numbered box is far more reliable than reading
     positions off a ruler (which was measured to land 10 to 15 percent of the line away);
  3. a second look checks the circle: the model is shown the line with the circle drawn and asked whether it holds the wrong
     characters. If it does not, nothing is marked.
A mark that points at the wrong place is worse than no mark, so every doubt ends in no mark. A whole line is circled
("kind": "line") only when the model says the whole line is at fault and the crop is a single line.
Boxes are [x1, y1, x2, y2] in 0..1000 of the stored photo, the same space as the step boxes.
"""
from __future__ import annotations

import base64
import json
import logging
import re

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_RULER = 56            # pixels of ruler band above the line
_MIN_LINE_W = 1100     # the crop is enlarged to at least this wide so small writing keeps its detail
_JSON = re.compile(r"\{.*\}", re.DOTALL)


def _ink(gray: np.ndarray) -> np.ndarray:
    """Ink mask without ruled lines or the margin line, which are long and thin and would join every line of writing into one."""
    h, w = gray.shape
    _, m = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    m = cv2.subtract(m, cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, w // 6), 1))))
    m = cv2.subtract(m, cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 6)))))
    return m


def text_bands(image_bgr: np.ndarray) -> list[tuple[float, float]]:
    """Lines of writing on the page, top to bottom, as (top, bottom) in 0..1000. Found from the ink, not from a model's guess."""
    h, w = image_bgr.shape[:2]
    k = 800 / max(h, w)
    g = cv2.cvtColor(cv2.resize(image_bgr, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else image_bgr, cv2.COLOR_BGR2GRAY)
    m = _ink(cv2.GaussianBlur(g, (3, 3), 0))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, g.shape[1] // 30), 3)))   # join the words of a line
    rows = (m > 0).sum(axis=1).astype(np.float32)
    rows = np.convolve(rows, np.ones(3) / 3, mode="same")
    on = rows > max(3.0, 0.012 * g.shape[1])
    runs, start = [], None
    for y, v in enumerate(on):
        if v and start is None:
            start = y
        if (not v or y == len(on) - 1) and start is not None:
            runs.append([start, y if v else y - 1]); start = None
    if not runs:
        return []
    heights = sorted(b - a for a, b in runs)
    med = max(4, heights[len(heights) // 2])
    merged = [runs[0]]
    for a, b in runs[1:]:
        if a - merged[-1][1] < 0.3 * med:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    n = g.shape[0]
    return [(a / n * 1000, b / n * 1000) for a, b in merged if (b - a) >= 0.35 * med]


def snap_line_box(image_bgr: np.ndarray, box: list[float]) -> tuple[list[float], int]:
    """
    The step's box, corrected to the real line(s) of writing it covers: a model's box is often a little off, or sits between two
    lines. Returns (box, number of lines inside). The box is returned as it came when no writing is found near it.
    """
    bands = text_bands(image_bgr)
    if not bands:
        return list(box), 1
    _, y1, _, y2 = box
    hit = [b for b in bands if min(y2, b[1]) - max(y1, b[0]) >= 0.3 * (b[1] - b[0])]
    if not hit:
        mid = (y1 + y2) / 2
        near = min(bands, key=lambda b: abs((b[0] + b[1]) / 2 - mid))
        if abs((near[0] + near[1]) / 2 - mid) > 120:
            return list(box), 1
        hit = [near]
    top, bottom = hit[0][0], hit[-1][1]
    h, w = image_bgr.shape[:2]
    gray = cv2.cvtColor(image_bgr[int(top / 1000 * h):max(int(bottom / 1000 * h), int(top / 1000 * h) + 2)], cv2.COLOR_BGR2GRAY)
    cols = np.nonzero((_ink(gray) > 0).sum(axis=0) > 0)[0]
    x1 = round(cols.min() / w * 1000, 1) if len(cols) else box[0]
    x2 = round(cols.max() / w * 1000, 1) if len(cols) else box[2]
    return [x1, round(top, 1), x2, round(bottom, 1)], len(hit)


def _b64(img: np.ndarray, quality: int = 82) -> str:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
    if not ok:
        raise ValueError("encode failed")
    return base64.b64encode(buf.tobytes()).decode()


def crop_line(image_bgr: np.ndarray, box: list[float]) -> tuple[np.ndarray, tuple[int, int, int, int], float]:
    """The line cut out with a little room, enlarged. Returns (crop, (x0, y0, x1, y1) in photo pixels, enlargement)."""
    h, w = image_bgr.shape[:2]
    x1, y1, x2, y2 = box
    px1, py1, px2, py2 = x1 / 1000 * w, y1 / 1000 * h, x2 / 1000 * w, y2 / 1000 * h
    bw, bh = max(px2 - px1, 1.0), max(py2 - py1, 1.0)
    x0, xe = int(max(0, px1 - bw * 0.04)), int(min(w, px2 + bw * 0.04))
    y0, ye = int(max(0, py1 - bh * 0.45)), int(min(h, py2 + bh * 0.45))
    crop = image_bgr[y0:ye, x0:xe]
    k = max(1.0, _MIN_LINE_W / max(1, crop.shape[1]))
    k = min(k, 4.0)
    if k > 1.0:
        crop = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    return crop, (x0, y0, xe, ye), k


def _stack_merge(boxes: list[tuple[int, int, int, int]], med_h: float) -> list[tuple[int, int, int, int]]:
    """Join pieces that sit one above the other and overlap sideways: the two bars of '=', the dot of 'i', a fraction's bar."""
    boxes = list(boxes)
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                ov = min(a[2], b[2]) - max(a[0], b[0])
                narrow = min(a[2] - a[0], b[2] - b[0])
                gap = max(a[1], b[1]) - min(a[3], b[3])
                if narrow > 0 and ov >= 0.6 * narrow and gap <= 0.6 * med_h:
                    boxes[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del boxes[j]
                    changed = True
                    break
            if changed:
                break
    return boxes


def pen_colour_mask(crop_bgr: np.ndarray) -> np.ndarray | None:
    """
    Strokes of a coloured pen or marker (red, blue, green) on a pale or grainy surface, found by COLOUR rather than darkness: red marker on light
    wood is barely darker than the grain but far more saturated than anything else. Returns None when no clear coloured ink is there, so
    ordinary pencil or black pen on paper keeps using the darkness mask.
    """
    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    sat, val = hsv[:, :, 1].astype(np.int16), hsv[:, :, 2]
    base = int(np.median(sat))
    mask = ((sat >= max(95, base + 70)) & (val > 50)).astype(np.uint8) * 255
    share = float(np.count_nonzero(mask)) / mask.size
    if not 0.0015 <= share <= 0.20:
        return None
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return mask


def find_blobs(crop_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Every word or number on the crop as a pixel box (x1, y1, x2, y2), in reading order (rows top to bottom, left to right)."""
    h, w = crop_bgr.shape[:2]
    mask = pen_colour_mask(crop_bgr)
    if mask is None:
        mask = _ink(cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    comps = [stats[i] for i in range(1, n) if stats[i][4] >= max(12, 0.00002 * h * w)]
    if not comps:
        return []
    hs = sorted(int(c[3]) for c in comps)
    med_h = max(8, hs[len(hs) // 2])
    # join the strokes of one word or number (small gaps) but not neighbouring words (bigger gaps)
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(5, int(med_h * 0.55)), max(3, int(med_h * 0.3)))))
    n2, _, st2, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    boxes = [(int(st2[i][0]), int(st2[i][1]), int(st2[i][0] + st2[i][2]), int(st2[i][1] + st2[i][3]))
             for i in range(1, n2) if st2[i][4] >= max(20, 0.00004 * h * w)]
    boxes = _stack_merge(boxes, med_h)
    boxes.sort(key=lambda b: (b[1] + b[3]) / 2)
    rows: list[list[tuple[int, int, int, int]]] = []
    for b in boxes:                                   # group into rows by vertical centre, then order each row left to right
        cy = (b[1] + b[3]) / 2
        if rows and abs(cy - np.mean([(r[1] + r[3]) / 2 for r in rows[-1]])) < med_h * 0.8:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for r in rows for b in sorted(r, key=lambda b: b[0])]


def count_rows(boxes: list[tuple[int, int, int, int]]) -> int:
    """How many lines of writing the boxes sit on."""
    if not boxes:
        return 0
    med = max(8.0, float(np.median([b[3] - b[1] for b in boxes])))
    centres = sorted((b[1] + b[3]) / 2 for b in boxes)
    return 1 + sum(1 for a, b in zip(centres, centres[1:]) if b - a > 0.8 * med)


def draw_marks(crop_bgr: np.ndarray, boxes: list[tuple[int, int, int, int]]) -> np.ndarray:
    """The crop with a thin box and a number on every word or number."""
    out = crop_bgr.copy()
    scale = max(0.55, min(1.1, crop_bgr.shape[0] / 420))
    for i, (x1, y1, x2, y2) in enumerate(boxes, 1):
        colour = (30, 120, 255) if i % 2 else (200, 60, 20)
        cv2.rectangle(out, (x1 - 3, y1 - 3), (x2 + 3, y2 + 3), colour, 2)
        label = str(i)
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
        tx, ty = x1 - 3, max(th + 6, y1 - 6)
        cv2.rectangle(out, (tx, ty - th - 4), (tx + tw + 6, ty + 3), (255, 255, 255), -1)
        cv2.putText(out, label, (tx + 3, ty), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, 2, cv2.LINE_AA)
    return out


async def _ask(client, model: str, content: list, timeout: int = 25) -> dict | None:
    try:
        resp = await client.chat.completions.create(model=model, temperature=0, timeout=timeout,
                                                    messages=[{"role": "user", "content": content}])
        m = _JSON.search(resp.choices[0].message.content or "")
        return json.loads(m.group(0)) if m else None
    except Exception as exc:
        logger.info("error_mark: model call failed (%s)", exc)
        return None


def _circle(crop_bgr: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    ax, ay = int(max((x2 - x1) / 2 * 1.3, 18)), int(max((y2 - y1) / 2 * 1.45, 18))
    out = crop_bgr.copy()
    cv2.ellipse(out, (cx, cy), (ax, ay), 0, 0, 360, (0, 0, 230), 4, cv2.LINE_AA)
    return out


async def pinpoint(image_bgr: np.ndarray, line_box: list[float], line_text: str, what_is_wrong: str, api_key: str,
                   model: str = "gpt-4o") -> dict | None:
    """
    The wrong characters in one line, as {"box": [...0..1000 of the photo], "kind": "exact" | "line", "token": str}, or None
    when it cannot be pinned down with confidence. `what_is_wrong` is a plain sentence from the checker (for example
    "84 - 29 should be 55, the child wrote 65"). `line_box` should already be snapped to the real lines (snap_line_box).
    """
    if not api_key or not line_box or len(line_box) != 4:
        return None
    try:
        from app import llm_client

        client = llm_client.get_chat_client(api_key)
        model = llm_client.resolve_chat_model(model, vision=True)
    except Exception:
        return None
    h, w = image_bgr.shape[:2]
    try:
        crop, (px0, py0, px1, py1), k = crop_line(image_bgr, line_box)
        blobs = find_blobs(crop)
    except Exception as exc:
        logger.info("error_mark: crop failed (%s)", exc)
        return None
    if not (1 <= len(blobs) <= 60):
        return None
    ch_, cw_ = crop.shape[:2]

    def to_photo(b: tuple[int, int, int, int], pad: float = 0.0) -> list[float]:
        return [round((px0 + (b[0] - pad) / cw_ * (px1 - px0)) / w * 1000, 1), round((py0 + (b[1] - pad) / ch_ * (py1 - py0)) / h * 1000, 1),
                round((px0 + (b[2] + pad) / cw_ * (px1 - px0)) / w * 1000, 1), round((py0 + (b[3] + pad) / ch_ * (py1 - py0)) / h * 1000, 1)]

    multi_line = count_rows(blobs) > 1
    prompt = (
        "This image is a crop of a child's handwritten maths or science work. Every word, number or sign is in a thin box with a number.\n"
        f'The writing was read as: "{line_text[:200]}" (the reading may have small errors).\n'
        f"What is wrong in it: {what_is_wrong[:300]}\n\n"
        "Which numbered box(es) hold the wrong characters: the one number, sign, unit or word to circle, not the whole line? "
        'Reply ONLY JSON: {"found": true|false, "boxes": [<numbers>], "wrong_text": "<those characters as written>"}. '
        "Use one box if you can; two or three only if the wrong part really spans them and they are next to each other. "
        "found=false if the whole line is wrong or you cannot tell which characters are at fault."
    )
    got = await _ask(client, model, [{"type": "text", "text": prompt},
                                     {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _b64(draw_marks(crop, blobs)), "detail": "high"}}])
    if not got:
        return None
    if not got.get("found"):
        # The whole line is at fault: circle it, but only when it is a single line, otherwise we would not know which.
        return None if multi_line else {"box": [round(v, 1) for v in line_box], "kind": "line", "token": ""}
    try:
        picked = sorted({int(n) for n in got.get("boxes", [])})
    except (TypeError, ValueError):
        return None
    if not picked or len(picked) > 3 or any(n < 1 or n > len(blobs) for n in picked):
        return None
    chosen = [blobs[n - 1] for n in picked]
    if len(chosen) > 1:                                   # several boxes must sit on one row and be neighbours
        if picked != list(range(picked[0], picked[0] + len(picked))):
            return None
        if max(b[1] for b in chosen) > min(b[3] for b in chosen):
            return None
    union = (min(b[0] for b in chosen), min(b[1] for b in chosen), max(b[2] for b in chosen), max(b[3] for b in chosen))
    if (union[2] - union[0]) > 0.7 * cw_:                # "almost the whole line" is not a pinpoint
        return {"box": [round(v, 1) for v in line_box], "kind": "line", "token": ""} if not multi_line else None
    token = str(got.get("wrong_text") or "").strip()[:40]

    # Second look: is the wrong thing really inside this circle, and only that?
    check = await _ask(client, model, [
        {"type": "text", "text": f'A red circle was drawn on this work. The mistake is: {what_is_wrong[:300]}. '
                                 f'Is the wrong part ("{token}") inside the red circle, and is the circle on only that part (not on other '
                                 'writing)? Reply ONLY JSON: {"inside": true|false}'},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _b64(_circle(crop, union)), "detail": "high"}}])
    if not check or check.get("inside") is not True:
        logger.info("error_mark: the second look did not confirm %r, no mark", token)
        return None
    return {"box": to_photo(union, pad=4), "kind": "exact", "token": token}
