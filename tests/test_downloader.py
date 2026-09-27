"""媒體下載器的測試。"""

import logging
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx

from x_media_downloader.downloader import (
    DownloadResult,
    DownloadStatus,
    DownloadTask,
    MediaDownloader,
    ResultCallback,
)
from x_media_downloader.logger import record_fields
from x_media_downloader.models import MediaType
from x_media_downloader.storage import LocalStorage

PHOTO_URL = "https://pbs.twimg.com/media/A?format=jpg&name=orig"
"""測試用的照片網址。"""

VIDEO_URL = "https://video.twimg.com/v/1280x720/b.mp4"
"""測試用的影片網址。"""


def _task(
    url: str = PHOTO_URL, key: str = "alice/1/image_1.jpg"
) -> DownloadTask:
    """建立測試用的下載任務。"""
    return DownloadTask(
        tweet_id="1",
        author="alice",
        media_type=MediaType.PHOTO,
        url=url,
        key=key,
    )


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    """提供測試用的 HTTP 客戶端。"""
    async with httpx.AsyncClient() as client:
        yield client


def _downloader(
    http: httpx.AsyncClient,
    root: Path,
    *,
    concurrency: int = 4,
    overwrite: bool = False,
    retries: int = 2,
    on_result: ResultCallback | None = None,
) -> MediaDownloader:
    """建立不等待重試間隔的下載器。"""
    return MediaDownloader(
        http,
        LocalStorage(root),
        concurrency=concurrency,
        overwrite=overwrite,
        retries=retries,
        retry_backoff=0,
        on_result=on_result,
    )


async def test_download_saves_file(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(PHOTO_URL).respond(content=b"image-bytes")

    result = await _downloader(http, tmp_path).download(_task())

    assert result.status is DownloadStatus.SAVED
    assert result.location == str(tmp_path / "alice" / "1" / "image_1.jpg")
    assert (
        tmp_path / "alice" / "1" / "image_1.jpg"
    ).read_bytes() == b"image-bytes"


async def test_download_skips_existing_file(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(PHOTO_URL).respond(content=b"new")
    (tmp_path / "alice" / "1").mkdir(parents=True)
    (tmp_path / "alice" / "1" / "image_1.jpg").write_bytes(b"old")

    result = await _downloader(http, tmp_path).download(_task())

    assert result.status is DownloadStatus.SKIPPED
    assert not route.called
    assert (tmp_path / "alice" / "1" / "image_1.jpg").read_bytes() == b"old"


async def test_download_overwrites_when_asked(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(PHOTO_URL).respond(content=b"new")
    (tmp_path / "alice" / "1").mkdir(parents=True)
    (tmp_path / "alice" / "1" / "image_1.jpg").write_bytes(b"old")

    downloader = _downloader(http, tmp_path, overwrite=True)
    result = await downloader.download(_task())

    assert result.status is DownloadStatus.SAVED
    assert (tmp_path / "alice" / "1" / "image_1.jpg").read_bytes() == b"new"


async def test_download_does_not_retry_client_errors(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(PHOTO_URL).respond(status_code=404)

    result = await _downloader(http, tmp_path, retries=3).download(_task())

    assert result.status is DownloadStatus.FAILED
    assert result.error == "HTTP 404"
    assert route.call_count == 1
    assert not (tmp_path / "alice" / "1" / "image_1.jpg").exists()


async def test_download_retries_server_errors(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(PHOTO_URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(429),
            httpx.Response(200, content=b"ok"),
        ]
    )

    result = await _downloader(http, tmp_path, retries=2).download(_task())

    assert result.status is DownloadStatus.SAVED
    assert route.call_count == 3


async def test_download_gives_up_after_retries(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(PHOTO_URL).respond(status_code=500)

    result = await _downloader(http, tmp_path, retries=2).download(_task())

    assert result.status is DownloadStatus.FAILED
    assert result.error == "HTTP 500"
    assert route.call_count == 3


async def test_download_retries_transport_errors(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(PHOTO_URL).mock(
        side_effect=[
            httpx.ConnectError("boom"),
            httpx.Response(200, content=b"ok"),
        ]
    )

    result = await _downloader(http, tmp_path, retries=1).download(_task())

    assert result.status is DownloadStatus.SAVED
    assert route.call_count == 2


async def test_download_all_reports_every_result(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(status_code=403)
    seen: list[DownloadResult] = []
    tasks = [
        _task(),
        _task(url=VIDEO_URL, key="alice/1/video_2.mp4"),
    ]

    downloader = _downloader(
        http, tmp_path, concurrency=2, on_result=seen.append
    )
    results = await downloader.download_all(tasks)

    assert [r.task for r in results] == tasks
    assert [r.status for r in results] == [
        DownloadStatus.SAVED,
        DownloadStatus.FAILED,
    ]
    assert sorted(r.task.key for r in seen) == [
        "alice/1/image_1.jpg",
        "alice/1/video_2.mp4",
    ]


async def test_concurrency_must_be_positive(
    http: httpx.AsyncClient, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="concurrency 必須至少為 1"):
        MediaDownloader(http, LocalStorage(tmp_path), concurrency=0)


async def test_download_logs_retries_and_failures(
    http: httpx.AsyncClient,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    respx_mock.get(PHOTO_URL).respond(status_code=503)
    caplog.set_level(logging.DEBUG, logger="xmd")

    await _downloader(http, tmp_path, retries=1).download(_task())

    messages = [
        (r.levelname, r.getMessage(), record_fields(r))
        for r in caplog.records
        if r.levelno >= logging.WARNING
    ]
    assert messages == [
        (
            "WARNING",
            "下載失敗，稍後重試",
            {
                "key": "alice/1/image_1.jpg",
                "error": "HTTP 503",
                "attempt": 1,
                "wait_seconds": 0,
            },
        ),
        (
            "ERROR",
            "下載失敗",
            {"key": "alice/1/image_1.jpg", "error": "HTTP 503"},
        ),
    ]
