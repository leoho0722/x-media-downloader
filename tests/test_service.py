"""下載流程（service）的測試。"""

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from x_media_downloader.config import Settings
from x_media_downloader.downloader import (
    DownloadStatus,
    DownloadTask,
    MediaDownloader,
)
from x_media_downloader.errors import ConfigurationError
from x_media_downloader.models import (
    FetchFailure,
    FetchResult,
    Media,
    MediaType,
    Tweet,
    VideoVariant,
)
from x_media_downloader.providers.base import TweetProvider
from x_media_downloader.providers.x_api_provider import DEFAULT_BASE_URL
from x_media_downloader.service import (
    download_tweets,
    fetch_plan,
    plan_downloads,
    run_download,
    run_plan,
    run_tasks,
)
from x_media_downloader.storage import LocalStorage

PHOTO = Media(
    key="3_1",
    type=MediaType.PHOTO,
    url="https://pbs.twimg.com/media/PHOTO?format=jpg&name=small",
)
"""一般的照片。"""

VIDEO = Media(
    key="7_2",
    type=MediaType.VIDEO,
    preview_url="https://pbs.twimg.com/thumb/V.jpg",
    duration_ms=15250,
    variants=(
        VideoVariant(
            "https://video.twimg.com/v/480x270/lo.mp4", "video/mp4", 1
        ),
        VideoVariant(
            "https://video.twimg.com/v/1280x720/hi.mp4", "video/mp4", 9
        ),
    ),
)
"""有兩種畫質的影片。"""

PLAYLIST_ONLY = Media(
    key="7_3",
    type=MediaType.VIDEO,
    variants=(
        VideoVariant(
            "https://video.twimg.com/pl/a.m3u8", "application/x-mpegURL"
        ),
    ),
)
"""只有 HLS 播放清單、無法下載的影片。"""

QUOTED_PHOTO = Media(
    key="3_9",
    type=MediaType.PHOTO,
    url="https://pbs.twimg.com/media/QUOTED.png",
)
"""被引用推文中的照片。"""

QUOTED = Tweet(id="200", author="bob", media=(QUOTED_PHOTO,))
"""被引用的推文。"""


class FakeProvider(TweetProvider):
    """回傳預先準備好的結果、不連網的 Provider。"""

    def __init__(self, result: FetchResult) -> None:
        """記錄要回傳的結果。"""
        self.result = result
        """:meth:`get_tweets` 要回傳的結果。"""

        self.requested: list[str] = []
        """被請求過的推文 ID。"""

    async def get_tweets(self, tweet_ids: Sequence[str]) -> FetchResult:
        """記錄請求並回傳預先準備好的結果。"""
        self.requested.extend(tweet_ids)
        return self.result


def test_plan_downloads_creates_one_task_per_media() -> None:
    tweet = Tweet(id="100", author="alice", media=(PHOTO, VIDEO))

    plan = plan_downloads([tweet])

    assert [(t.key, t.url, t.media_type) for t in plan.tasks] == [
        (
            "alice/100/image_1.jpg",
            "https://pbs.twimg.com/media/PHOTO?format=jpg&name=orig",
            MediaType.PHOTO,
        ),
        (
            "alice/100/video_2.mp4",
            "https://video.twimg.com/v/1280x720/hi.mp4",
            MediaType.VIDEO,
        ),
    ]
    assert plan.failures == []
    assert plan.tweets_without_media == []
    assert {(t.tweet_id, t.author) for t in plan.tasks} == {("100", "alice")}
    # 網頁預覽用的縮圖與影片長度。
    assert [(t.thumbnail_url, t.duration_ms) for t in plan.tasks] == [
        ("https://pbs.twimg.com/media/PHOTO?format=jpg&name=small", None),
        ("https://pbs.twimg.com/thumb/V.jpg", 15250),
    ]


def test_plan_downloads_skips_quoted_media_by_default() -> None:
    tweet = Tweet(id="100", author="alice", media=(PHOTO,), quoted=QUOTED)

    plan = plan_downloads([tweet])

    assert [t.key for t in plan.tasks] == ["alice/100/image_1.jpg"]


def test_plan_downloads_includes_quoted_media_when_asked() -> None:
    tweet = Tweet(id="100", author="alice", media=(PHOTO,), quoted=QUOTED)

    plan = plan_downloads([tweet], include_quoted=True)

    assert [t.key for t in plan.tasks] == [
        "alice/100/image_1.jpg",
        "bob/200/image_1.png",
    ]
    assert plan.tasks[1].tweet_id == "200"


def test_plan_downloads_uses_quoted_media_of_text_only_tweet() -> None:
    tweet = Tweet(id="100", author="alice", quoted=QUOTED)

    without = plan_downloads([tweet])
    with_quoted = plan_downloads([tweet], include_quoted=True)

    assert without.tweets_without_media == ["100"]
    assert with_quoted.tweets_without_media == []
    assert [t.key for t in with_quoted.tasks] == ["bob/200/image_1.png"]


def test_plan_downloads_deduplicates_quoted_and_direct_tweet() -> None:
    quoting = Tweet(id="100", author="alice", quoted=QUOTED)

    plan = plan_downloads([quoting, QUOTED], include_quoted=True)

    assert [t.key for t in plan.tasks] == ["bob/200/image_1.png"]


def test_plan_downloads_reports_media_without_downloadable_url() -> None:
    tweet = Tweet(id="100", author="alice", media=(PLAYLIST_ONLY, PHOTO))

    plan = plan_downloads([tweet])

    # 失敗的媒體不影響同一則推文的其他媒體，編號仍依原始順序。
    assert [t.key for t in plan.tasks] == ["alice/100/image_2.jpg"]
    assert plan.failures == [
        FetchFailure("100", "第 1 個媒體：沒有可下載的 MP4 版本")
    ]


def test_plan_downloads_uses_placeholder_for_unknown_author() -> None:
    plan = plan_downloads([Tweet(id="100", author="", media=(PHOTO,))])

    assert plan.tasks[0].key == "unknown/100/image_1.jpg"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    """提供測試用的 HTTP 客戶端。"""
    async with httpx.AsyncClient() as client:
        yield client


async def test_download_tweets_combines_fetch_and_download_results(
    http: httpx.AsyncClient, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(
        "https://pbs.twimg.com/media/PHOTO?format=jpg&name=orig"
    ).respond(content=b"photo")
    respx_mock.get("https://video.twimg.com/v/1280x720/hi.mp4").respond(500)
    provider = FakeProvider(
        FetchResult(
            tweets=[
                Tweet(id="100", author="alice", media=(PHOTO, VIDEO)),
                Tweet(id="101", author="alice"),
            ],
            failures=[FetchFailure("404", "Not Found")],
        )
    )
    downloader = MediaDownloader(
        http, LocalStorage(tmp_path), retries=0, retry_backoff=0
    )

    report = await download_tweets(
        ["100", "101", "404"], provider=provider, downloader=downloader
    )

    assert provider.requested == ["100", "101", "404"]
    assert report.count(DownloadStatus.SAVED) == 1
    assert report.count(DownloadStatus.FAILED) == 1
    assert report.failures == [FetchFailure("404", "Not Found")]
    assert report.tweets_without_media == ["101"]
    assert report.has_failures
    assert (
        tmp_path / "alice" / "100" / "image_1.jpg"
    ).read_bytes() == b"photo"


async def test_run_download_wires_x_api_provider(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    api = respx_mock.get(f"{DEFAULT_BASE_URL}/tweets").respond(
        json={
            "data": [
                {
                    "id": "100",
                    "author_id": "1",
                    "attachments": {"media_keys": ["3_1"]},
                }
            ],
            "includes": {
                "users": [{"id": "1", "username": "alice"}],
                "media": [
                    {
                        "media_key": "3_1",
                        "type": "photo",
                        "url": "https://pbs.twimg.com/media/P.jpg",
                    }
                ],
            },
        }
    )
    cdn = respx_mock.get(
        "https://pbs.twimg.com/media/P?format=jpg&name=orig"
    ).respond(content=b"original")
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        x_api_bearer_token=SecretStr("token"),
    )

    report = await run_download(
        settings, ["100"], storage=LocalStorage(tmp_path)
    )

    assert not report.has_failures
    assert (
        tmp_path / "alice" / "100" / "image_1.jpg"
    ).read_bytes() == b"original"
    # Bearer Token 只送給 X API，不會送給媒體 CDN。
    assert api.calls.last.request.headers["Authorization"] == "Bearer token"
    assert "Authorization" not in cdn.calls.last.request.headers
    assert cdn.calls.last.request.headers["User-Agent"].startswith(
        "x-media-downloader/"
    )


async def test_run_download_requires_bearer_token(tmp_path: Path) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    with pytest.raises(ConfigurationError, match="XMD_DEV_X_API_BEARER_TOKEN"):
        await run_download(settings, ["100"], storage=LocalStorage(tmp_path))


async def test_fetch_plan_lists_media_without_downloading(
    respx_mock: respx.MockRouter,
) -> None:
    provider = FakeProvider(
        FetchResult(
            tweets=[
                Tweet(id="100", author="@alice", media=(PHOTO, VIDEO)),
                Tweet(id="101", author="alice"),
            ],
            failures=[FetchFailure("404", "Not Found")],
        )
    )

    plan = await fetch_plan(["100", "101", "404"], provider=provider)

    assert [(t.author, t.key) for t in plan.tasks] == [
        ("alice", "alice/100/image_1.jpg"),
        ("alice", "alice/100/video_2.mp4"),
    ]
    assert plan.failures == [FetchFailure("404", "Not Found")]
    assert plan.tweets_without_media == ["101"]
    # 沒有下載任何媒體。
    assert not respx_mock.calls


async def test_run_plan_wires_x_api_provider(
    respx_mock: respx.MockRouter,
) -> None:
    api = respx_mock.get(f"{DEFAULT_BASE_URL}/tweets").respond(
        json={
            "data": [
                {
                    "id": "100",
                    "author_id": "1",
                    "attachments": {"media_keys": ["3_1"]},
                }
            ],
            "includes": {
                "users": [{"id": "1", "username": "alice"}],
                "media": [
                    {
                        "media_key": "3_1",
                        "type": "photo",
                        "url": "https://pbs.twimg.com/media/P.jpg",
                    }
                ],
            },
        }
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        x_api_bearer_token=SecretStr("token"),
    )

    plan = await run_plan(settings, ["100"])

    assert [(t.key, t.url) for t in plan.tasks] == [
        (
            "alice/100/image_1.jpg",
            "https://pbs.twimg.com/media/P?format=jpg&name=orig",
        )
    ]
    assert api.calls.last.request.headers["Authorization"] == "Bearer token"
    assert len(respx_mock.calls) == 1


async def test_run_tasks_downloads_given_tasks_without_x_api(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    ok = "https://pbs.twimg.com/media/P?format=jpg&name=orig"
    gone = "https://video.twimg.com/v/1280x720/gone.mp4"
    respx_mock.get(ok).respond(content=b"photo")
    respx_mock.get(gone).respond(404)
    settings = Settings(_env_file=None, retries=0)  # type: ignore[call-arg]
    tasks = [
        DownloadTask(
            "100", "alice", MediaType.PHOTO, ok, "alice/100/image_1.jpg"
        ),
        DownloadTask(
            "100", "alice", MediaType.VIDEO, gone, "alice/100/video_2.mp4"
        ),
    ]

    results = await run_tasks(settings, tasks, storage=LocalStorage(tmp_path))

    assert [r.status for r in results] == [
        DownloadStatus.SAVED,
        DownloadStatus.FAILED,
    ]
    assert results[1].error is not None
    assert (
        tmp_path / "alice" / "100" / "image_1.jpg"
    ).read_bytes() == b"photo"
    # 只下載媒體，不需要 Bearer Token，也不會呼叫 X API。
    assert not any(
        str(call.request.url).startswith(DEFAULT_BASE_URL)
        for call in respx_mock.calls
    )
    assert all(
        "Authorization" not in call.request.headers
        for call in respx_mock.calls
    )
