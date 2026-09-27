"""下載請求：CLI 的 ``urls.json`` 與 ``POST /api/jobs`` 的 body 共用的格式。

格式為 JSON 物件::

    {"urls": ["https://x.com/someone/status/1"], "include_quoted": false}

- ``urls``：必填，至少一個字串；每個字串是推文網址或數字 ID。
- ``include_quoted``：選填布林值，是否一併下載被引用推文的媒體，預設
  ``false``。

其他欄位會被忽略。網址的格式在建立工作時才由 :mod:`tweet_url` 解析。
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Self

from x_media_downloader.errors import XMediaDownloaderError

MISSING_URLS_MESSAGE = "請提供至少一個推文網址（urls）"
"""``urls`` 缺少、為空或不是字串陣列時的訊息。"""

INVALID_INCLUDE_QUOTED_MESSAGE = "include_quoted 必須是布林值"
"""``include_quoted`` 不是布林值時的訊息。"""


class InvalidDownloadRequestError(XMediaDownloaderError, ValueError):
    """下載請求的格式不正確。"""


@dataclass(frozen=True, slots=True)
class DownloadRequest:
    """一次下載請求。"""

    urls: tuple[str, ...]
    """推文網址或 ID，依輸入的順序。"""

    include_quoted: bool = False
    """是否一併下載被引用推文的媒體。"""

    @classmethod
    def from_payload(cls, payload: Any) -> Self:
        """驗證 JSON 內容並建立請求。

        Raises:
            InvalidDownloadRequestError: 不是物件、``urls`` 不是非空的字串
                陣列，或 ``include_quoted`` 不是布林值。
        """
        if not isinstance(payload, Mapping):
            raise InvalidDownloadRequestError("請求內容必須是 JSON 物件")
        urls = payload.get("urls")
        if (
            not isinstance(urls, list)
            or not urls
            or not all(isinstance(url, str) for url in urls)
        ):
            raise InvalidDownloadRequestError(MISSING_URLS_MESSAGE)
        include_quoted = payload.get("include_quoted", False)
        if not isinstance(include_quoted, bool):
            raise InvalidDownloadRequestError(INVALID_INCLUDE_QUOTED_MESSAGE)
        return cls(urls=tuple(urls), include_quoted=include_quoted)

    @classmethod
    def from_json(cls, text: str | bytes) -> Self:
        """解析 JSON 文字並建立請求。

        Raises:
            InvalidDownloadRequestError: 不是有效的 JSON，或內容格式不正確。
        """
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise InvalidDownloadRequestError("請求內容必須是 JSON") from exc
        return cls.from_payload(payload)
