"""
Frame validation and board-type-specific image preprocessing.

Pipeline per frame:
  validate_frame()      → reject blurry / dark / undersized frames
  to_ocr_ready()        → board-type enhancement + optional low-light fix

Board type preprocessing paths:
  whiteboard  — coloured or black marker on white/light board
                → low-light enhance → saturation+luminance merge → CLAHE →
                  glare suppression → bilateral filter → upscale ≥ 900 px
  greenboard  — green chalk/marker board
                → low-light enhance → LAB L-channel invert → CLAHE →
                  denoise → sharpen
  blackboard  — very dark board with chalk
                → low-light enhance → grayscale invert → strong CLAHE →
                  denoise → sharpen → upscale ≥ 800 px
  chalkboard  — catch-all dark board (default for black/unknown dark boards)
                → green detection → correct path → CLAHE → denoise →
                  morphological dust removal
  smartboard  — projected digital content
                → light CLAHE only (already high-contrast)

Low-light enhancements (applied before board-specific processing):
  low_light_enhance()  — auto-gamma correction (brightens dark frames)
  denoise_frame()      — fast non-local means denoising (reduces noise grain)
  unsharp_mask()       — sharpens weak/blurry text strokes
"""

from __future__ import annotations

import cv2
import numpy as np
from dataclasses import dataclass


# ── Validation thresholds ──────────────────────────────────────────────────────

MIN_HEIGHT_PX          = 320
MIN_WIDTH_PX           = 480
MIN_LAPLACIAN_VARIANCE = 3.0    # lower = accept webcam/phone motion blur
MIN_MEAN_BRIGHTNESS    = 15.0   # below this = severely underexposed


@dataclass
class ValidationResult:
    is_valid: bool
    reason: str | None = None        # None when valid
    blur_score: float = 0.0
    brightness: float = 0.0


# ── Frame validation ───────────────────────────────────────────────────────────

def validate_frame(image: np.ndarray) -> ValidationResult:
    """
    Reject frames that are too small, too blurry, or too dark.

    Args:
        image: BGR or grayscale ndarray.
    Returns:
        ValidationResult with is_valid=True when the frame can be OCR'd.
    """
    h, w = image.shape[:2]
    if h < MIN_HEIGHT_PX or w < MIN_WIDTH_PX:
        return ValidationResult(False, "too_small", 0.0, 0.0)

    gray = _to_gray(image)

    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if blur_score < MIN_LAPLACIAN_VARIANCE:
        return ValidationResult(False, "too_blurry", blur_score, float(gray.mean()))

    brightness = float(gray.mean())
    if brightness < MIN_MEAN_BRIGHTNESS:
        return ValidationResult(False, "too_dark", blur_score, brightness)

    return ValidationResult(True, None, blur_score, brightness)


# ── Low-light enhancement primitives ─────────────────────────────────────────


# ── Low-level building blocks ─────────────────────────────────────────────────


# ── Per-board-type preprocessing paths ───────────────────────────────────────


# ── Public interface ──────────────────────────────────────────────────────────


# ── Internal helpers ──────────────────────────────────────────────────────────

def _to_gray(image: np.ndarray) -> np.ndarray:
    if len(image.shape) == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
