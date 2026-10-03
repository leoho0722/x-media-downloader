"""CLI 的下載進度條：一條總進度，加上正在下載的檔案。"""

from collections.abc import Sequence
from types import TracebackType
from typing import Self

from rich.console import Console, RenderableType
from rich.progress import (
    BarColumn,
    DownloadColumn,
    MofNCompleteColumn,
    Progress,
    ProgressColumn,
    Task,
    TaskID,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Column
from rich.text import Text

from x_media_downloader.downloader import DownloadResult, DownloadTask

OVERALL_LABEL = "總進度"
"""總進度那一列的名稱。"""

MAX_LABEL_LENGTH = 32
"""檔案名稱欄最多顯示的字元數；超過時省略開頭（作者），保留推文 ID 與類型。"""


class _RowColumn(ProgressColumn):
    """總進度與單一檔案顯示不同內容的欄位；沒有指定的一方留白。"""

    def __init__(
        self,
        *,
        overall: ProgressColumn | None = None,
        file: ProgressColumn | None = None,
    ) -> None:
        """建立欄位。

        Args:
            overall: 總進度那一列使用的欄位。
            file: 單一檔案那幾列使用的欄位。
        """
        super().__init__(table_column=Column(no_wrap=True))
        self._overall = overall
        self._file = file

    def render(self, task: Task) -> RenderableType:
        """依這一列是總進度或單一檔案，交給對應的欄位繪製。"""
        column = self._file if task.fields.get("file") else self._overall
        return column.render(task) if column is not None else Text()


class DownloadProgressBar:
    """以 Rich 顯示下載進度，實作 ``downloader.DownloadProgress``。

    上方一條總進度，顯示已完成的檔案數與百分比；取得推文期間還不知道
    檔案數，以動畫表示進行中。下方列出正在下載的檔案，各自顯示百分比、
    大小、速度與剩餘時間，下載結束後移除。

    以 ``with`` 使用：進入時開始顯示，離開時清除進度條。顯示期間
    stdout 與 stderr 的輸出會印在進度條上方。
    """

    def __init__(self, console: Console) -> None:
        """建立進度條。

        Args:
            console: 繪製進度條的 console。
        """
        self._progress = Progress(
            TextColumn(
                "{task.description}",
                markup=False,
                table_column=Column(no_wrap=True),
            ),
            BarColumn(bar_width=None),
            TaskProgressColumn(table_column=Column(no_wrap=True)),
            _RowColumn(overall=MofNCompleteColumn(), file=DownloadColumn()),
            _RowColumn(file=TransferSpeedColumn()),
            _RowColumn(file=TimeRemainingColumn()),
            console=console,
            transient=True,
            expand=True,
        )
        self._overall = self._progress.add_task(OVERALL_LABEL, total=None)
        self._rows: dict[str, TaskID] = {}

    def __enter__(self) -> Self:
        """開始顯示進度條。"""
        self._progress.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """停止並清除進度條。"""
        self._progress.stop()

    def start(self, tasks: Sequence[DownloadTask]) -> None:
        """知道要下載的檔案數後，總進度改為以檔案數計算。"""
        if tasks:
            self._progress.update(self._overall, total=len(tasks))
        else:
            self._progress.update(self._overall, visible=False)

    def update(
        self, task: DownloadTask, downloaded: int, total: int | None
    ) -> None:
        """更新單一檔案的進度；第一次回報時新增一列，重試時從 0 開始。"""
        row = self._rows.get(task.key)
        if row is None:
            self._rows[task.key] = self._progress.add_task(
                _label(task.key), total=total, file=True
            )
        elif downloaded == 0:
            self._progress.reset(row, total=total)
        else:
            self._progress.update(row, completed=downloaded, total=total)

    def finish(self, result: DownloadResult) -> None:
        """單一任務結束：移除該檔案的進度列，總進度加一。"""
        row = self._rows.pop(result.task.key, None)
        if row is not None:
            self._progress.remove_task(row)
        self._progress.advance(self._overall)


def _label(key: str) -> str:
    """回傳檔案在進度條上的名稱；太長時省略開頭。"""
    if len(key) <= MAX_LABEL_LENGTH:
        return key
    return f"…{key[-(MAX_LABEL_LENGTH - 1) :]}"
