"""Worker 打包進度回報的測試。"""

import logging

import pytest

from x_media_downloader.downloader import (
    DownloadResult,
    DownloadStatus,
    DownloadTask,
)
from x_media_downloader.logger import record_fields
from x_media_downloader.models import MediaType
from x_media_downloader.serverless.jobs import (
    SelectionProgress,
    SelectionStage,
)
from x_media_downloader.serverless.selection_progress import (
    SelectionProgressReporter,
)

DOWNLOADING = SelectionStage.DOWNLOADING
"""下載中的階段。"""


class FakeMonotonic:
    """可以手動前進的單調時鐘。"""

    def __init__(self) -> None:
        """從 0 秒開始。"""
        self.now = 0.0
        """目前的秒數。"""

    def __call__(self) -> float:
        """回傳目前的秒數。"""
        return self.now


def _task(key: str) -> DownloadTask:
    """建立測試用的下載任務。"""
    return DownloadTask(
        tweet_id="100",
        author="alice",
        media_type=MediaType.VIDEO,
        url=f"https://video.twimg.com/{key}",
        key=key,
    )


@pytest.fixture
def clock() -> FakeMonotonic:
    """測試用的單調時鐘。"""
    return FakeMonotonic()


@pytest.fixture
def written() -> list[SelectionProgress]:
    """記錄寫入的進度。"""
    return []


@pytest.fixture
def reporter(
    written: list[SelectionProgress], clock: FakeMonotonic
) -> SelectionProgressReporter:
    """每 2 秒最多寫入一次的進度回報。"""
    return SelectionProgressReporter(
        written.append, interval=2.0, monotonic=clock
    )


def test_reports_files_and_partial_downloads(
    reporter: SelectionProgressReporter,
    written: list[SelectionProgress],
    clock: FakeMonotonic,
) -> None:
    photo, video = _task("image_1.jpg"), _task("video_2.mp4")

    reporter.start([photo, video])
    reporter.update(video, 0, 1000)
    clock.now = 2.0
    reporter.update(video, 500, 1000)
    reporter.update(photo, 0, None)
    clock.now = 4.0
    reporter.finish(DownloadResult(photo, DownloadStatus.SAVED))
    clock.now = 6.0
    reporter.finish(DownloadResult(video, DownloadStatus.FAILED, error="x"))
    reporter.packing()

    assert written == [
        SelectionProgress(DOWNLOADING, done=0, total=2, percent=0),
        # 影片下載了一半：(0 + 0.5) / 2。
        SelectionProgress(DOWNLOADING, done=0, total=2, percent=25),
        # 照片完成，影片仍是一半：(1 + 0.5) / 2。
        SelectionProgress(DOWNLOADING, done=1, total=2, percent=75),
        # 失敗的檔案也算結束。
        SelectionProgress(DOWNLOADING, done=2, total=2, percent=100),
        SelectionProgress(SelectionStage.PACKING, 2, 2, percent=100),
    ]


def test_writes_at_most_once_per_interval(
    reporter: SelectionProgressReporter,
    written: list[SelectionProgress],
    clock: FakeMonotonic,
) -> None:
    video = _task("video_1.mp4")
    reporter.start([video])

    for downloaded in range(100, 1000, 100):
        clock.now += 0.5
        reporter.update(video, downloaded, 1000)

    # 0 秒寫入 0%，之後每 2 秒一次：2 秒（40%）與 4 秒（80%）。
    assert [p.percent for p in written] == [0, 40, 80]


def test_skips_unchanged_progress(
    reporter: SelectionProgressReporter,
    written: list[SelectionProgress],
    clock: FakeMonotonic,
) -> None:
    video = _task("video_1.mp4")
    reporter.start([video])

    clock.now = 5.0
    reporter.update(video, 0, None)

    assert written == [SelectionProgress(DOWNLOADING, 0, 1, 0)]


def test_write_failure_is_logged_and_ignored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fail(progress: SelectionProgress) -> None:
        raise RuntimeError("DynamoDB 無法連線")

    reporter = SelectionProgressReporter(fail)

    with caplog.at_level(logging.WARNING, logger="xmd"):
        reporter.start([_task("image_1.jpg")])
        reporter.packing()

    assert [r.getMessage() for r in caplog.records] == [
        "無法更新打包進度",
        "無法更新打包進度",
    ]
    assert record_fields(caplog.records[0]) == {
        "error": "RuntimeError: DynamoDB 無法連線"
    }
