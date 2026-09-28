"""所有 X 客戶端 Provider 都要實作的介面。"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from types import TracebackType
from typing import Self

from x_media_downloader.models import FetchResult


class TweetProvider(ABC):
    """從 X 取得推文及其媒體。

    Provider 是非同步 context manager：:meth:`open` 負責準備客戶端，
    :meth:`aclose` 負責釋放資源。

    個別推文的問題（已刪除、受保護等）透過 :attr:`FetchResult.failures`
    回報；只有會影響所有請求的問題（例如認證失敗）才拋出
    :class:`~x_media_downloader.errors.ProviderError`。
    """

    async def __aenter__(self) -> Self:
        """開啟 Provider 並回傳自己。"""
        await self.open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """關閉 Provider。"""
        await self.aclose()

    # 可選的掛勾：不需要初始化或清理的 Provider 直接沿用空實作。
    async def open(self) -> None:  # noqa: B027
        """準備 Provider 以供使用。"""

    async def aclose(self) -> None:  # noqa: B027
        """釋放 Provider 持有的資源。"""

    @abstractmethod
    async def get_tweets(self, tweet_ids: Sequence[str]) -> FetchResult:
        """取得指定的推文，包含其引用的推文。"""
