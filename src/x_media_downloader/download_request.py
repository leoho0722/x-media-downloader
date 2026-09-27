"""下載請求：``POST /api/jobs`` 的 body 與 CLI 的 ``urls.json``。

``POST /api/jobs`` 的 body 為 JSON 物件::

    {"urls": ["https://x.com/someone/status/1"], "include_quoted": false}

- ``urls``：必填，至少一個字串；每個字串是推文網址或數字 ID。
- ``include_quoted``：選填布林值，是否一併下載被引用推文的媒體，預設
  ``false``。

CLI 的 ``urls.json`` 只能包含 ``urls`` 陣列（``{"urls": [...]}``）；是否
下載被引用推文由 ``--include-quoted`` 決定。同一份 ``urls.json`` 也可以
直接當成 ``POST /api/jobs`` 的 body。

網址的格式在建立工作時才由 :mod:`tweet_url` 解析。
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

URLS_FILE_FIELDS = frozenset({"urls"})
"""CLI 的 ``urls.json`` 允許的欄位。"""


class InvalidDownloadRequestError(XMediaDownloaderError, ValueError):
    """下載請求的格式不正確。"""


@dataclass(frozen=True, slots=True)
class DownloadRequest:
    """一次下載請求（``POST /api/jobs`` 的 body）。"""

    urls: tuple[str, ...]
    """推文網址或 ID，依輸入的順序。"""

    include_quoted: bool = False
    """是否一併下載被引用推文的媒體。"""

    @classmethod
    def from_payload(cls, payload: Any) -> Self:
        """驗證 JSON 內容並建立請求；其他欄位會被忽略。

        Raises:
            InvalidDownloadRequestError: 不是物件、``urls`` 不是非空的字串
                陣列，或 ``include_quoted`` 不是布林值。
        """
        payload = _require_object(payload)
        urls = _parse_urls(payload)
        include_quoted = payload.get("include_quoted", False)
        if not isinstance(include_quoted, bool):
            raise InvalidDownloadRequestError(INVALID_INCLUDE_QUOTED_MESSAGE)
        return cls(urls=urls, include_quoted=include_quoted)


def load_urls_file(text: str | bytes) -> tuple[str, ...]:
    """解析 CLI 的 ``urls.json``，回傳其中的推文網址或 ID。

    Raises:
        InvalidDownloadRequestError: 不是 JSON 物件、``urls`` 不是非空的
            字串陣列，或含有 ``urls`` 以外的欄位。
    """
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise InvalidDownloadRequestError("必須是 JSON") from exc
    payload = _require_object(payload)
    unknown = sorted(set(payload) - URLS_FILE_FIELDS)
    if unknown:
        message = f"只能包含 urls 陣列，不支援的欄位：{'、'.join(unknown)}"
        if "include_quoted" in unknown:
            message += "（要下載被引用推文請改用 --include-quoted）"
        raise InvalidDownloadRequestError(message)
    return _parse_urls(payload)


def _require_object(payload: Any) -> Mapping[str, Any]:
    """確認內容是 JSON 物件。"""
    if not isinstance(payload, Mapping):
        raise InvalidDownloadRequestError("必須是 JSON 物件")
    return payload


def _parse_urls(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """取出 ``urls``；必須是非空的字串陣列。"""
    urls = payload.get("urls")
    if (
        not isinstance(urls, list)
        or not urls
        or not all(isinstance(url, str) for url in urls)
    ):
        raise InvalidDownloadRequestError(MISSING_URLS_MESSAGE)
    return tuple(urls)
