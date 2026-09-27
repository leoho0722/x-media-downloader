"""下載工作 DynamoDB 儲存庫的測試。"""

from datetime import timedelta
from typing import Any

import pytest

from x_media_downloader.models import FetchFailure
from x_media_downloader.serverless import jobs
from x_media_downloader.serverless.jobs import (
    JobFile,
    JobRepository,
    JobStatus,
    Selection,
    SelectionLimitError,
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
        archive_key="archives/x.zip",
        saved=3,
        failures=[FetchFailure("2", "找不到")],
        tweets_without_media=["9"],
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.archive_key == "archives/x.zip"
    assert done.saved == 3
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
    assert failed.archive_key is None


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


FILES = (
    JobFile(
        key="alice/100_1.jpg",
        type="photo",
        tweet_id="100",
        size=1024,
        thumbnail_url="https://pbs.twimg.com/media/A?format=jpg&name=small",
    ),
    JobFile(
        key="alice/100_2.mp4",
        type="video",
        tweet_id="100",
        size=4096,
        thumbnail_url="https://pbs.twimg.com/thumb/V.jpg",
        duration_ms=15250,
    ),
)
"""測試用的檔案清單。"""

STALE_AFTER = timedelta(minutes=16)
"""打包逾時的時間。"""


def test_mark_succeeded_records_files(repository: JobRepository) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)

    repository.mark_succeeded(
        job.id, archive_key="archives/x.zip", saved=2, files=FILES
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.files == FILES
    assert done.selections == ()


def test_selection_id_ignores_order() -> None:
    assert selection_id(["b", "a"]) == selection_id(["a", "b"])
    assert selection_id(["a"]) != selection_id(["a", "b"])
    assert len(selection_id(["a"])) == 16


def test_create_selection(repository: JobRepository, clock: FakeClock) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)

    selection, created = repository.create_selection(
        job.id, ["alice/100_2.mp4"], stale_after=STALE_AFTER
    )

    assert created
    assert selection == Selection(
        id=selection_id(["alice/100_2.mp4"]),
        status=JobStatus.PENDING,
        keys=("alice/100_2.mp4",),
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
        job.id, selection.id, archive_key="archives/x/y.zip"
    )

    stored = repository.get(job.id)
    assert stored is not None
    done = stored.selection(selection.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.archive_key == "archives/x/y.zip"
    assert done.updated_at == NOW + timedelta(seconds=5)
