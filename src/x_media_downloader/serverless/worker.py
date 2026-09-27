"""Worker Lambda：下載工作的媒體、打包 zip 並上傳 S3。

由 API Lambda 以非同步呼叫啟動，事件內容為 ``{"job_id": "..."}``。
"""

import asyncio
import logging
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from x_media_downloader.downloader import DownloadStatus
from x_media_downloader.errors import ConfigurationError, ProviderError
from x_media_downloader.models import FetchFailure
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.archive import ArchiveStore, build_archive
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.jobs import JobRepository
from x_media_downloader.service import DownloadReport, run_download
from x_media_downloader.storage import LocalStorage

logger = logging.getLogger(__name__)
"""本模組的 logger。"""

NO_MEDIA_ERROR = "沒有成功下載任何媒體"
"""所有媒體都下載失敗或推文沒有媒體時的錯誤訊息。"""

UNEXPECTED_ERROR = "發生未預期的錯誤"
"""未預期的例外發生時，回報給使用者的錯誤訊息。"""


def handler(event: Mapping[str, Any], context: object) -> None:
    """Lambda 進入點。"""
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
    job = repository.get(job_id)
    if job is None or not repository.mark_running(job_id):
        logger.warning("略過不存在或已處理的工作 %s", job_id)
        return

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
                repository.mark_failed(
                    job_id,
                    NO_MEDIA_ERROR,
                    failures=failures,
                    tweets_without_media=report.tweets_without_media,
                )
                return

            archive_path = Path(temp) / "media.zip"
            build_archive(media_dir, archive_path)
            key = archives.upload(archive_path, job_id)
    except (ConfigurationError, ProviderError) as exc:
        repository.mark_failed(job_id, str(exc))
        return
    except Exception:
        logger.exception("下載工作 %s 發生未預期的錯誤", job_id)
        repository.mark_failed(job_id, UNEXPECTED_ERROR)
        raise

    repository.mark_succeeded(
        job_id,
        archive_key=key,
        saved=saved,
        failures=failures,
        tweets_without_media=report.tweets_without_media,
    )


def _failures(report: DownloadReport) -> list[FetchFailure]:
    """合併取得失敗的推文與下載失敗的檔案。"""
    failures = list(report.failures)
    failures.extend(
        FetchFailure(r.task.tweet_id, f"{r.task.key}：{r.error}")
        for r in report.results
        if r.status is DownloadStatus.FAILED
    )
    return failures
