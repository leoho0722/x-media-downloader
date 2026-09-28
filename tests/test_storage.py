"""本機儲存空間的測試。"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from x_media_downloader.storage import LocalStorage


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    """依序產生 ``parts`` 的非同步串流。"""
    for part in parts:
        yield part


async def test_save_writes_file_and_creates_directories(
    tmp_path: Path,
) -> None:
    storage = LocalStorage(tmp_path)

    location = await storage.save("alice/1/image_1.jpg", _chunks(b"ab", b"cd"))

    path = tmp_path / "alice" / "1" / "image_1.jpg"
    assert location == str(path)
    assert path.read_bytes() == b"abcd"
    assert await storage.exists("alice/1/image_1.jpg")


async def test_exists_is_false_for_missing_file(tmp_path: Path) -> None:
    assert not await LocalStorage(tmp_path).exists("alice/1/image_1.jpg")


async def test_failed_save_leaves_no_files(tmp_path: Path) -> None:
    async def broken() -> AsyncIterator[bytes]:
        yield b"partial"
        raise ConnectionError("stream interrupted")

    storage = LocalStorage(tmp_path)

    with pytest.raises(ConnectionError):
        await storage.save("alice/1/video_1.mp4", broken())

    assert list((tmp_path / "alice" / "1").iterdir()) == []


async def test_failed_overwrite_keeps_previous_file(tmp_path: Path) -> None:
    async def broken() -> AsyncIterator[bytes]:
        yield b"new"
        raise ConnectionError("stream interrupted")

    storage = LocalStorage(tmp_path)
    await storage.save("alice/1/video_1.mp4", _chunks(b"old"))

    with pytest.raises(ConnectionError):
        await storage.save("alice/1/video_1.mp4", broken())

    assert (tmp_path / "alice" / "1" / "video_1.mp4").read_bytes() == b"old"


@pytest.mark.parametrize("key", ["../escape.jpg", "/abs/1.jpg", "a/../../b"])
def test_path_for_rejects_keys_outside_root(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="超出根目錄範圍"):
        LocalStorage(tmp_path).path_for(key)
