"""Worker Lambda：先列出媒體清單，使用者按下下載時再下載並打包 zip。

由 API Lambda 以非同步呼叫啟動：

- ``{"job_id": "..."}``：透過 X API 取得推文，把最高畫質的網址等資訊存成
  媒體清單（S3 上的 JSON），這時不下載媒體。
- ``{"job_id": "...", "selection_id": "..."}``：使用者在 Gallery 按下「全部
  下載」或「下載選取的檔案」後，依媒體清單從 X 的 CDN 下載這些檔案並打包
  成 zip。
"""

import asyncio
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from x_media_downloader.downloader import DownloadStatus
from x_media_downloader.errors import ConfigurationError, ProviderError
from x_media_downloader.logger import get_logger, log_context
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.archive import ArchiveStore, build_archive
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.jobs import FileFailure, JobRepository
from x_media_downloader.serverless.manifest import Manifest
from x_media_downloader.serverless.selection_progress import (
    SelectionProgressReporter,
)
from x_media_downloader.service import run_plan, run_tasks
from x_media_downloader.storage import LocalStorage

logger = get_logger("worker")
"""本模組的 logger。"""

NO_MEDIA_ERROR = "沒有找到任何可下載的媒體"
"""推文都取得失敗或都沒有媒體時的錯誤訊息。"""

UNEXPECTED_ERROR = "發生未預期的錯誤"
"""未預期的例外發生時，回報給使用者的錯誤訊息。"""

NO_FILES_ERROR = "選擇的檔案都無法下載"
"""打包時所有檔案都下載失敗的錯誤訊息。"""

MANIFEST_MISSING_ERROR = "媒體清單已過期，請重新建立下載工作"
"""打包時找不到媒體清單的錯誤訊息。"""

SELECTION_ERROR = "無法打包檔案"
"""打包 zip 時發生未預期錯誤的訊息。"""


def handler(event: Mapping[str, Any], context: object) -> None:
    """Lambda 進入點。"""
    aws.setup_logging()
    with log_context(aws_request_id=getattr(context, "aws_request_id", None)):
        if event.get("selection_id"):
            asyncio.run(
                process_selection(
                    str(event["job_id"]),
                    str(event["selection_id"]),
                    settings=aws.settings(),
                    repository=aws.job_repository(),
                    archives=aws.archive_store(),
                    work_dir=Path(tempfile.gettempdir()),
                )
            )
            return
        asyncio.run(
            process_job(
                str(event["job_id"]),
                settings=aws.settings(),
                repository=aws.job_repository(),
                archives=aws.archive_store(),
                bearer_token=aws.bearer_token,
            )
        )


async def process_job(
    job_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    bearer_token: Callable[[], str],
) -> None:
    """處理一個下載工作：取得推文，存下媒體清單。

    同一個工作只會被處理一次：狀態不是等待中（例如重複呼叫）時直接略過。

    Args:
        job_id: 工作 ID。
        settings: Lambda 設定。
        repository: 下載工作的儲存庫。
        archives: 媒體清單的儲存空間。
        bearer_token: 取得 X API Bearer Token 的函式。
    """
    with log_context(job_id=job_id):
        await _process_job(
            job_id,
            settings=settings,
            repository=repository,
            archives=archives,
            bearer_token=bearer_token,
        )


async def _process_job(
    job_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    bearer_token: Callable[[], str],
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
        plan = await run_plan(
            settings.model_copy(
                update={"x_api_bearer_token": SecretStr(bearer_token())}
            ),
            job.tweet_ids,
            include_quoted=job.include_quoted,
        )
        if not plan.tasks:
            logger.warning(NO_MEDIA_ERROR, failures=len(plan.failures))
            repository.mark_failed(
                job_id,
                NO_MEDIA_ERROR,
                failures=plan.failures,
                tweets_without_media=plan.tweets_without_media,
            )
            return
        # 這時不下載媒體：使用者按下下載後，才依清單下載選擇的檔案。
        manifest = Manifest.from_tasks(plan.tasks)
        key = archives.put_manifest(job_id, manifest)
        logger.info("已儲存媒體清單", key=key, media=len(manifest))
    except (ConfigurationError, ProviderError) as exc:
        logger.error("下載工作失敗", error=str(exc))
        repository.mark_failed(job_id, str(exc))
        return
    except Exception:
        logger.exception("下載工作發生未預期的錯誤")
        repository.mark_failed(job_id, UNEXPECTED_ERROR)
        raise

    logger.info(
        "下載工作完成", media=len(manifest), failures=len(plan.failures)
    )
    repository.mark_succeeded(
        job_id,
        media_count=len(manifest),
        failures=plan.failures,
        tweets_without_media=plan.tweets_without_media,
    )


async def process_selection(
    job_id: str,
    selection_id: str,
    *,
    settings: ServerlessSettings,
    repository: JobRepository,
    archives: ArchiveStore,
    work_dir: Path,
) -> None:
    """依媒體清單下載使用者要的檔案（全部或選取的），打包成 zip 上傳 S3。

    下載失敗的檔案會略過並記錄在選取上；全部都失敗時打包失敗。同一組選取
    只會被處理一次：狀態不是等待中（例如重複呼叫）時直接略過。下載與打包
    的進度會定期寫進選取紀錄，讓網頁顯示進度條。

    Args:
        job_id: 工作 ID。
        selection_id: 選取 ID。
        settings: Lambda 設定（逾時、並行數與重試次數）。
        repository: 下載工作的儲存庫。
        archives: 媒體清單與 zip 檔的儲存空間。
        work_dir: 暫存下載檔案與 zip 的目錄。
    """
    with log_context(job_id=job_id, selection_id=selection_id):
        job = repository.get(job_id)
        selection = job.selection(selection_id) if job else None
        if selection is None or not repository.mark_selection_running(
            job_id, selection_id
        ):
            logger.warning("略過不存在或已處理的選取")
            return
        logger.info("開始下載並打包檔案", files=len(selection.keys))
        try:
            manifest = archives.get_manifest(job_id)
            if manifest is None:
                logger.error(MANIFEST_MISSING_ERROR)
                repository.finish_selection(
                    job_id, selection_id, error=MANIFEST_MISSING_ERROR
                )
                return
            tasks = manifest.tasks(selection.keys)
            progress = SelectionProgressReporter(
                lambda value: repository.update_selection_progress(
                    job_id, selection_id, value
                )
            )
            with tempfile.TemporaryDirectory(dir=work_dir) as temp:
                media_dir = Path(temp) / "media"
                results = await run_tasks(
                    settings,
                    tasks,
                    storage=LocalStorage(media_dir),
                    progress=progress,
                )
                saved = [
                    (Path(r.location), r.task.key)
                    for r in results
                    if r.status is DownloadStatus.SAVED and r.location
                ]
                failures = [
                    FileFailure(r.task.key, r.error or "下載失敗")
                    for r in results
                    if r.status is DownloadStatus.FAILED
                ]
                for failure in failures:
                    logger.warning(
                        "檔案下載失敗",
                        file=failure.file,
                        reason=failure.reason,
                    )
                if not saved:
                    repository.finish_selection(
                        job_id,
                        selection_id,
                        failures=failures,
                        error=NO_FILES_ERROR,
                    )
                    return
                progress.packing()
                path = Path(temp) / "media.zip"
                count = build_archive(saved, path)
                size = path.stat().st_size
                key = archives.upload_archive(path, job_id, selection_id)
        except Exception:
            logger.exception("打包 zip 檔失敗")
            repository.finish_selection(
                job_id, selection_id, error=SELECTION_ERROR
            )
            raise
        logger.info(
            "已打包 zip 檔",
            files=count,
            failures=len(failures),
            bytes=size,
            key=key,
        )
        repository.finish_selection(
            job_id,
            selection_id,
            archive_key=key,
            saved=count,
            failures=failures,
        )
