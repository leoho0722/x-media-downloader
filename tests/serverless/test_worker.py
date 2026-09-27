"""Worker Lambda 的測試。"""

import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import boto3
import pytest
import respx

from x_media_downloader.models import FetchFailure
from x_media_downloader.providers.x_api_provider import DEFAULT_BASE_URL
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.jobs import JobRepository, JobStatus
from x_media_downloader.serverless.worker import (
    NO_MEDIA_ERROR,
    UNEXPECTED_ERROR,
    handler,
    process_job,
)

from .conftest import (
    ARCHIVE_BUCKET,
    JOBS_TABLE,
    REGION,
    TOKEN_PARAMETER,
    USAGE_TABLE,
    USER,
)

TWEETS_URL = f"{DEFAULT_BASE_URL}/tweets"
"""``GET /2/tweets`` 的完整網址。"""

PHOTO_URL = "https://pbs.twimg.com/media/P?format=jpg&name=orig"
"""測試推文中照片的原始尺寸網址。"""

VIDEO_URL = "https://video.twimg.com/v/1280x720/hi.mp4"
"""測試推文中影片的最高畫質網址。"""

LOOKUP_RESPONSE = {
    "data": [
        {
            "id": "100",
            "author_id": "1",
            "attachments": {"media_keys": ["3_1", "7_2"]},
        }
    ],
    "includes": {
        "users": [{"id": "1", "username": "alice"}],
        "media": [
            {
                "media_key": "3_1",
                "type": "photo",
                "url": "https://pbs.twimg.com/media/P.jpg",
            },
            {
                "media_key": "7_2",
                "type": "video",
                "variants": [
                    {
                        "bit_rate": 2176000,
                        "content_type": "video/mp4",
                        "url": VIDEO_URL,
                    }
                ],
            },
        ],
    },
}
"""包含一張照片與一部影片的推文查詢回應。"""


async def _process(
    job_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    work_dir: Path,
    token: str = "token",
) -> None:
    """以固定的 Bearer Token 執行 :func:`process_job`。"""
    await process_job(
        job_id,
        settings=settings,
        repository=repository,
        archives=archives,
        bearer_token=lambda: token,
        work_dir=work_dir,
    )


def _zip_entries(s3_client: Any, key: str) -> dict[str, bytes]:
    """下載 S3 上的 zip 並回傳其內容。"""
    body = s3_client.get_object(Bucket=ARCHIVE_BUCKET, Key=key)["Body"]
    with zipfile.ZipFile(io.BytesIO(body.read())) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


async def test_process_job_uploads_zip_of_highest_quality_media(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    api = respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await _process(
        job.id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.saved == 2
    assert done.archive_key == f"archives/{job.id}.zip"
    assert _zip_entries(s3_client, done.archive_key) == {
        "alice/100_1.jpg": b"photo",
        "alice/100_2.mp4": b"video",
    }
    assert api.calls.last.request.headers["Authorization"] == "Bearer token"
    # 暫存檔案在完成後都會被清除。
    assert [p async for p in anyio.Path(tmp_path).iterdir()] == []


async def test_process_job_records_partial_failures(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={
            **LOOKUP_RESPONSE,
            "errors": [{"resource_id": "404", "detail": "Not Found"}],
        }
    )
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(status_code=403)
    job = repository.create(["100", "404"], include_quoted=False, owner=USER)

    await _process(
        job.id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.saved == 1
    assert done.failures == (
        FetchFailure("404", "Not Found"),
        FetchFailure("100", "alice/100_2.mp4：HTTP 403"),
    )


async def test_process_job_fails_when_nothing_is_downloaded(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={"data": [{"id": "100", "author_id": "1"}]}
    )
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await _process(
        job.id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == NO_MEDIA_ERROR
    assert failed.tweets_without_media == ("100",)
    assert "Contents" not in s3_client.list_objects_v2(Bucket=ARCHIVE_BUCKET)


async def test_process_job_records_provider_errors(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(401, json={"title": "Unauthorized"})
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await _process(
        job.id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error is not None
    assert "HTTP 401" in failed.error


async def test_process_job_marks_unexpected_errors_and_reraises(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)

    def broken_token() -> str:
        raise RuntimeError("SSM 無法連線")

    with pytest.raises(RuntimeError, match="SSM 無法連線"):
        await process_job(
            job.id,
            settings=settings,
            repository=repository,
            archives=archives,
            bearer_token=broken_token,
            work_dir=tmp_path,
        )

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == UNEXPECTED_ERROR


async def test_process_job_skips_jobs_already_started(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    api = respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    job = repository.create(["100"], include_quoted=False, owner=USER)
    repository.mark_running(job.id)

    await _process(
        job.id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    assert not api.called
    running = repository.get(job.id)
    assert running is not None
    assert running.status is JobStatus.RUNNING


async def test_process_job_ignores_missing_job(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
) -> None:
    await _process(
        "0" * 32,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    assert repository.get("0" * 32) is None


def test_handler_reads_token_from_ssm(
    monkeypatch: pytest.MonkeyPatch,
    jobs_table: Any,
    s3_client: Any,
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
) -> None:
    boto3.client("ssm", region_name=REGION).put_parameter(
        Name=TOKEN_PARAMETER, Value="from-ssm", Type="SecureString"
    )
    monkeypatch.setenv("XMD_JOBS_TABLE", JOBS_TABLE)
    monkeypatch.setenv("XMD_ARCHIVE_BUCKET", ARCHIVE_BUCKET)
    monkeypatch.setenv("XMD_USAGE_TABLE", USAGE_TABLE)
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN_PARAMETER", TOKEN_PARAMETER)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "xmd-worker")
    aws.reset()
    api = respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    job = aws.job_repository().create(
        ["100"], include_quoted=False, owner=USER
    )

    handler({"job_id": job.id}, SimpleNamespace(aws_request_id="req-1"))

    done = aws.job_repository().get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert api.calls.last.request.headers["Authorization"] == (
        "Bearer from-ssm"
    )
    # 在 Lambda 上每行都是 JSON，並帶著 job_id 與 aws_request_id。
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    messages = [log["message"] for log in logs]
    assert messages[0] == "開始處理下載工作"
    assert "已上傳 zip 檔" in messages
    assert messages[-1] == "下載工作完成"
    worker_logs = [log for log in logs if log["logger"] == "worker"]
    assert all(log["job_id"] == job.id for log in worker_logs)
    assert all(log["aws_request_id"] == "req-1" for log in logs)
    assert worker_logs[-1] == {
        **worker_logs[-1],
        "level": "INFO",
        "level_label": "資訊",
        "saved": 2,
        "failures": 0,
    }
