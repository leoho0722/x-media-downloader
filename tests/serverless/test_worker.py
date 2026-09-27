"""Worker Lambda 的測試。"""

import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import boto3
import pytest
import respx
from botocore.exceptions import ClientError
from pydantic import SecretStr

from x_media_downloader.config import AppEnv
from x_media_downloader.models import FetchFailure
from x_media_downloader.providers.x_api_provider import DEFAULT_BASE_URL
from x_media_downloader.serverless import aws, worker
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.jobs import (
    FileFailure,
    JobRepository,
    JobStatus,
    SelectionProgress,
    SelectionStage,
)
from x_media_downloader.serverless.worker import (
    MANIFEST_MISSING_ERROR,
    NO_FILES_ERROR,
    NO_MEDIA_ERROR,
    SELECTION_ERROR,
    UNEXPECTED_ERROR,
    handler,
    process_job,
    process_selection,
)

from .conftest import (
    ARCHIVE_BUCKET,
    REGION,
    TOKEN_PARAMETER,
    USER,
    set_lambda_env,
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
                "preview_image_url": "https://pbs.twimg.com/thumb/V.jpg",
                "duration_ms": 15250,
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


EXPECTED_MANIFEST = {
    "alice_100": [
        {
            "file": "alice/100/image_1.jpg",
            "type": "photo",
            "url": PHOTO_URL,
            "thumbnail_url": (
                "https://pbs.twimg.com/media/P?format=jpg&name=small"
            ),
            "duration_ms": None,
        },
        {
            "file": "alice/100/video_2.mp4",
            "type": "video",
            "url": VIDEO_URL,
            "thumbnail_url": "https://pbs.twimg.com/thumb/V.jpg",
            "duration_ms": 15250,
        },
    ]
}
"""測試推文的媒體清單。"""

STALE_AFTER = timedelta(minutes=16)
"""打包逾時的時間。"""


async def _process(
    job_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    token: str = "token",
) -> None:
    """以固定的 Bearer Token 執行 :func:`process_job`。"""
    await process_job(
        job_id,
        settings=settings,
        repository=repository,
        archives=archives,
        bearer_token=lambda: token,
    )


def _manifest(s3_client: Any, job_id: str) -> Any:
    """讀取 S3 上的媒體清單 JSON。"""
    body = s3_client.get_object(
        Bucket=ARCHIVE_BUCKET, Key=f"manifests/{job_id}.json"
    )["Body"]
    return json.loads(body.read())


def _zip_entries(s3_client: Any, key: str) -> dict[str, bytes]:
    """下載 S3 上的 zip 並回傳其內容。"""
    body = s3_client.get_object(Bucket=ARCHIVE_BUCKET, Key=key)["Body"]
    with zipfile.ZipFile(io.BytesIO(body.read())) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _keys(s3_client: Any) -> list[str]:
    """回傳 bucket 中所有物件的鍵。"""
    listed = s3_client.list_objects_v2(Bucket=ARCHIVE_BUCKET)
    return [item["Key"] for item in listed.get("Contents", [])]


async def test_process_job_saves_manifest_without_downloading(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    respx_mock: respx.MockRouter,
) -> None:
    api = respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await _process(
        job.id, settings=settings, repository=repository, archives=archives
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.media_count == 2
    assert done.failures == ()
    assert api.calls.last.request.headers["Authorization"] == "Bearer token"
    # 只呼叫 X API，還沒有下載任何媒體（未設定的網址會讓 respx 報錯）。
    assert len(respx_mock.calls) == 1
    assert _keys(s3_client) == [f"manifests/{job.id}.json"]
    assert _manifest(s3_client, job.id) == EXPECTED_MANIFEST


async def test_process_job_records_unavailable_tweets(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={
            **LOOKUP_RESPONSE,
            "errors": [{"resource_id": "404", "detail": "Not Found"}],
        }
    )
    job = repository.create(["100", "404"], include_quoted=False, owner=USER)

    await _process(
        job.id, settings=settings, repository=repository, archives=archives
    )

    done = repository.get(job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.media_count == 2
    assert done.failures == (FetchFailure("404", "Not Found"),)


async def test_process_job_fails_when_no_media_is_found(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={"data": [{"id": "100", "author_id": "1"}]}
    )
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await _process(
        job.id, settings=settings, repository=repository, archives=archives
    )

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == NO_MEDIA_ERROR
    assert failed.tweets_without_media == ("100",)
    assert _keys(s3_client) == []


async def test_process_job_records_provider_errors(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(401, json={"title": "Unauthorized"})
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await _process(
        job.id, settings=settings, repository=repository, archives=archives
    )

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error is not None
    assert "HTTP 401" in failed.error
    # Lambda 的 Bearer Token 來自 SSM，錯誤訊息指向該參數。
    assert f"SSM 參數 {TOKEN_PARAMETER}" in failed.error


def test_lambda_uses_prod_credentials(settings: ServerlessSettings) -> None:
    assert settings.env is AppEnv.PROD
    credentials = settings.model_copy(
        update={"x_api_bearer_token": SecretStr("from-ssm")}
    ).x_api_credentials()
    assert credentials.bearer_token is not None
    assert credentials.bearer_token.get_secret_value() == "from-ssm"


async def test_process_job_marks_unexpected_errors_and_reraises(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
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
        )

    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == UNEXPECTED_ERROR


async def test_process_job_skips_jobs_already_started(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    respx_mock: respx.MockRouter,
) -> None:
    api = respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    job = repository.create(["100"], include_quoted=False, owner=USER)
    repository.mark_running(job.id)

    await _process(
        job.id, settings=settings, repository=repository, archives=archives
    )

    assert not api.called
    running = repository.get(job.id)
    assert running is not None
    assert running.status is JobStatus.RUNNING


async def test_process_job_ignores_missing_job(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
) -> None:
    await _process(
        "0" * 32, settings=settings, repository=repository, archives=archives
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
    set_lambda_env(monkeypatch)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "xmd-worker")
    aws.reset()
    api = respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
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
    assert "已儲存媒體清單" in messages
    assert messages[-1] == "下載工作完成"
    worker_logs = [log for log in logs if log["logger"] == "worker"]
    assert all(log["job_id"] == job.id for log in worker_logs)
    assert all(log["aws_request_id"] == "req-1" for log in logs)
    assert worker_logs[-1] == {
        **worker_logs[-1],
        "level": "INFO",
        "level_label": "資訊",
        "media": 2,
        "failures": 0,
    }


async def _succeeded_job(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    respx_mock: respx.MockRouter,
) -> str:
    """建立並完成一個有照片與影片的工作（已存好媒體清單），回傳工作 ID。"""
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    job = repository.create(["100"], include_quoted=False, owner=USER)
    await _process(
        job.id, settings=settings, repository=repository, archives=archives
    )
    return job.id


async def _select(
    job_id: str,
    keys: list[str],
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    work_dir: Path,
) -> str:
    """建立選取並執行 :func:`process_selection`，回傳選取 ID。"""
    selection, _ = repository.create_selection(
        job_id, keys, stale_after=STALE_AFTER
    )
    await process_selection(
        job_id,
        selection.id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=work_dir,
    )
    return selection.id


async def test_process_selection_downloads_selected_files_from_manifest(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    job_id = await _succeeded_job(settings, repository, archives, respx_mock)
    photo = respx_mock.get(PHOTO_URL).respond(content=b"photo")
    video = respx_mock.get(VIDEO_URL).respond(content=b"video")

    selection_id = await _select(
        job_id,
        ["alice/100/video_2.mp4"],
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    job = repository.get(job_id)
    assert job is not None
    done = job.selection(selection_id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.saved == 1
    assert done.failures == ()
    assert done.archive_key == f"archives/{job_id}/{selection_id}.zip"
    assert _zip_entries(s3_client, done.archive_key) == {
        "alice/100/video_2.mp4": b"video"
    }
    # 最後寫入的進度是下載完、開始打包。
    assert done.progress == SelectionProgress(
        SelectionStage.PACKING, done=1, total=1, percent=100
    )
    # 只下載選取的檔案，網址取自媒體清單；暫存檔案都已清除。
    assert video.call_count == 1
    assert not photo.called
    assert [p async for p in anyio.Path(tmp_path).iterdir()] == []

    # 重複呼叫不會再下載一次。
    await process_selection(
        job_id,
        selection_id,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )
    job = repository.get(job_id)
    assert job is not None
    assert job.selection(selection_id) == done
    assert video.call_count == 1


async def test_process_selection_skips_files_that_fail_to_download(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    job_id = await _succeeded_job(settings, repository, archives, respx_mock)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(403)

    selection_id = await _select(
        job_id,
        ["alice/100/image_1.jpg", "alice/100/video_2.mp4"],
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    job = repository.get(job_id)
    assert job is not None
    done = job.selection(selection_id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.saved == 1
    assert done.failures == (FileFailure("alice/100/video_2.mp4", "HTTP 403"),)
    assert done.archive_key is not None
    assert _zip_entries(s3_client, done.archive_key) == {
        "alice/100/image_1.jpg": b"photo"
    }


async def test_process_selection_fails_when_every_download_fails(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    job_id = await _succeeded_job(settings, repository, archives, respx_mock)
    respx_mock.get(PHOTO_URL).respond(404)
    respx_mock.get(VIDEO_URL).respond(404)

    selection_id = await _select(
        job_id,
        ["alice/100/image_1.jpg", "alice/100/video_2.mp4"],
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    job = repository.get(job_id)
    assert job is not None
    failed = job.selection(selection_id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == NO_FILES_ERROR
    assert [f.file for f in failed.failures] == [
        "alice/100/image_1.jpg",
        "alice/100/video_2.mp4",
    ]
    assert failed.archive_key is None
    assert _keys(s3_client) == [f"manifests/{job_id}.json"]


async def test_process_selection_fails_without_manifest(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    s3_client: Any,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    job_id = await _succeeded_job(settings, repository, archives, respx_mock)
    # 媒體清單已經被 lifecycle 規則刪除之類的情況。
    s3_client.delete_object(
        Bucket=ARCHIVE_BUCKET, Key=f"manifests/{job_id}.json"
    )

    selection_id = await _select(
        job_id,
        ["alice/100/image_1.jpg"],
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    job = repository.get(job_id)
    assert job is not None
    failed = job.selection(selection_id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == MANIFEST_MISSING_ERROR


async def test_process_selection_records_unexpected_error(
    monkeypatch: pytest.MonkeyPatch,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
) -> None:
    job_id = await _succeeded_job(settings, repository, archives, respx_mock)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")

    def broken_upload(*args: object) -> str:
        raise ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "denied"}},
            "PutObject",
        )

    monkeypatch.setattr(archives, "upload_archive", broken_upload)
    selection, _ = repository.create_selection(
        job_id, ["alice/100/image_1.jpg"], stale_after=STALE_AFTER
    )

    with pytest.raises(ClientError):
        await process_selection(
            job_id,
            selection.id,
            settings=settings,
            repository=repository,
            archives=archives,
            work_dir=tmp_path,
        )

    job = repository.get(job_id)
    assert job is not None
    failed = job.selection(selection.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == SELECTION_ERROR
    assert [p async for p in anyio.Path(tmp_path).iterdir()] == []


async def test_process_selection_skips_missing_selection(
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    tmp_path: Path,
) -> None:
    job = repository.create(["100"], include_quoted=False, owner=USER)

    await process_selection(
        job.id,
        "0" * 16,
        settings=settings,
        repository=repository,
        archives=archives,
        work_dir=tmp_path,
    )

    unchanged = repository.get(job.id)
    assert unchanged is not None
    assert unchanged.selections == ()


async def test_handler_routes_selection_events(
    monkeypatch: pytest.MonkeyPatch,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    respx_mock: respx.MockRouter,
) -> None:
    job_id = await _succeeded_job(settings, repository, archives, respx_mock)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    selection, _ = repository.create_selection(
        job_id, ["alice/100/image_1.jpg"], stale_after=STALE_AFTER
    )
    monkeypatch.setattr(
        worker,
        "aws",
        SimpleNamespace(
            setup_logging=lambda: None,
            settings=lambda: settings,
            job_repository=lambda: repository,
            archive_store=lambda: archives,
        ),
    )

    await anyio.to_thread.run_sync(
        handler, {"job_id": job_id, "selection_id": selection.id}, None
    )

    job = repository.get(job_id)
    assert job is not None
    done = job.selection(selection.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
