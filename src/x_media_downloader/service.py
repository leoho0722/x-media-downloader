"""使用案例：下載一組推文的媒體。

本模組與使用者介面無關，因此 CLI 與未來的前端（例如 AWS Lambda
handler）可以共用同一套流程。
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import httpx

from x_media_downloader import __version__
from x_media_downloader.config import Settings
from x_media_downloader.downloader import (
    DownloadResult,
    DownloadStatus,
    DownloadTask,
    MediaDownloader,
    ResultCallback,
)
from x_media_downloader.errors import MediaResolutionError
from x_media_downloader.logger import get_logger
from x_media_downloader.models import FetchFailure, Tweet
from x_media_downloader.naming import media_key
from x_media_downloader.providers.base import TweetProvider
from x_media_downloader.providers.factory import create_provider
from x_media_downloader.quality import resolve_media, thumbnail_url
from x_media_downloader.storage import Storage

USER_AGENT = f"x-media-downloader/{__version__}"
"""HTTP 請求使用的 User-Agent。"""

logger = get_logger("service")
"""本模組的 logger。"""


@dataclass(slots=True)
class DownloadPlan:
    """從取得的推文推導出的下載清單。"""

    tasks: list[DownloadTask] = field(default_factory=list)
    """待下載的檔案。"""

    failures: list[FetchFailure] = field(default_factory=list)
    """無法推導出下載網址的媒體。"""

    tweets_without_media: list[str] = field(default_factory=list)
    """沒有任何可下載媒體的推文 ID。"""


@dataclass(slots=True)
class DownloadReport:
    """一次下載的執行結果。"""

    results: list[DownloadResult] = field(default_factory=list)
    """每個下載任務的結果。"""

    failures: list[FetchFailure] = field(default_factory=list)
    """取得失敗的推文，以及無法下載的媒體。"""

    tweets_without_media: list[str] = field(default_factory=list)
    """沒有任何可下載媒體的推文 ID。"""

    def count(self, status: DownloadStatus) -> int:
        """回傳結果為 ``status`` 的下載任務數量。"""
        return sum(1 for r in self.results if r.status is status)

    @property
    def has_failures(self) -> bool:
        """是否有任何推文或檔案失敗。"""
        return bool(self.failures) or self.count(DownloadStatus.FAILED) > 0


def plan_downloads(
    tweets: Iterable[Tweet], *, include_quoted: bool = False
) -> DownloadPlan:
    """把推文轉換成下載任務，每個媒體一個任務。

    只有在 ``include_quoted`` 為真時才會包含被引用推文的媒體，並以
    被引用推文的作者與 ID 命名。
    """
    plan = DownloadPlan()
    seen: set[str] = set()
    for tweet in tweets:
        sources = [tweet]
        if include_quoted and tweet.quoted is not None:
            sources.append(tweet.quoted)
        if not any(source.media for source in sources):
            plan.tweets_without_media.append(tweet.id)
            continue
        for source in sources:
            for index, media in enumerate(source.media, start=1):
                try:
                    target = resolve_media(media)
                except MediaResolutionError as exc:
                    plan.failures.append(
                        FetchFailure(source.id, f"第 {index} 個媒體：{exc}")
                    )
                    continue
                key = media_key(
                    source.author, source.id, index, target.extension
                )
                # 同一個媒體可能同時來自原推文與引用它的推文。
                if key in seen:
                    continue
                seen.add(key)
                plan.tasks.append(
                    DownloadTask(
                        tweet_id=source.id,
                        media_type=media.type,
                        url=target.url,
                        key=key,
                        thumbnail_url=thumbnail_url(media),
                        duration_ms=media.duration_ms,
                    )
                )
    return plan


async def download_tweets(
    tweet_ids: Sequence[str],
    *,
    provider: TweetProvider,
    downloader: MediaDownloader,
    include_quoted: bool = False,
) -> DownloadReport:
    """取得推文並下載其所有媒體。"""
    logger.info(
        "開始下載推文媒體",
        tweets=len(tweet_ids),
        include_quoted=include_quoted,
    )
    fetched = await provider.get_tweets(tweet_ids)
    for failure in fetched.failures:
        logger.warning(
            "無法取得推文", tweet_id=failure.tweet_id, reason=failure.reason
        )
    plan = plan_downloads(fetched.tweets, include_quoted=include_quoted)
    for failure in plan.failures:
        logger.warning(
            "媒體沒有可下載的版本",
            tweet_id=failure.tweet_id,
            reason=failure.reason,
        )
    for tweet_id in plan.tweets_without_media:
        logger.info("推文沒有媒體", tweet_id=tweet_id)

    results = await downloader.download_all(plan.tasks)
    report = DownloadReport(
        results=results,
        failures=[*fetched.failures, *plan.failures],
        tweets_without_media=plan.tweets_without_media,
    )
    logger.info(
        "下載完成",
        saved=report.count(DownloadStatus.SAVED),
        skipped=report.count(DownloadStatus.SKIPPED),
        failed=report.count(DownloadStatus.FAILED),
        unavailable=len(report.failures),
    )
    return report


async def run_download(
    settings: Settings,
    tweet_ids: Sequence[str],
    *,
    storage: Storage,
    include_quoted: bool = False,
    overwrite: bool = False,
    on_result: ResultCallback | None = None,
) -> DownloadReport:
    """組裝 HTTP 客戶端、Provider 與下載器，然後執行下載。

    Raises:
        ConfigurationError: 設定不完整。
        ProviderError: Provider 發生影響整批請求的錯誤。
    """
    async with (
        httpx.AsyncClient(
            timeout=settings.timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as http,
        create_provider(settings, http) as provider,
    ):
        downloader = MediaDownloader(
            http,
            storage,
            concurrency=settings.concurrency,
            overwrite=overwrite,
            retries=settings.retries,
            on_result=on_result,
        )
        return await download_tweets(
            tweet_ids,
            provider=provider,
            downloader=downloader,
            include_quoted=include_quoted,
        )
