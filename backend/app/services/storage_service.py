"""
Storage service — saves uploaded frame images.

MVP: local filesystem under UPLOAD_DIR.
Phase 2: swap to S3 by setting USE_S3=true.
"""
import asyncio
import io
import uuid
import aiofiles
from pathlib import Path
from app.config import get_settings
from app.uploads import image_extension

_s3_clients: dict[tuple[str, str, str], object] = {}


def _get_s3_client():
    import boto3

    settings = get_settings()
    key = (settings.aws_region, settings.aws_access_key_id, settings.aws_secret_access_key)
    client = _s3_clients.get(key)
    if client is None:
        client = boto3.client(
            "s3",
            region_name=settings.aws_region,
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
        )
        _s3_clients[key] = client
    return client


async def delete_blob(path: str | None) -> None:
    """
    Best-effort delete of a file previously saved by this module (local disk
    or S3), by whatever path was stored on the owning row. Never raises —
    deleting a database row shouldn't fail just because its file was already
    gone or storage is briefly unreachable; this is cleanup, not the
    source of truth (the DB row's removal is what actually matters).
    """
    if not path:
        return
    try:
        if path.startswith("s3://"):
            without_prefix = path[len("s3://"):]
            bucket, _, key = without_prefix.partition("/")
            s3 = _get_s3_client()
            await asyncio.to_thread(s3.delete_object, Bucket=bucket, Key=key)
        else:
            await asyncio.to_thread(Path(path).unlink, missing_ok=True)
    except Exception:
        pass


async def load_frame_bytes(image_path: str) -> bytes:
    """
    Load image bytes from storage (local filesystem or S3).
    `image_path` is the value stored in Frame.image_path.
    """
    if image_path.startswith("s3://"):
        return await _load_from_s3(image_path)
    async with aiofiles.open(image_path, "rb") as f:
        return await f.read()


async def _load_from_s3(s3_path: str) -> bytes:
    """Download object from S3 without blocking the event loop. s3_path format: s3://bucket/key"""
    without_prefix = s3_path[len("s3://"):]
    bucket, _, key = without_prefix.partition("/")
    s3 = _get_s3_client()

    def _download() -> bytes:
        buf = io.BytesIO()
        s3.download_fileobj(bucket, key, buf)
        return buf.getvalue()

    return await asyncio.to_thread(_download)


async def _save_blob_to_s3(session_id: uuid.UUID, file_id: str, data: bytes, ext: str, subfolder: str) -> str:
    """Upload any blob (audio/video/lesson-plan) to S3 and return the s3:// path."""
    settings = get_settings()
    content_types = {
        "webm": "video/webm", "mp4": "video/mp4", "ogg": "audio/ogg",
        "wav": "audio/wav", "m4a": "audio/mp4", "pdf": "application/pdf",
        "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
        "webp": "image/webp",
    }
    key = f"sessions/{session_id}/{subfolder}/{file_id}.{ext}"
    s3 = _get_s3_client()
    await asyncio.to_thread(
        s3.put_object,
        Bucket=settings.s3_bucket,
        Key=key,
        Body=data,
        ContentType=content_types.get(ext.lower(), "application/octet-stream"),
    )
    return f"s3://{settings.s3_bucket}/{key}"


async def _save_blob_to_local(session_id: uuid.UUID, file_id: str, data: bytes, ext: str, subfolder: str) -> str:
    settings = get_settings()
    base = Path(settings.upload_dir) / "sessions" / str(session_id) / subfolder
    await asyncio.to_thread(base.mkdir, parents=True, exist_ok=True)
    path = base / f"{file_id}.{ext}"
    async with aiofiles.open(path, "wb") as f:
        await f.write(data)
    return str(path)


async def save_practice_attempt_image(session_id: uuid.UUID, attempt_id: str, data: bytes) -> str:
    """Persist a ThinkStep guided-practice notebook capture with its real format and return its storage path."""
    settings = get_settings()
    ext = image_extension(data)
    if settings.use_s3:
        return await _save_blob_to_s3(session_id, attempt_id, data, ext, "practice_attempts")
    return await _save_blob_to_local(session_id, attempt_id, data, ext, "practice_attempts")


async def save_practice_attempt_audio(session_id: uuid.UUID, attempt_id: str, data: bytes) -> str:
    """Persist a ThinkStep guided-practice spoken answer and return its storage path."""
    settings = get_settings()
    if settings.use_s3:
        return await _save_blob_to_s3(session_id, attempt_id, data, "webm", "practice_attempts")
    return await _save_blob_to_local(session_id, attempt_id, data, "webm", "practice_attempts")


async def save_practice_tutor_image(session_id: uuid.UUID, message_id: str, data: bytes) -> str:
    """Persist a frame sent alongside one AI-tutor conversation turn (see
    PracticeTutorMessage) — same convention as save_practice_attempt_image,
    separate subfolder since these aren't graded attempts."""
    settings = get_settings()
    if settings.use_s3:
        return await _save_blob_to_s3(session_id, message_id, data, "jpg", "practice_tutor")
    return await _save_blob_to_local(session_id, message_id, data, "jpg", "practice_tutor")


