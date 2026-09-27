"""把 Worker 打包時的下載進度寫進選取紀錄，讓網頁顯示進度條。"""

import time
from collections.abc import Callable, Sequence

from x_media_downloader.downloader import DownloadResult, DownloadTask
from x_media_downloader.logger import get_logger
from x_media_downloader.serverless.jobs import (
    SelectionProgress,
    SelectionStage,
)

logger = get_logger("worker")
"""本模組的 logger（與 Worker 相同）。"""

WRITE_INTERVAL_SECONDS = 2.0
"""兩次寫入進度之間至少間隔的秒數，避免每收到一段資料就寫一次
DynamoDB；網頁輪詢的間隔也是 2 秒起跳。"""

type ProgressWriter = Callable[[SelectionProgress], object]
"""寫入進度的函式型別。"""


class SelectionProgressReporter:
    """計算打包進度並節流寫入，實作 ``downloader.DownloadProgress``。

    百分比為（已結束的檔案數 + 下載中檔案已完成的比例）÷ 檔案總數；
    不知道大小的檔案在結束前以 0 計算。開始下載與開始打包時一定寫入，
    其餘最多每 :data:`WRITE_INTERVAL_SECONDS` 秒寫入一次，內容沒變時
    不寫。寫入失敗只記錄 log，不影響打包。
    """

    def __init__(
        self,
        write: ProgressWriter,
        *,
        interval: float = WRITE_INTERVAL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """建立進度回報。

        Args:
            write: 寫入進度的函式，例如寫進 DynamoDB 的選取紀錄。
            interval: 兩次寫入之間至少間隔的秒數。
            monotonic: 回傳單調遞增秒數的函式，測試時可替換。
        """
        self._write = write
        self._interval = interval
        self._monotonic = monotonic
        self._total = 0
        self._done = 0
        self._fractions: dict[str, float] = {}
        self._last_write: float | None = None
        self._last_progress: SelectionProgress | None = None

    def start(self, tasks: Sequence[DownloadTask]) -> None:
        """開始下載：記錄檔案總數並寫入 0%。"""
        self._total = len(tasks)
        self._done = 0
        self._fractions.clear()
        self._publish(SelectionStage.DOWNLOADING, force=True)

    def update(
        self, task: DownloadTask, downloaded: int, total: int | None
    ) -> None:
        """更新下載中檔案已完成的比例。"""
        self._fractions[task.key] = (
            min(downloaded / total, 1.0) if total else 0.0
        )
        self._publish(SelectionStage.DOWNLOADING)

    def finish(self, result: DownloadResult) -> None:
        """單一檔案結束（成功或失敗）。"""
        self._fractions.pop(result.task.key, None)
        self._done += 1
        self._publish(SelectionStage.DOWNLOADING)

    def packing(self) -> None:
        """檔案都下載完了，開始打包 zip 並上傳。"""
        self._publish(SelectionStage.PACKING, force=True)

    def _publish(self, stage: SelectionStage, *, force: bool = False) -> None:
        """依節流規則寫入目前的進度。"""
        now = self._monotonic()
        if (
            not force
            and self._last_write is not None
            and now - self._last_write < self._interval
        ):
            return
        progress = SelectionProgress(
            stage=stage,
            done=self._done,
            total=self._total,
            percent=self._percent(stage),
        )
        if progress == self._last_progress:
            return
        try:
            self._write(progress)
        except Exception as exc:
            logger.warning(
                "無法更新打包進度", error=f"{type(exc).__name__}: {exc}"
            )
        self._last_write = now
        self._last_progress = progress

    def _percent(self, stage: SelectionStage) -> int:
        """回傳整體完成的百分比；開始打包後為 100。"""
        if stage is SelectionStage.PACKING or not self._total:
            return 100
        completed = self._done + sum(self._fractions.values())
        return min(int(completed * 100 / self._total), 100)
