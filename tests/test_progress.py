"""CLI 下載進度條的測試。"""

import io

from rich.console import Console

from x_media_downloader.downloader import (
    DownloadResult,
    DownloadStatus,
    DownloadTask,
)
from x_media_downloader.models import MediaType
from x_media_downloader.progress import OVERALL_LABEL, DownloadProgressBar


def _task(key: str) -> DownloadTask:
    """建立測試用的下載任務。"""
    return DownloadTask(
        tweet_id="1",
        author="alice",
        media_type=MediaType.VIDEO,
        url="https://video.twimg.com/v/a.mp4",
        key=key,
    )


def _bar() -> DownloadProgressBar:
    """建立輸出到記憶體的進度條。"""
    return DownloadProgressBar(Console(file=io.StringIO(), width=100))


def _rows(bar: DownloadProgressBar) -> dict[str, tuple[float, float | None]]:
    """回傳目前顯示的每一列：名稱對應（已完成、總數）。"""
    return {
        task.description: (task.completed, task.total)
        for task in bar._progress.tasks
        if task.visible
    }


def test_overall_row_waits_for_task_count() -> None:
    bar = _bar()

    assert _rows(bar) == {OVERALL_LABEL: (0, None)}

    bar.start([_task("alice_1_image_1.jpg"), _task("alice_1_video_2.mp4")])

    assert _rows(bar) == {OVERALL_LABEL: (0, 2)}


def test_file_rows_follow_downloads() -> None:
    bar = _bar()
    photo, video = _task("alice_1_image_1.jpg"), _task("alice_1_video_2.mp4")
    bar.start([photo, video])

    bar.update(video, 0, 1000)
    bar.update(video, 400, 1000)
    bar.update(photo, 0, None)

    assert _rows(bar) == {
        OVERALL_LABEL: (0, 2),
        "alice_1_video_2.mp4": (400, 1000),
        "alice_1_image_1.jpg": (0, None),
    }

    # 重試時從 0 重新開始。
    bar.update(video, 0, 1000)
    assert _rows(bar)["alice_1_video_2.mp4"] == (0, 1000)

    bar.finish(DownloadResult(video, DownloadStatus.SAVED))
    bar.finish(DownloadResult(photo, DownloadStatus.FAILED, error="HTTP 404"))

    assert _rows(bar) == {OVERALL_LABEL: (2, 2)}


def test_skipped_files_only_advance_overall() -> None:
    bar = _bar()
    task = _task("alice_1_image_1.jpg")
    bar.start([task])

    bar.finish(DownloadResult(task, DownloadStatus.SKIPPED))

    assert _rows(bar) == {OVERALL_LABEL: (1, 1)}


def test_overall_row_is_hidden_without_tasks() -> None:
    bar = _bar()

    bar.start([])

    assert _rows(bar) == {}


def test_long_file_names_keep_their_end() -> None:
    bar = _bar()
    task = _task("someone_long_name_1234567890123456789_video_3.mp4")

    bar.update(task, 0, 10)

    assert "…1234567890123456789_video_3.mp4" in _rows(bar)
