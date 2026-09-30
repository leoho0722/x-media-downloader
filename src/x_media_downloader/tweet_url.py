"""把使用者輸入（推文網址或 ID）解析成推文 ID。

網頁的 ``web/url-list.js``（``parseTweetId``）以相同規則先行檢查，修改時
兩邊要一起改。
"""

import re
from collections.abc import Iterable
from itertools import pairwise
from urllib.parse import urlsplit

from x_media_downloader.errors import InvalidTweetReferenceError

_TWEET_ID = re.compile(r"\d{1,20}")
"""推文 ID 的格式：1 到 20 位數字（64 位元整數）。"""

_X_HOSTS = ("x.com", "twitter.com")
"""可接受的網域；其子網域（如 ``www``、``mobile``）也可接受。"""

_STATUS_SEGMENTS = ("status", "statuses")
"""網址路徑中緊接在推文 ID 之前的片段。"""


def _is_x_host(host: str) -> bool:
    """判斷 ``host`` 是否為 X 的網域或其子網域。"""
    return any(host == h or host.endswith(f".{h}") for h in _X_HOSTS)


def parse_tweet_id(value: str) -> str:
    """回傳網址或數字 ID 所指的推文 ID。

    可接受的格式包含 ``https://x.com/<user>/status/<id>``、
    ``https://twitter.com/<user>/status/<id>/photo/1``、
    ``https://x.com/i/web/status/<id>`` 與 ``<id>``。

    Raises:
        InvalidTweetReferenceError: 輸入不是可辨識的推文網址或 ID。
    """
    text = value.strip()
    if _TWEET_ID.fullmatch(text):
        return text

    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not _is_x_host(host):
        raise InvalidTweetReferenceError(value)

    segments = [s for s in parts.path.split("/") if s]
    for current, following in pairwise(segments):
        if current in _STATUS_SEGMENTS and _TWEET_ID.fullmatch(following):
            return following
    raise InvalidTweetReferenceError(value)


def parse_tweet_ids(values: Iterable[str]) -> list[str]:
    """解析多個輸入，去除重複並保留原始順序。

    Raises:
        InvalidTweetReferenceError: 列出所有無效的輸入。
    """
    ids: dict[str, None] = {}
    invalid: list[str] = []
    for value in values:
        try:
            ids[parse_tweet_id(value)] = None
        except InvalidTweetReferenceError:
            invalid.append(value)
    if invalid:
        raise InvalidTweetReferenceError(*invalid)
    return list(ids)
