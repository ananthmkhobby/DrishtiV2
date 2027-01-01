"""Bounded reading + sniffing for user uploads (never trust Content-Type alone)."""
from fastapi import UploadFile

from app.exceptions import ACIError

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_AUDIO_BYTES = 25 * 1024 * 1024
_CHUNK = 1024 * 1024


async def read_limited(
    upload: UploadFile, max_bytes: int, code: str = "FILE_TOO_LARGE", status: int = 413,
) -> bytes:
    """Read an upload, aborting as soon as it exceeds max_bytes (no unbounded RAM)."""
    buf = bytearray()
    while chunk := await upload.read(_CHUNK):
        buf += chunk
        if len(buf) > max_bytes:
            raise ACIError(code, f"File must be under {max_bytes // (1024 * 1024)}MB", status)
    return bytes(buf)


def is_jpeg_or_png(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"


def is_webp(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def is_image(data: bytes) -> bool:
    return is_jpeg_or_png(data) or is_webp(data)


def image_media_type(data: bytes) -> str:
    if is_webp(data):
        return "image/webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def image_extension(data: bytes) -> str:
    if is_webp(data):
        return "webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    return "jpg"


async def read_image(upload: UploadFile, *, allow_webp: bool = False) -> bytes:
    data = await read_limited(upload, MAX_IMAGE_BYTES, "IMAGE_TOO_LARGE")
    ok = is_image(data) if allow_webp else is_jpeg_or_png(data)
    if not ok:
        msg = "Only JPEG, PNG, and WebP images are accepted" if allow_webp else "Only JPEG and PNG images are accepted"
        raise ACIError("INVALID_IMAGE_TYPE", msg, 400)
    return data


async def read_audio(upload: UploadFile) -> bytes:
    return await read_limited(upload, MAX_AUDIO_BYTES, "AUDIO_TOO_LARGE")
