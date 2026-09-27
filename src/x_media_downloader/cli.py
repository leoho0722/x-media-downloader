"""命令列介面。"""

import asyncio
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape

from x_media_downloader import __version__
from x_media_downloader.config import Settings
from x_media_downloader.downloader import DownloadResult, DownloadStatus
from x_media_downloader.errors import (
    ConfigurationError,
    InvalidTweetReferenceError,
    ProviderError,
)
from x_media_downloader.service import DownloadReport, run_download
from x_media_downloader.storage import LocalStorage
from x_media_downloader.tweet_url import parse_tweet_ids

EXIT_FAILURE = 1
"""有推文或檔案下載失敗時的結束代碼。"""

EXIT_USAGE = 2
"""參數或設定錯誤時的結束代碼（與 Typer 的用法錯誤一致）。"""

app = typer.Typer(
    help="Download the highest-quality photos and videos from X posts.",
    no_args_is_help=True,
)
"""``xmd`` 指令的 Typer 應用程式。"""

console = Console(highlight=False, soft_wrap=True)
"""輸出一般訊息的 console（stdout）；不自動換行，方便複製路徑。"""

error_console = Console(stderr=True, highlight=False, soft_wrap=True)
"""輸出錯誤訊息的 console（stderr）。"""

_STATUS_LABELS = {
    DownloadStatus.SAVED: "[green]saved  [/]",
    DownloadStatus.SKIPPED: "[yellow]skipped[/]",
    DownloadStatus.FAILED: "[red]failed [/]",
}
"""各種下載結果在輸出中的標籤（Rich markup）。"""


def _show_version(value: bool) -> None:
    """``--version`` 的回呼：顯示版本後結束。"""
    if value:
        console.print(f"xmd {__version__}")
        raise typer.Exit


@app.callback(
    help="Download the highest-quality photos and videos from X posts."
)
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_show_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """``xmd`` 的共用選項；說明文字由 ``help`` 參數提供。"""


@app.command(help="Download the photos and videos of one or more tweets.")
def download(
    urls: Annotated[
        list[str],
        typer.Argument(help="Tweet URLs or IDs.", show_default=False),
    ],
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            file_okay=False,
            help="Output directory (default: XMD_OUTPUT_DIR or downloads).",
            show_default=False,
        ),
    ] = None,
    include_quoted: Annotated[
        bool,
        typer.Option(
            "--include-quoted",
            help="Also download media of quoted tweets.",
        ),
    ] = False,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Replace files that already exist."),
    ] = False,
    concurrency: Annotated[
        int | None,
        typer.Option(
            "--concurrency",
            "-c",
            min=1,
            max=32,
            help="Parallel downloads (default: XMD_CONCURRENCY or 4).",
            show_default=False,
        ),
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option(
            "--env-file",
            exists=True,
            dir_okay=False,
            help="Read settings from this file instead of ./.env.",
        ),
    ] = None,
) -> None:
    """下載一或多則推文的照片與影片；說明文字由 ``help`` 參數提供。"""
    try:
        tweet_ids = parse_tweet_ids(urls)
    except InvalidTweetReferenceError as exc:
        raise typer.BadParameter(str(exc), param_hint="URLS") from exc

    settings = _load_settings(
        env_file, output_dir=output_dir, concurrency=concurrency
    )
    console.print(
        f"Downloading {len(tweet_ids)} tweet(s) into "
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
            )
        )
    except ConfigurationError as exc:
        _fail(str(exc), EXIT_USAGE)
    except ProviderError as exc:
        _fail(str(exc), EXIT_FAILURE)

    _print_summary(report)
    if report.has_failures:
        raise typer.Exit(EXIT_FAILURE)


def _load_settings(env_file: Path | None, **overrides: Any) -> Settings:
    """載入設定；值為 ``None`` 的 CLI 選項不會覆寫環境變數。"""
    values = {k: v for k, v in overrides.items() if v is not None}
    try:
        if env_file is None:
            return Settings(**values)
        return Settings(_env_file=env_file, **values)  # type: ignore[call-arg]
    except ValidationError as exc:
        _fail(f"Invalid settings:\n{exc}", EXIT_USAGE)


def _fail(message: str, code: int) -> NoReturn:
    """在 stderr 顯示錯誤訊息並以 ``code`` 結束。"""
    error_console.print(f"[red]Error:[/] {escape(message)}")
    raise typer.Exit(code)


def _print_result(result: DownloadResult) -> None:
    """顯示單一下載任務的結果。"""
    line = f"{_STATUS_LABELS[result.status]} {escape(result.task.key)}"
    if result.status is DownloadStatus.SKIPPED:
        line += " (already exists)"
    elif result.error:
        line += f": {escape(result.error)}"
    console.print(line)


def _print_summary(report: DownloadReport) -> None:
    """顯示失敗的推文、沒有媒體的推文與統計數字。"""
    for failure in report.failures:
        console.print(
            f"[red]failed [/] tweet {failure.tweet_id}: "
            f"{escape(failure.reason)}"
        )
    for tweet_id in report.tweets_without_media:
        console.print(f"[yellow]no media[/] tweet {tweet_id}")

    saved = report.count(DownloadStatus.SAVED)
    skipped = report.count(DownloadStatus.SKIPPED)
    failed = report.count(DownloadStatus.FAILED) + len(report.failures)
    console.print(
        f"\nDone: {saved} saved, {skipped} skipped, {failed} failed."
    )
