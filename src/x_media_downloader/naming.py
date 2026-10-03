"""產生下載媒體的儲存鍵（檔名）。"""

import re

from x_media_downloader.models import MediaType

UNKNOWN_AUTHOR = "unknown"
"""無法得知作者時，檔名中使用的作者名稱。"""

_UNSAFE = re.compile(r"[^A-Za-z0-9_]")
"""screen name 以外的字元；X 的 screen name 只含英數字與底線。"""

MEDIA_TYPE_PREFIXES: dict[MediaType, str] = {
    MediaType.PHOTO: "image",
    MediaType.VIDEO: "video",
    MediaType.ANIMATED_GIF: "gif",
}
"""各種媒體在檔名中的類型：照片 ``image``、影片 ``video``、GIF ``gif``。"""


def safe_author(author: str) -> str:
    """把 ``author`` 轉成可安全放進檔名的作者名稱（不含路徑分隔字元）。"""
    cleaned = _UNSAFE.sub("_", author.strip().removeprefix("@"))
    return cleaned or UNKNOWN_AUTHOR


def media_key(
    author: str,
    tweet_id: str,
    index: int,
    extension: str,
    *,
    media_type: MediaType,
) -> str:
    """回傳 ``{screen_name}_{tweet_id}_{類型}_{n}.{ext}``。

    所有檔案平鋪在同一層，不分資料夾。類型依媒體種類為 ``image``、
    ``video`` 或 ``gif``（GIF 存成 mp4）；``index`` 是媒體在推文中的順序，
    從 1 起算。推文 ID 只含數字，因此不同推文的檔名不會重複，依檔名排序
    時同一則推文的檔案也會排在一起。
    """
    prefix = MEDIA_TYPE_PREFIXES[media_type]
    return f"{safe_author(author)}_{tweet_id}_{prefix}_{index}.{extension}"
