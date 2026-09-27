"""命令列介面。"""

import asyncio
from contextlib import nullcontext
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape

from x_media_downloader import __version__
from x_media_downloader.config import AppEnv, Settings
from x_media_downloader.download_request import (
    InvalidDownloadRequestError,
    load_urls_file,
)
from x_media_downloader.downloader import DownloadResult, DownloadStatus
from x_media_downloader.errors import (
    ConfigurationError,
    InvalidTweetReferenceError,
    ProviderError,
)
from x_media_downloader.logger import LogLevel, configure_logging
from x_media_downloader.progress import DownloadProgressBar
from x_media_downloader.service import DownloadReport, run_download
from x_media_downloader.storage import LocalStorage
from x_media_downloader.tweet_url import parse_tweet_ids

EXIT_FAILURE = 1
"""有推文或檔案下載失敗時的結束代碼。"""

EXIT_USAGE = 2
"""參數或設定錯誤時的結束代碼（與 Typer 的用法錯誤一致）。"""

app = typer.Typer(
    help="下載 X 貼文中最高畫質的照片與影片。",
    no_args_is_help=True,
)
"""``xmd`` 指令的 Typer 應用程式。"""

console = Console(highlight=False, soft_wrap=True)
"""輸出一般訊息的 console（stdout）；不自動換行，方便複製路徑。"""

error_console = Console(stderr=True, highlight=False, soft_wrap=True)
"""輸出錯誤訊息的 console（stderr）。"""

_STATUS_LABELS = {
    DownloadStatus.SAVED: "[green]已儲存[/]",
    DownloadStatus.SKIPPED: "[yellow]已略過[/]",
    DownloadStatus.FAILED: "[red]失敗  [/]",
}
"""各種下載結果在輸出中的標籤（Rich markup）。"""


def _show_version(value: bool) -> None:
    """``--version`` 的回呼：顯示版本後結束。"""
    if value:
        console.print(f"xmd {__version__}")
        raise typer.Exit


@app.callback(help="下載 X 貼文中最高畫質的照片與影片。")
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_show_version,
            is_eager=True,
            help="顯示版本後結束。",
        ),
    ] = False,
) -> None:
    """``xmd`` 的共用選項；說明文字由 ``help`` 參數提供。"""


@app.command(help="下載一或多則推文的照片與影片。")
def download(
    urls: Annotated[
        list[str] | None,
        typer.Argument(
            help="推文網址或 ID；可以與 --input 一起使用。",
            show_default=False,
        ),
    ] = None,
    input_file: Annotated[
        Path | None,
        typer.Option(
            "--input",
            "-i",
            exists=True,
            dir_okay=False,
            help=(
                '從 JSON 檔讀取推文網址，格式為 {"urls": [...]}；'
                "同一份檔案也可以當成 POST /api/jobs 的 body。"
            ),
            show_default=False,
        ),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            file_okay=False,
            help="輸出目錄。預設為 XMD_OUTPUT_DIR 或 downloads。",
            show_default=False,
        ),
    ] = None,
    include_quoted: Annotated[
        bool,
        typer.Option(
            "--include-quoted",
            help="一併下載被引用推文的媒體。",
        ),
    ] = False,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="覆寫已存在的檔案。"),
    ] = False,
    concurrency: Annotated[
        int | None,
        typer.Option(
            "--concurrency",
            "-c",
            min=1,
            max=32,
            help="同時下載數量。預設為 XMD_CONCURRENCY 或 4。",
            show_default=False,
        ),
    ] = None,
    env: Annotated[
        AppEnv | None,
        typer.Option(
            "--env",
            "-e",
            case_sensitive=False,
            help="使用哪一組 X API 憑證。預設為 XMD_ENV 或 dev。",
            show_default=False,
        ),
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option(
            "--env-file",
            exists=True,
            dir_okay=False,
            help="改從此檔案讀取設定，取代 ./.env。",
        ),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            "-v",
            help="log 加上除錯訊息（每個請求與檔案的細節）。",
        ),
    ] = False,
    no_progress: Annotated[
        bool,
        typer.Option(
            "--no-progress",
            help="不顯示進度條；輸出不是 terminal 時會自動關閉。",
        ),
    ] = False,
) -> None:
    """下載一或多則推文的照片與影片；說明文字由 ``help`` 參數提供。"""
    values = list(urls or [])
    if input_file is not None:
        values = [*_read_urls_file(input_file), *values]
    if not values:
        raise typer.BadParameter(
            "請提供推文網址，或以 --input 指定 urls.json", param_hint="URLS"
        )
    try:
        tweet_ids = parse_tweet_ids(values)
    except InvalidTweetReferenceError as exc:
        raise typer.BadParameter(str(exc), param_hint="URLS") from exc

    settings = _load_settings(
        env_file, output_dir=output_dir, concurrency=concurrency, env=env
    )
    progress_bar = (
        nullcontext()
        if no_progress or not _is_interactive()
        else DownloadProgressBar(error_console)
    )
    with progress_bar as progress:
        # 進度條開始顯示後才設定 log，log 才會印在進度條上方而不會打亂它。
        configure_logging(
            LogLevel.DEBUG if verbose else settings.log_level,
            settings.log_format,
        )
        console.print(
            f"正在下載 {len(tweet_ids)} 則推文到 "
            f"[bold]{escape(str(settings.output_dir))}[/]"
        )
        try:
            report = asyncio.run(
                run_download(
                    settings,
                    tweet_ids,
                    storage=LocalStorage(settings.output_dir),
                    include_quoted=include_quoted,
                    overwrite=overwrite,
                    on_result=_print_result,
                    progress=progress,
                )
            )
        except ConfigurationError as exc:
            _fail(str(exc), EXIT_USAGE)
        except ProviderError as exc:
            _fail(str(exc), EXIT_FAILURE)

    _print_summary(report)
    if report.has_failures:
        raise typer.Exit(EXIT_FAILURE)


def _read_urls_file(path: Path) -> tuple[str, ...]:
    """讀取 ``--input`` 的 ``urls.json``（只包含 ``urls`` 陣列）。"""
    try:
        return load_urls_file(path.read_bytes())
    except (OSError, InvalidDownloadRequestError) as exc:
        raise typer.BadParameter(
            f"{path} 的內容不正確：{exc}", param_hint="--input"
        ) from exc


def _is_interactive() -> bool:
    """回傳 stdout 與 stderr 是否都是可以繪製進度條的 terminal。

    其中一個被導向檔案或 pipe 時不顯示進度條，以免控制字元混進輸出，
    也避免原本要寫到檔案的內容被印到畫面上。
    """
    return (
        console.is_terminal
        and error_console.is_terminal
        and not error_console.is_dumb_terminal
    )


def _load_settings(env_file: Path | None, **overrides: Any) -> Settings:
    """載入設定；值為 ``None`` 的 CLI 選項不會覆寫環境變數。"""
    values = {k: v for k, v in overrides.items() if v is not None}
    try:
        if env_file is None:
            return Settings(**values)
        return Settings(_env_file=env_file, **values)  # type: ignore[call-arg]
    except ValidationError as exc:
        _fail(f"設定值不正確：\n{exc}", EXIT_USAGE)


def _fail(message: str, code: int) -> NoReturn:
    """在 stderr 顯示錯誤訊息並以 ``code`` 結束。"""
    error_console.print(f"[red]錯誤：[/]{escape(message)}")
    raise typer.Exit(code)


def _print_result(result: DownloadResult) -> None:
    """顯示單一下載任務的結果。"""
    line = f"{_STATUS_LABELS[result.status]} {escape(result.task.key)}"
    if result.status is DownloadStatus.SKIPPED:
        line += "（檔案已存在）"
    elif result.error:
        line += f"：{escape(result.error)}"
    console.print(line)


def _print_summary(report: DownloadReport) -> None:
    """顯示失敗的推文、沒有媒體的推文與統計數字。"""
    for failure in report.failures:
        console.print(
            f"[red]失敗  [/] 推文 {failure.tweet_id}：{escape(failure.reason)}"
        )
    for tweet_id in report.tweets_without_media:
        console.print(f"[yellow]無媒體[/] 推文 {tweet_id}")

    saved = report.count(DownloadStatus.SAVED)
    skipped = report.count(DownloadStatus.SKIPPED)
    failed = report.count(DownloadStatus.FAILED) + len(report.failures)
    console.print(f"\n完成：已儲存 {saved}、已略過 {skipped}、失敗 {failed}。")
