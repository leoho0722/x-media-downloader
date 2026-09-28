"""與 Provider 無關的領域模型。

每個 Provider 都會把各自的回應格式轉換成這些模型，讓應用程式的其他部分
不必依賴特定的 X 客戶端。
"""

from dataclasses import dataclass, field
from enum import StrEnum


class MediaType(StrEnum):
    """推文可附加的媒體種類。"""

    PHOTO = "photo"
    """照片。"""

    VIDEO = "video"
    """影片。"""

    ANIMATED_GIF = "animated_gif"
    """GIF 動畫；X 實際上以 MP4 影片提供。"""


@dataclass(frozen=True, slots=True)
class VideoVariant:
    """影片或 GIF 動畫的其中一種編碼版本。"""

    url: str
    """此版本的下載網址。"""

    content_type: str
    """MIME 類型，例如 ``video/mp4`` 或 ``application/x-mpegURL``。"""

    bitrate: int | None = None
    """位元率（bps）；HLS 播放清單沒有此值。"""


@dataclass(frozen=True, slots=True)
class Media:
    """推文附加的一個媒體項目。

    照片使用 ``url``；影片與 GIF 動畫使用 ``variants``。
    """

    key: str
    """媒體在 X 上的識別碼。"""

    type: MediaType
    """媒體種類。"""

    url: str | None = None
    """照片的網址；影片與 GIF 動畫為 ``None``。"""

    variants: tuple[VideoVariant, ...] = ()
    """影片與 GIF 動畫的所有編碼版本；照片為空。"""

    preview_url: str | None = None
    """影片與 GIF 動畫的預覽圖網址（X API 的 ``preview_image_url``）。"""

    duration_ms: int | None = None
    """影片長度（毫秒）；照片與 GIF 動畫通常為 ``None``。"""


@dataclass(frozen=True, slots=True)
class Tweet:
    """只保留下載器所需資訊的推文。"""

    id: str
    """推文 ID。"""

    author: str
    """作者的 screen name（不含 ``@``）；未知時為空字串。"""

    media: tuple[Media, ...] = ()
    """推文本身附加的媒體，依推文中的順序排列。"""

    quoted: Tweet | None = None
    """被引用的推文；沒有引用時為 ``None``。"""


@dataclass(frozen=True, slots=True)
class FetchFailure:
    """無法取得或無法處理的推文。"""

    tweet_id: str
    """推文 ID。"""

    reason: str
    """失敗原因。"""


@dataclass(slots=True)
class FetchResult:
    """Provider 回傳的推文，以及取得失敗的推文。"""

    tweets: list[Tweet] = field(default_factory=list)
    """成功取得的推文。"""

    failures: list[FetchFailure] = field(default_factory=list)
    """取得失敗的推文。"""

    def extend(self, other: FetchResult) -> None:
        """把另一個結果合併進來。"""
        self.tweets.extend(other.tweets)
        self.failures.extend(other.failures)
