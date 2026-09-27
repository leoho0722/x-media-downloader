"""產生下載媒體的儲存鍵（相對路徑）。"""

import re

from x_media_downloader.models import MediaType

UNKNOWN_AUTHOR = "unknown"
"""無法得知作者時使用的資料夾名稱。"""

_UNSAFE = re.compile(r"[^A-Za-z0-9_]")
"""screen name 以外的字元；X 的 screen name 只含英數字與底線。"""

MEDIA_TYPE_PREFIXES: dict[MediaType, str] = {
    MediaType.PHOTO: "image",
    MediaType.VIDEO: "video",
    MediaType.ANIMATED_GIF: "gif",
}
"""各種媒體在檔名中的前綴：照片 ``image``、影片 ``video``、GIF ``gif``。"""


def safe_author(author: str) -> str:
    """把 ``author`` 轉成可安全作為單一路徑片段的資料夾名稱。"""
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
    """回傳 ``{screen_name}/{tweet_id}/{類型}_{n}.{ext}``。

    類型依媒體種類為 ``image``、``video`` 或 ``gif``（GIF 存成 mp4）；
    ``index`` 是媒體在推文中的順序，從 1 起算，因此同一則推文的檔名不會
    重複，排序也與推文一致。
    """
    prefix = MEDIA_TYPE_PREFIXES[media_type]
    return f"{safe_author(author)}/{tweet_id}/{prefix}_{index}.{extension}"
