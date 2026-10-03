"""媒體清單：下載工作完成時存到 S3 的 JSON。

Worker 取得推文後不下載媒體，只把最高畫質的網址等資訊存成這份清單；
Gallery 從清單顯示縮圖，使用者按下下載時，Worker 再依清單下載選擇的
檔案並打包成 zip。

格式為 key-value：key 是 ``{作者}_{推文 ID}``（例如 ``alice_100``），value
是該推文的媒體陣列（依推文中的順序），每個媒體包含：

- ``file``：zip 內的檔名，例如 ``alice_100_image_1.jpg``；也是勾選時使用的識別
- ``type``：``photo``、``video`` 或 ``animated_gif``
- ``url``：最高畫質的下載網址（照片為 ``name=orig``，影片為最高位元率）
- ``thumbnail_url``：Gallery 使用的縮圖網址
- ``duration_ms``：影片長度（毫秒），照片為 ``null``
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Self

from x_media_downloader.downloader import DownloadTask
from x_media_downloader.models import MediaType


class ManifestError(ValueError):
    """媒體清單的格式不正確。"""


def tweet_key(author: str, tweet_id: str) -> str:
    """回傳推文在媒體清單中的 key：``{作者}_{推文 ID}``。"""
    return f"{author}_{tweet_id}"


def split_tweet_key(key: str) -> tuple[str, str]:
    """把 key 拆回作者與推文 ID；screen name 可能含底線，推文 ID 不會。"""
    author, separator, tweet_id = key.rpartition("_")
    if not separator or not author or not tweet_id.isdigit():
        raise ManifestError(f"無效的推文 key：{key}")
    return author, tweet_id


@dataclass(frozen=True, slots=True)
class ManifestItem:
    """媒體清單中的一個媒體。"""

    file: str
    """zip 內的檔名，例如 ``alice_100_image_1.jpg``；也是勾選時使用的識別。"""

    type: MediaType
    """媒體種類。"""

    url: str
    """最高畫質的下載網址。"""

    thumbnail_url: str | None = None
    """縮圖網址（X CDN）；沒有時網頁顯示媒體種類。"""

    duration_ms: int | None = None
    """影片長度（毫秒）。"""

    def to_payload(self) -> dict[str, Any]:
        """轉換成 JSON 使用的內容。"""
        return {
            "file": self.file,
            "type": self.type.value,
            "url": self.url,
            "thumbnail_url": self.thumbnail_url,
            "duration_ms": self.duration_ms,
        }

    @classmethod
    def from_payload(cls, data: Any) -> Self:
        """從 JSON 內容建立媒體。

        Raises:
            ManifestError: 缺少欄位或欄位型別不正確。
        """
        if not isinstance(data, Mapping):
            raise ManifestError("媒體必須是物件")
        try:
            file, url = data["file"], data["url"]
            media_type = MediaType(data["type"])
        except (KeyError, ValueError) as exc:
            raise ManifestError(f"媒體缺少必要欄位：{exc}") from exc
        thumbnail = data.get("thumbnail_url")
        duration = data.get("duration_ms")
        if (
            not isinstance(file, str)
            or not isinstance(url, str)
            or not (thumbnail is None or isinstance(thumbnail, str))
            or not (duration is None or isinstance(duration, int))
        ):
            raise ManifestError(f"媒體的欄位型別不正確：{file}")
        return cls(file, media_type, url, thumbnail, duration)


@dataclass(frozen=True, slots=True)
class Manifest:
    """一個下載工作的媒體清單。"""

    tweets: Mapping[str, tuple[ManifestItem, ...]]
    """推文 key（``{作者}_{推文 ID}``）對應的媒體，依推文順序排列。"""

    @classmethod
    def from_tasks(cls, tasks: Iterable[DownloadTask]) -> Self:
        """由下載任務建立清單；同一則推文的媒體放在同一個 key 底下。"""
        tweets: dict[str, list[ManifestItem]] = {}
        for task in tasks:
            key = tweet_key(task.author, task.tweet_id)
            tweets.setdefault(key, []).append(
                ManifestItem(
                    file=task.key,
                    type=task.media_type,
                    url=task.url,
                    thumbnail_url=task.thumbnail_url,
                    duration_ms=task.duration_ms,
                )
            )
        return cls({key: tuple(items) for key, items in tweets.items()})

    @classmethod
    def from_json(cls, text: str | bytes) -> Self:
        """解析 JSON。

        Raises:
            ManifestError: 不是有效的媒體清單。
        """
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ManifestError("媒體清單不是有效的 JSON") from exc
        if not isinstance(data, dict):
            raise ManifestError("媒體清單必須是物件")
        tweets: dict[str, tuple[ManifestItem, ...]] = {}
        for key, items in data.items():
            split_tweet_key(key)
            if not isinstance(items, list):
                raise ManifestError(f"推文 {key} 的媒體必須是陣列")
            tweets[key] = tuple(ManifestItem.from_payload(i) for i in items)
        return cls(tweets)

    def to_payload(self) -> dict[str, list[dict[str, Any]]]:
        """轉換成 JSON 使用的內容（也是 API 回應的 ``media``）。"""
        return {
            key: [item.to_payload() for item in items]
            for key, items in self.tweets.items()
        }

    def to_json(self) -> str:
        """轉換成 JSON 字串（中文不跳脫）。"""
        return json.dumps(self.to_payload(), ensure_ascii=False, indent=2)

    @property
    def files(self) -> list[str]:
        """所有媒體的 zip 內檔名，依清單順序排列。"""
        return [item.file for items in self.tweets.values() for item in items]

    def __len__(self) -> int:
        """媒體數量。"""
        return sum(len(items) for items in self.tweets.values())

    def tasks(self, files: Sequence[str]) -> list[DownloadTask]:
        """回傳指定檔案的下載任務，依清單順序排列；不存在的檔案會略過。"""
        wanted = set(files)
        tasks: list[DownloadTask] = []
        for key, items in self.tweets.items():
            author, tweet_id = split_tweet_key(key)
            tasks.extend(
                DownloadTask(
                    tweet_id=tweet_id,
                    author=author,
                    media_type=item.type,
                    url=item.url,
                    key=item.file,
                    thumbnail_url=item.thumbnail_url,
                    duration_ms=item.duration_ms,
                )
                for item in items
                if item.file in wanted
            )
        return tasks
