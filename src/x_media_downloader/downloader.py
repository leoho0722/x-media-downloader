"""透過共用的 ``httpx.AsyncClient`` 並行下載媒體。"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import httpx

from x_media_downloader.logger import get_logger
from x_media_downloader.models import MediaType
from x_media_downloader.storage import Storage

logger = get_logger("downloader")
"""本模組的 logger。"""

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
"""視為暫時性錯誤、值得重試的 HTTP 狀態碼。"""


class DownloadStatus(StrEnum):
    """單一檔案的下載結果。"""

    SAVED = "saved"
    """已下載並儲存。"""

    SKIPPED = "skipped"
    """檔案已存在，未重新下載。"""

    FAILED = "failed"
    """下載或儲存失敗。"""


@dataclass(frozen=True, slots=True)
class DownloadTask:
    """一個待下載的檔案。"""

    tweet_id: str
    """媒體所屬的推文 ID。"""

    author: str
    """推文作者的 screen name（已轉成可作為資料夾名稱的形式）。"""

    media_type: MediaType
    """媒體種類。"""

    url: str
    """最高畫質的下載網址。"""

    key: str
    """儲存鍵，格式為 ``{screen_name}/{tweet_id}/{類型}_{n}.{ext}``。"""

    thumbnail_url: str | None = None
    """供網頁預覽的縮圖網址。"""

    duration_ms: int | None = None
    """影片長度（毫秒）。"""


@dataclass(frozen=True, slots=True)
class DownloadResult:
    """一個下載任務的結果。"""

    task: DownloadTask
    """對應的下載任務。"""

    status: DownloadStatus
    """下載結果。"""

    location: str | None = None
    """儲存位置；只有 :attr:`DownloadStatus.SAVED` 才有值。"""

    error: str | None = None
    """失敗原因；只有 :attr:`DownloadStatus.FAILED` 才有值。"""


type ResultCallback = Callable[[DownloadResult], None]
"""每完成一個下載任務就會被呼叫的回呼函式型別。"""


class DownloadProgress(Protocol):
    """接收下載進度的對象，例如 CLI 的進度條或 Worker 的打包進度。

    :class:`MediaDownloader` 依序呼叫：一批任務開始時呼叫 :meth:`start`；
    每個檔案收到回應時與每收到一段資料後呼叫 :meth:`update`（重試時會從
    0 重新開始）；每個任務結束（成功、略過或失敗）時呼叫 :meth:`finish`。
    """

    def start(self, tasks: Sequence[DownloadTask]) -> None:
        """開始下載一批任務。"""
        ...

    def update(
        self, task: DownloadTask, downloaded: int, total: int | None
    ) -> None:
        """回報單一檔案已下載的位元組數；``total`` 不明時為 ``None``。"""
        ...

    def finish(self, result: DownloadResult) -> None:
        """單一任務結束。"""
        ...


class MediaDownloader:
    """下載媒體檔案並交給 :class:`Storage` 儲存。

    暫時性錯誤（網路錯誤、HTTP 429 與 5xx）會以指數退避重試；其他錯誤只會
    記錄在結果中而不會拋出，避免單一檔案失敗中斷其他下載。
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        storage: Storage,
        *,
        concurrency: int = 4,
        overwrite: bool = False,
        retries: int = 2,
        retry_backoff: float = 1.0,
        on_result: ResultCallback | None = None,
        progress: DownloadProgress | None = None,
    ) -> None:
        """建立下載器。

        Args:
            http: 用來下載媒體的 HTTP 客戶端。
            storage: 儲存下載檔案的位置。
            concurrency: 同時進行的下載數量上限。
            overwrite: 是否覆寫已存在的檔案。
            retries: 暫時性錯誤的最大重試次數。
            retry_backoff: 第一次重試前等待的秒數，之後每次加倍。
            on_result: 每完成一個任務就呼叫的回呼函式。
            progress: 接收下載進度的對象。

        Raises:
            ValueError: ``concurrency`` 小於 1。
        """
        if concurrency < 1:
            raise ValueError("concurrency 必須至少為 1")
        self._http = http
        self._storage = storage
        self._concurrency = concurrency
        self._overwrite = overwrite
        self._retries = retries
        self._retry_backoff = retry_backoff
        self._on_result = on_result
        self._progress = progress

    async def download_all(
        self, tasks: Iterable[DownloadTask]
    ) -> list[DownloadResult]:
        """下載所有任務，同時進行的數量不超過 ``concurrency``。

        回傳的結果順序與 ``tasks`` 相同。
        """
        tasks = list(tasks)
        if self._progress is not None:
            self._progress.start(tasks)
        semaphore = asyncio.Semaphore(self._concurrency)

        async def run(task: DownloadTask) -> DownloadResult:
            async with semaphore:
                result = await self.download(task)
            if self._progress is not None:
                self._progress.finish(result)
            if self._on_result is not None:
                self._on_result(result)
            return result

        async with asyncio.TaskGroup() as group:
            pending = [group.create_task(run(task)) for task in tasks]
        return [p.result() for p in pending]

    async def download(self, task: DownloadTask) -> DownloadResult:
        """下載單一任務，並重試暫時性錯誤。"""
        if not self._overwrite and await self._storage.exists(task.key):
            logger.debug("略過已存在的檔案", key=task.key)
            return DownloadResult(task, DownloadStatus.SKIPPED)

        attempt = 0
        while True:
            logger.debug("開始下載", key=task.key, url=task.url)
            try:
                location = await self._fetch(task)
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                retryable = status_code in RETRYABLE_STATUS_CODES
                error = f"HTTP {status_code}"
            except httpx.TransportError as exc:
                retryable = True
                error = f"{type(exc).__name__}: {exc}"
            except OSError as exc:
                retryable = False
                error = f"無法儲存檔案：{exc}"
            else:
                logger.debug("已儲存檔案", key=task.key, location=location)
                return DownloadResult(
                    task, DownloadStatus.SAVED, location=location
                )

            if not retryable or attempt >= self._retries:
                logger.error("下載失敗", key=task.key, error=error)
                return DownloadResult(task, DownloadStatus.FAILED, error=error)
            delay = self._retry_backoff * 2**attempt
            attempt += 1
            logger.warning(
                "下載失敗，稍後重試",
                key=task.key,
                error=error,
                attempt=attempt,
                wait_seconds=delay,
            )
            await asyncio.sleep(delay)

    async def _fetch(self, task: DownloadTask) -> str:
        """以串流方式下載並儲存，回傳儲存位置。"""
        async with self._http.stream("GET", task.url) as response:
            response.raise_for_status()
            if self._progress is None:
                return await self._storage.save(
                    task.key, response.aiter_bytes()
                )
            chunks = _report_progress(response, task, self._progress)
            async with aclosing(chunks):
                return await self._storage.save(task.key, chunks)


async def _report_progress(
    response: httpx.Response, task: DownloadTask, progress: DownloadProgress
) -> AsyncGenerator[bytes]:
    """轉交回應的資料，並在每段資料後回報已下載的位元組數。

    以 ``num_bytes_downloaded``（解壓縮前的位元組數）計算，與
    ``Content-Length`` 的單位一致。
    """
    total = _content_length(response)
    progress.update(task, 0, total)
    async for chunk in response.aiter_bytes():
        progress.update(task, response.num_bytes_downloaded, total)
        yield chunk


def _content_length(response: httpx.Response) -> int | None:
    """回傳回應的 ``Content-Length``；沒有或格式不正確時回傳 ``None``。"""
    try:
        length = int(response.headers["Content-Length"])
    except KeyError, ValueError:
        return None
    return length if length >= 0 else None
