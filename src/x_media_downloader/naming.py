"""產生下載媒體的儲存鍵（相對路徑）。"""

import re

UNKNOWN_AUTHOR = "unknown"
"""無法得知作者時使用的資料夾名稱。"""

_UNSAFE = re.compile(r"[^A-Za-z0-9_]")
"""screen name 以外的字元；X 的 screen name 只含英數字與底線。"""


def safe_author(author: str) -> str:
    """把 ``author`` 轉成可安全作為單一路徑片段的資料夾名稱。"""
    cleaned = _UNSAFE.sub("_", author.strip().removeprefix("@"))
    return cleaned or UNKNOWN_AUTHOR


def media_key(author: str, tweet_id: str, index: int, extension: str) -> str:
    """回傳 ``{screen_name}/{tweet_id}_{n}.{ext}``；``index`` 從 1 起算。"""
    return f"{safe_author(author)}/{tweet_id}_{index}.{extension}"
