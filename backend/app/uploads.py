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


async def read_image(upload: UploadFile) -> bytes:
    data = await read_limited(upload, MAX_IMAGE_BYTES, "IMAGE_TOO_LARGE")
    if not is_jpeg_or_png(data):
        raise ACIError("INVALID_IMAGE_TYPE", "Only JPEG and PNG images are accepted", 400)
    return data


async def read_audio(upload: UploadFile) -> bytes:
    return await read_limited(upload, MAX_AUDIO_BYTES, "AUDIO_TOO_LARGE")
