import io

import pytest
from fastapi import UploadFile

from app.exceptions import ACIError
from app.uploads import is_jpeg_or_png, read_image, read_limited

def _upload(data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename="x")


@pytest.mark.asyncio
async def test_read_limited_stops_oversize():
    assert await read_limited(_upload(b"a" * 10), 10) == b"a" * 10
    with pytest.raises(ACIError) as e:
        await read_limited(_upload(b"a" * 11), 10)
    assert e.value.status_code == 413


@pytest.mark.asyncio
async def test_read_image_checks_magic_bytes():
    assert is_jpeg_or_png(b"\xff\xd8\xff\xe0rest")
    assert is_jpeg_or_png(b"\x89PNG\r\n\x1a\nrest")
    with pytest.raises(ACIError) as e:
        await read_image(_upload(b"<html>not an image</html>"))
    assert e.value.error == "INVALID_IMAGE_TYPE"
