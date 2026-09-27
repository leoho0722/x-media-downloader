"""Worker Lambda：下載工作的媒體、打包 zip 並上傳 S3。

由 API Lambda 以非同步呼叫啟動：

- ``{"job_id": "..."}``：下載工作的媒體，上傳個別檔案與全部檔案的 zip。
- ``{"job_id": "...", "selection_id": "..."}``：把使用者在 Gallery 勾選的
  檔案重新打包成 zip。
"""

import asyncio
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import anyio
from pydantic import SecretStr

from x_media_downloader.downloader import DownloadStatus
from x_media_downloader.errors import ConfigurationError, ProviderError
from x_media_downloader.logger import get_logger, log_context
from x_media_downloader.models import FetchFailure
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.archive import ArchiveStore, build_archive
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.jobs import JobFile, JobRepository
from x_media_downloader.service import DownloadReport, run_download
from x_media_downloader.storage import LocalStorage

logger = get_logger("worker")
"""本模組的 logger。"""

NO_MEDIA_ERROR = "沒有成功下載任何媒體"
"""所有媒體都下載失敗或推文沒有媒體時的錯誤訊息。"""

UNEXPECTED_ERROR = "發生未預期的錯誤"
"""未預期的例外發生時，回報給使用者的錯誤訊息。"""

SELECTION_ERROR = "無法打包選取的檔案"
"""重新打包選取的檔案失敗時，回報給使用者的錯誤訊息。"""


def handler(event: Mapping[str, Any], context: object) -> None:
    """Lambda 進入點。"""
    aws.setup_logging()
    with log_context(aws_request_id=getattr(context, "aws_request_id", None)):
        if event.get("selection_id"):
            process_selection(
                str(event["job_id"]),
                str(event["selection_id"]),
                repository=aws.job_repository(),
                archives=aws.archive_store(),
                work_dir=Path(tempfile.gettempdir()),
            )
            return
        asyncio.run(
            process_job(
                str(event["job_id"]),
                settings=aws.settings(),
                repository=aws.job_repository(),
                archives=aws.archive_store(),
                bearer_token=aws.bearer_token,
                work_dir=Path(tempfile.gettempdir()),
            )
        )


async def process_job(
    job_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    bearer_token: Callable[[], str],
    work_dir: Path,
) -> None:
    """處理一個下載工作。

    同一個工作只會被處理一次：狀態不是等待中（例如重複呼叫）時直接略過。

    Args:
        job_id: 工作 ID。
        settings: Lambda 設定。
        repository: 下載工作的儲存庫。
        archives: zip 檔的儲存空間。
        bearer_token: 取得 X API Bearer Token 的函式。
        work_dir: 暫存下載檔案與 zip 的目錄。
    """
    with log_context(job_id=job_id):
        await _process_job(
            job_id,
            settings=settings,
            repository=repository,
            archives=archives,
            bearer_token=bearer_token,
            work_dir=work_dir,
        )


async def _process_job(
    job_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    bearer_token: Callable[[], str],
    work_dir: Path,
) -> None:
    """:func:`process_job` 的本體；log 已綁定 ``job_id``。"""
    job = repository.get(job_id)
    if job is None or not repository.mark_running(job_id):
        logger.warning("略過不存在或已處理的工作")
        return
    logger.info(
        "開始處理下載工作",
        user=job.owner,
        tweets=len(job.tweet_ids),
        include_quoted=job.include_quoted,
    )

    try:
        download_settings = settings.model_copy(
            update={"x_api_bearer_token": SecretStr(bearer_token())}
        )
        with tempfile.TemporaryDirectory(dir=work_dir) as temp:
            media_dir = Path(temp) / "media"
            report = await run_download(
                download_settings,
                job.tweet_ids,
                storage=LocalStorage(media_dir),
                include_quoted=job.include_quoted,
            )
            failures = _failures(report)
            saved = report.count(DownloadStatus.SAVED)
            if saved == 0:
                logger.warning(NO_MEDIA_ERROR, failures=len(failures))
                repository.mark_failed(
                    job_id,
                    NO_MEDIA_ERROR,
                    failures=failures,
                    tweets_without_media=report.tweets_without_media,
                )
                return

            # 個別檔案供 Gallery 勾選後重新打包；打包 zip 時會刪除本機檔案，
            # 因此先上傳。
            files = await _upload_files(report, archives, job_id)
            logger.info("已上傳個別檔案", files=len(files))
            archive_path = Path(temp) / "media.zip"
            count = build_archive(media_dir, archive_path)
            size = (await anyio.Path(archive_path).stat()).st_size
            logger.info("已打包 zip 檔", files=count, bytes=size)
            key = archives.upload(archive_path, job_id)
            logger.info("已上傳 zip 檔", key=key)
    except (ConfigurationError, ProviderError) as exc:
        logger.error("下載工作失敗", error=str(exc))
        repository.mark_failed(job_id, str(exc))
        return
    except Exception:
        logger.exception("下載工作發生未預期的錯誤")
        repository.mark_failed(job_id, UNEXPECTED_ERROR)
        raise

    logger.info("下載工作完成", saved=saved, failures=len(failures))
    repository.mark_succeeded(
        job_id,
        archive_key=key,
        saved=saved,
        failures=failures,
        tweets_without_media=report.tweets_without_media,
        files=files,
    )


async def _upload_files(
    report: DownloadReport, archives: ArchiveStore, job_id: str
) -> list[JobFile]:
    """上傳成功下載的個別檔案，回傳檔案清單（依推文與媒體順序）。"""
    files = []
    for result in report.results:
        if result.status is not DownloadStatus.SAVED or not result.location:
            continue
        path = Path(result.location)
        size = (await anyio.Path(path).stat()).st_size
        archives.upload_media(path, job_id, result.task.key)
        files.append(
            JobFile(
                key=result.task.key,
                type=result.task.media_type.value,
                tweet_id=result.task.tweet_id,
                size=size,
                thumbnail_url=result.task.thumbnail_url,
                duration_ms=result.task.duration_ms,
            )
        )
    return files


def process_selection(
    job_id: str,
    selection_id: str,
    *,
    repository: JobRepository,
    archives: ArchiveStore,
    work_dir: Path,
) -> None:
    """把使用者在 Gallery 勾選的檔案重新打包成 zip。

    同一組選取只會被處理一次：狀態不是等待中（例如重複呼叫）時直接略過。

    Args:
        job_id: 工作 ID。
        selection_id: 選取 ID。
        repository: 下載工作的儲存庫。
        archives: zip 檔與個別檔案的儲存空間。
        work_dir: 暫存 zip 的目錄。
    """
    with log_context(job_id=job_id, selection_id=selection_id):
        job = repository.get(job_id)
        selection = job.selection(selection_id) if job else None
        if selection is None or not repository.mark_selection_running(
            job_id, selection_id
        ):
            logger.warning("略過不存在或已處理的選取")
            return
        logger.info("開始打包選取的檔案", files=len(selection.keys))
        try:
            with tempfile.TemporaryDirectory(dir=work_dir) as temp:
                path = Path(temp) / "selected.zip"
                count = archives.build_selection(job_id, selection.keys, path)
                key = archives.upload_selection(path, job_id, selection_id)
        except Exception:
            logger.exception("打包選取的檔案失敗")
            repository.finish_selection(
                job_id, selection_id, error=SELECTION_ERROR
            )
            raise
        logger.info("已打包選取的檔案", files=count, key=key)
        repository.finish_selection(job_id, selection_id, archive_key=key)


def _failures(report: DownloadReport) -> list[FetchFailure]:
    """合併取得失敗的推文與下載失敗的檔案。"""
    failures = list(report.failures)
    failures.extend(
        FetchFailure(r.task.tweet_id, f"{r.task.key}：{r.error}")
        for r in report.results
        if r.status is DownloadStatus.FAILED
    )
    return failures
