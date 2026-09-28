"""下載工作 DynamoDB 儲存庫的測試。"""

from datetime import timedelta
from typing import Any

import pytest

from x_media_downloader.models import FetchFailure
from x_media_downloader.serverless import jobs
from x_media_downloader.serverless.jobs import (
    FileFailure,
    JobRepository,
    JobStatus,
    Selection,
    SelectionLimitError,
    SelectionProgress,
    SelectionStage,
    selection_id,
)

from .conftest import NOW, USER, FakeClock


def test_create_and_get_round_trip(
    repository: JobRepository, jobs_table: Any
) -> None:
    job = repository.create(["1", "2"], include_quoted=True, owner=USER)

    assert len(job.id) == 32
    assert job.status is JobStatus.PENDING
    assert job.created_at == job.updated_at == NOW
    assert job.expires_at == NOW + timedelta(days=1)
    assert job.owner == USER
    assert repository.get(job.id) == job
    # TTL 屬性必須是 epoch 秒數。
    item = jobs_table.get_item(Key={"job_id": job.id})["Item"]
    assert item["expires_at"] == int((NOW + timedelta(days=1)).timestamp())


def test_get_returns_none_for_missing_job(repository: JobRepository) -> None:
    assert repository.get("0" * 32) is None


def test_mark_running_only_once(
    repository: JobRepository, clock: FakeClock
) -> None:
    job = repository.create(["1"], include_quoted=False, owner=USER)
    clock.advance(5)

    assert repository.mark_running(job.id)
    assert not repository.mark_running(job.id)

    running = repository.get(job.id)
    assert running is not None
    assert running.status is JobStatus.RUNNING
    assert running.updated_at == NOW + timedelta(seconds=5)


def test_mark_running_rejects_missing_job(repository: JobRepository) -> None:
    assert not repository.mark_running("0" * 32)


def test_mark_succeeded_records_results(repository: JobRepository) -> None:
    job = repository.create(["1", "2"], include_quoted=False, owner=USER)

    repository.mark_succeeded(
        job.id,
        media_count=3,
        failures=[FetchFailure("2", "找不到")],
        tweets_without_media=["9"],
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.media_count == 3
    assert done.selections == ()
    assert done.failures == (FetchFailure("2", "找不到"),)
    assert done.tweets_without_media == ("9",)
    assert done.error is None


def test_mark_failed_records_error(repository: JobRepository) -> None:
    job = repository.create(["1"], include_quoted=False, owner=USER)

    repository.mark_failed(job.id, "認證失敗")

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == "認證失敗"
    assert failed.media_count == 0


@pytest.mark.parametrize(
    ("status", "finished"),
    [
        (JobStatus.PENDING, False),
        (JobStatus.RUNNING, False),
        (JobStatus.SUCCEEDED, True),
        (JobStatus.FAILED, True),
    ],
)
def test_is_finished(status: JobStatus, finished: bool) -> None:
    assert status.is_finished is finished


STALE_AFTER = timedelta(minutes=16)
"""打包逾時的時間。"""


def test_selection_id_ignores_order() -> None:
    assert selection_id(["b", "a"]) == selection_id(["a", "b"])
    assert selection_id(["a"]) != selection_id(["a", "b"])
    assert len(selection_id(["a"])) == 16


def test_create_selection(repository: JobRepository, clock: FakeClock) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)

    selection, created = repository.create_selection(
        job.id, ["alice/100/video_2.mp4"], stale_after=STALE_AFTER
    )

    assert created
    assert selection == Selection(
        id=selection_id(["alice/100/video_2.mp4"]),
        status=JobStatus.PENDING,
        keys=("alice/100/video_2.mp4",),
        created_at=NOW,
        updated_at=NOW,
    )
    stored = repository.get(job.id)
    assert stored is not None
    assert stored.selection(selection.id) == selection


def test_create_selection_reuses_existing(
    repository: JobRepository, clock: FakeClock
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)
    first, _ = repository.create_selection(
        job.id, ["a", "b"], stale_after=STALE_AFTER
    )
    clock.advance(60)

    again, created = repository.create_selection(
        job.id, ["a", "b"], stale_after=STALE_AFTER
    )

    assert not created
    assert again == first


def test_create_selection_retries_failed_or_stale(
    repository: JobRepository, clock: FakeClock
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)
    failed, _ = repository.create_selection(
        job.id, ["a"], stale_after=STALE_AFTER
    )
    repository.finish_selection(job.id, failed.id, error="無法打包")
    stale, _ = repository.create_selection(
        job.id, ["b"], stale_after=STALE_AFTER
    )
    repository.mark_selection_running(job.id, stale.id)
    done, _ = repository.create_selection(
        job.id, ["c"], stale_after=STALE_AFTER
    )
    repository.mark_selection_running(job.id, done.id)
    repository.finish_selection(
        job.id, done.id, archive_key="archives/x/c.zip", saved=1
    )
    clock.advance(STALE_AFTER.total_seconds() + 1)

    retried, created = repository.create_selection(
        job.id, ["a"], stale_after=STALE_AFTER
    )
    restarted, restarted_created = repository.create_selection(
        job.id, ["b"], stale_after=STALE_AFTER
    )

    assert created
    assert retried.status is JobStatus.PENDING
    assert retried.error is None
    assert restarted_created
    assert restarted.status is JobStatus.PENDING
    # 已打包好的選取即使很久以前完成也直接沿用，不重新下載。
    reused, reused_created = repository.create_selection(
        job.id, ["c"], stale_after=STALE_AFTER
    )
    assert not reused_created
    assert reused.status is JobStatus.SUCCEEDED
    assert reused.archive_key == "archives/x/c.zip"


def test_create_selection_limit(
    repository: JobRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "MAX_SELECTIONS_PER_JOB", 2)
    job = repository.create(["100"], include_quoted=False, owner=USER)
    repository.create_selection(job.id, ["a"], stale_after=STALE_AFTER)
    repository.create_selection(job.id, ["b"], stale_after=STALE_AFTER)

    # 已經建立過的選取不受上限影響。
    _, created = repository.create_selection(
        job.id, ["a"], stale_after=STALE_AFTER
    )
    assert not created
    with pytest.raises(SelectionLimitError):
        repository.create_selection(job.id, ["c"], stale_after=STALE_AFTER)
    # 達到上限後，失敗的選取仍可以重新打包。
    failed = selection_id(["b"])
    repository.finish_selection(job.id, failed, error="無法打包")
    retried, created = repository.create_selection(
        job.id, ["b"], stale_after=STALE_AFTER
    )
    assert created
    assert retried.status is JobStatus.PENDING


def test_selection_lifecycle(
    repository: JobRepository, clock: FakeClock
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)
    selection, _ = repository.create_selection(
        job.id, ["a"], stale_after=STALE_AFTER
    )
    clock.advance(5)

    assert repository.mark_selection_running(job.id, selection.id)
    assert not repository.mark_selection_running(job.id, selection.id)
    repository.finish_selection(
        job.id,
        selection.id,
        archive_key="archives/x/y.zip",
        saved=1,
        failures=[FileFailure("alice/100/video_2.mp4", "HTTP 403")],
    )

    stored = repository.get(job.id)
    assert stored is not None
    done = stored.selection(selection.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.archive_key == "archives/x/y.zip"
    assert done.saved == 1
    assert done.failures == (FileFailure("alice/100/video_2.mp4", "HTTP 403"),)
    assert done.error is None
    assert done.updated_at == NOW + timedelta(seconds=5)


def test_selection_progress_is_recorded_while_running(
    repository: JobRepository,
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)
    selection, _ = repository.create_selection(
        job.id, ["a", "b"], stale_after=STALE_AFTER
    )
    progress = SelectionProgress(
        stage=SelectionStage.DOWNLOADING, done=1, total=2, percent=65
    )

    # 還沒開始打包時不寫入。
    assert not repository.update_selection_progress(
        job.id, selection.id, progress
    )
    repository.mark_selection_running(job.id, selection.id)
    assert repository.update_selection_progress(job.id, selection.id, progress)

    stored = repository.get(job.id)
    assert stored is not None
    running = stored.selection(selection.id)
    assert running is not None
    assert running.progress == progress

    # 結束後保留最後的進度，但不再寫入。
    repository.finish_selection(
        job.id, selection.id, archive_key="archives/x/y.zip", saved=2
    )
    assert not repository.update_selection_progress(
        job.id,
        selection.id,
        SelectionProgress(SelectionStage.PACKING, 2, 2, 100),
    )
    stored = repository.get(job.id)
    assert stored is not None
    finished = stored.selection(selection.id)
    assert finished is not None
    assert finished.progress == progress


def test_finish_selection_without_archive_is_failure(
    repository: JobRepository,
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)
    selection, _ = repository.create_selection(
        job.id, ["a"], stale_after=STALE_AFTER
    )

    repository.finish_selection(
        job.id,
        selection.id,
        failures=[FileFailure("a", "HTTP 404")],
        error="選擇的檔案都無法下載",
    )

    stored = repository.get(job.id)
    assert stored is not None
    failed = stored.selection(selection.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.archive_key is None
    assert failed.saved == 0
    assert failed.failures == (FileFailure("a", "HTTP 404"),)
    assert failed.error == "選擇的檔案都無法下載"
