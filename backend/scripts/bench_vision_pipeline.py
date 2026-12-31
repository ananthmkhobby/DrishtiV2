"""
Deterministic before/after byte & local-stage timing benchmark on synthetic notebook pages.

NOTE: These pages are computer-drawn synthetic fixtures (both clean and camera-noise textured)
for measuring image encoding byte savings and local RapidOCR latency — they do NOT measure real
kids' handwriting accuracy. Validate real handwriting photos separately with evals/.

Run from backend/:
    PYTHONPATH=. .venv/bin/python scripts/bench_vision_pipeline.py
"""
from __future__ import annotations

import asyncio
import base64
import time

import cv2
import numpy as np

from app.ocr import hybrid_ocr, practice_engine


def _make_notebook_page(lines: list[str], w: int = 1280, h: int = 960, *, noisy: bool = False) -> np.ndarray:
    img = np.full((h, w, 3), 240, np.uint8)
    for y in range(140, h, 110):
        cv2.line(img, (0, y), (w, y), (225, 210, 200), 1)
    if noisy:
        rng = np.random.default_rng(42)
        grad = np.linspace(-18, 12, w, dtype=np.float32)[None, :, None]
        grain = rng.normal(0, 6.5, img.shape).astype(np.float32)
        img = np.clip(img.astype(np.float32) + grad + grain, 0, 255).astype(np.uint8)
    for i, text in enumerate(lines):
        cv2.putText(img, text, (110, 125 + i * 110), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (35, 35, 40), 4, cv2.LINE_AA)
    return img


def _old_encode_for_vision(img: np.ndarray, target_min_dim: int = 1024) -> bytes:
    h, w = img.shape[:2]
    result = img.copy()
    rh, rw = h, w
    while min(rh, rw) < target_min_dim:
        step = min(2.0, target_min_dim / max(min(rh, rw), 1))
        rw2, rh2 = int(rw * step), int(rh * step)
        result = cv2.resize(result, (rw2, rh2), interpolation=cv2.INTER_LANCZOS4)
        rh, rw = rh2, rw2
    if max(rh, rw) > 2048:
        sc = 2048 / max(rh, rw)
        result = cv2.resize(result, (int(rw * sc), int(rh * sc)), interpolation=cv2.INTER_AREA)
    _, buf = cv2.imencode(".jpg", result, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return buf.tobytes()


async def _measure_page(label: str, lines: list[str], page: np.ndarray) -> None:
    _, old_upload = cv2.imencode(".jpg", page, [cv2.IMWRITE_JPEG_QUALITY, 72])
    _, new_upload = cv2.imencode(".webp", page, [cv2.IMWRITE_WEBP_QUALITY, 72])
    old_vision = _old_encode_for_vision(page)
    new_vision = base64.b64decode(practice_engine.encode_for_vision(page))

    t0 = time.monotonic()
    ocr_pass = await hybrid_ocr.run_local_ocr(page, timeout_sec=5.0)
    ocr_ms = (time.monotonic() - t0) * 1000.0
    extraction = {"steps": [{"text": ln, "bbox": [100, 100, 900, 300], "confidence": 0.95} for ln in lines]}
    grounded = hybrid_ocr.attach_grounded_boxes(extraction, ocr_pass)
    verified = hybrid_ocr.verify_with_local_ocr(extraction, ocr_pass)

    print(f"\n--- {label} (synthetic 1280x960) ---")
    print(f"Phone upload (JPEG Q72 -> WebP Q72):   {len(old_upload)/1024:.1f} KB -> {len(new_upload)/1024:.1f} KB ({len(old_upload)/len(new_upload):.1f}x smaller)")
    print(f"OpenAI single page (Q92 up -> 768 Q80): {len(old_vision)/1024:.1f} KB -> {len(new_vision)/1024:.1f} KB ({len(old_vision)/len(new_vision):.1f}x smaller)")
    print(f"Local RapidOCR pass:                   {ocr_ms:.0f} ms | verified_locally={verified} | grounded={grounded}/{len(lines)} | level={ocr_pass.level if ocr_pass else None}")
    print(f"OpenAI verify-call bytes saved:        {len(old_vision)/1024:.1f} KB -> {'0.0 KB (local verified)' if verified else f'{len(new_vision)/1024:.1f} KB (model fallback)'}")


async def main() -> None:
    lines = ["3x + 4 = 19", "3x = 15", "x = 5"]
    # Warm up RapidOCR once so reported timings reflect steady-state worker latency.
    clean = _make_notebook_page(lines, noisy=False)
    noisy = _make_notebook_page(lines, noisy=True)
    t_cold = time.monotonic()
    await hybrid_ocr.run_local_ocr(clean, timeout_sec=5.0)
    print(f"=== Drishti Phase 1 + Phase 2 Synthetic Benchmark (RapidOCR cold load: {(time.monotonic()-t_cold)*1000:.0f} ms) ===")
    await _measure_page("Clean ruled page", lines, clean)
    await _measure_page("Camera-noise + lighting gradient page", lines, noisy)


if __name__ == "__main__":
    asyncio.run(main())
