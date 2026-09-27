"""下載工作 DynamoDB 儲存庫的測試。"""

from datetime import timedelta
from typing import Any

import pytest

from x_media_downloader.models import FetchFailure
from x_media_downloader.serverless.jobs import JobRepository, JobStatus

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
