"""以 X 官方 API v2（App-only Bearer Token）實作的 Provider。"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from itertools import batched
from typing import Any

import httpx

from x_media_downloader.errors import (
    AuthenticationError,
    ProviderError,
    RateLimitError,
)
from x_media_downloader.logger import get_logger
from x_media_downloader.models import (
    FetchFailure,
    FetchResult,
    Media,
    MediaType,
    Tweet,
    VideoVariant,
)
from x_media_downloader.providers.base import TweetProvider

logger = get_logger("x_api")
"""本模組的 logger。"""

type JSON = dict[str, Any]
"""X API 回應中的 JSON 物件型別。"""

DEFAULT_BASE_URL = "https://api.x.com/2"
"""X API v2 的預設 base URL。"""

MAX_IDS_PER_REQUEST = 100
"""``GET /2/tweets`` 單次請求最多可帶的推文 ID 數量。"""

_QUERY_PARAMS = {
    "tweet.fields": "attachments,author_id,referenced_tweets",
    "expansions": ",".join(
        (
            "author_id",
            "attachments.media_keys",
            "referenced_tweets.id",
            "referenced_tweets.id.author_id",
            "referenced_tweets.id.attachments.media_keys",
        )
    ),
    "media.fields": (
        "media_key,type,url,variants,preview_image_url,duration_ms"
    ),
    "user.fields": "username",
}
"""查詢推文時固定帶入的欄位與 expansions。

一次請求就能取得推文、作者、媒體，以及被引用推文的作者與媒體。
"""


class XApiProvider(TweetProvider):
    """透過 ``GET /2/tweets`` 查詢推文。

    ``httpx.AsyncClient`` 可以與媒體下載器共用：Bearer Token 是在每個請求
    上個別帶入，而不是設定在客戶端上，因此不會外洩給媒體 CDN。
    """

    def __init__(
        self,
        bearer_token: str,
        *,
        http: httpx.AsyncClient | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        credential_source: str = "XMD_X_API_BEARER_TOKEN",
    ) -> None:
        """建立 Provider。

        Args:
            bearer_token: X API 的 App-only Bearer Token。
            http: 共用的 HTTP 客戶端；未提供時會自行建立並負責關閉。
            base_url: X API v2 的 base URL。
            timeout: 自行建立 HTTP 客戶端時使用的逾時秒數。
            credential_source: Bearer Token 來自哪些設定；認證失敗時寫在
                錯誤訊息中，提示使用者檢查哪個設定。
        """
        self._bearer_token = bearer_token
        self._credential_source = credential_source
        self._http = http
        self._owns_http = http is None
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    async def open(self) -> None:
        """未注入 HTTP 客戶端時，建立一個自有的客戶端。"""
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=self._timeout)

    async def aclose(self) -> None:
        """關閉自行建立的 HTTP 客戶端；注入的客戶端由呼叫端負責。"""
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    async def get_tweets(self, tweet_ids: Sequence[str]) -> FetchResult:
        """取得推文，每 100 個 ID 發送一次請求。

        Raises:
            AuthenticationError: Bearer Token 無效。
            RateLimitError: 已達到速率限制。
            ProviderError: X API 回傳其他錯誤。
        """
        result = FetchResult()
        for chunk in batched(tweet_ids, MAX_IDS_PER_REQUEST, strict=False):
            logger.debug("查詢 X API", tweets=len(chunk))
            payload = await self._lookup(chunk)
            parsed = _parse_lookup(payload, chunk)
            logger.info(
                "X API 回傳推文",
                requested=len(chunk),
                returned=len(parsed.tweets),
                missing=len(parsed.failures),
            )
            result.extend(parsed)
        return result

    async def _lookup(self, tweet_ids: Sequence[str]) -> JSON:
        """呼叫 ``GET /2/tweets`` 並回傳 JSON 內容。"""
        if self._http is None:
            raise RuntimeError("Provider 尚未開啟")
        try:
            response = await self._http.get(
                f"{self._base_url}/tweets",
                params={"ids": ",".join(tweet_ids), **_QUERY_PARAMS},
                headers={"Authorization": f"Bearer {self._bearer_token}"},
            )
        except httpx.TransportError as exc:
            # 連線失敗、逾時、Proxy 錯誤等，都會讓整批請求無法進行。
            logger.warning("無法連線到 X API", error=repr(exc))
            raise ProviderError(
                f"無法連線到 X API：{type(exc).__name__}: {exc}"
            ) from exc
        if not response.is_success:
            logger.warning(
                "X API 回傳錯誤",
                status=response.status_code,
                rate_limit_reset=response.headers.get("x-rate-limit-reset"),
            )
            raise _error_from_response(response, self._credential_source)
        try:
            payload: JSON = response.json()
        except ValueError as exc:
            raise ProviderError("X API 回傳的內容格式不正確") from exc
        return payload


def _error_from_response(
    response: httpx.Response, credential_source: str
) -> ProviderError:
    """把失敗的 HTTP 回應轉換成對應的例外。

    Args:
        response: 失敗的 HTTP 回應。
        credential_source: Bearer Token 來自哪些設定，寫在認證錯誤中。
    """
    try:
        body = response.json()
    except ValueError:
        body = {}
    detail = body.get("detail") or body.get("title") or response.text
    message = f"X API 回傳 HTTP {response.status_code}：{detail}"

    match response.status_code:
        case 401:
            return AuthenticationError(
                f"{message}。請確認 {credential_source}。"
            )
        case 429:
            return RateLimitError(
                message, reset_at=_rate_limit_reset(response)
            )
        case _:
            return ProviderError(message)


def _rate_limit_reset(response: httpx.Response) -> datetime | None:
    """從 ``x-rate-limit-reset`` 標頭讀出速率限制重置的時間。"""
    reset = response.headers.get("x-rate-limit-reset")
    if reset is None or not reset.isdigit():
        return None
    return datetime.fromtimestamp(int(reset), tz=UTC)


def _parse_lookup(payload: JSON, requested: Sequence[str]) -> FetchResult:
    """把 ``GET /2/tweets`` 的回應轉換成 :class:`FetchResult`。"""
    includes = payload.get("includes", {})
    users = {u["id"]: u["username"] for u in includes.get("users", [])}
    media = {m["media_key"]: m for m in includes.get("media", [])}
    referenced = {t["id"]: t for t in includes.get("tweets", [])}

    result = FetchResult()
    for data in payload.get("data", []):
        quoted = None
        if quoted_data := referenced.get(_quoted_tweet_id(data) or ""):
            quoted = _to_tweet(quoted_data, users, media)
        result.tweets.append(_to_tweet(data, users, media, quoted=quoted))

    # errors 也可能描述展開的物件（例如已刪除的被引用推文），因此只把
    # 「有請求但沒出現在 data 中」的 ID 視為失敗。
    reasons: dict[str, str] = {}
    for error in payload.get("errors", []):
        if error_id := error.get("resource_id") or error.get("value"):
            reasons[error_id] = error.get("detail") or error.get("title")
    returned = {tweet.id for tweet in result.tweets}
    result.failures.extend(
        FetchFailure(
            tweet_id=tweet_id,
            reason=reasons.get(tweet_id) or "X API 未回傳此推文",
        )
        for tweet_id in requested
        if tweet_id not in returned
    )
    return result


def _quoted_tweet_id(data: JSON) -> str | None:
    """回傳被引用推文的 ID；沒有引用時回傳 ``None``。"""
    for reference in data.get("referenced_tweets", []):
        if reference.get("type") == "quoted":
            return str(reference["id"])
    return None


def _to_tweet(
    data: JSON,
    users: Mapping[str, str],
    media: Mapping[str, JSON],
    *,
    quoted: Tweet | None = None,
) -> Tweet:
    """把推文 JSON 轉換成 :class:`Tweet`。"""
    keys = data.get("attachments", {}).get("media_keys", [])
    converted = (_to_media(media[k]) for k in keys if k in media)
    return Tweet(
        id=data["id"],
        author=users.get(data.get("author_id", ""), ""),
        media=tuple(m for m in converted if m is not None),
        quoted=quoted,
    )


def _to_media(data: JSON) -> Media | None:
    """把媒體 JSON 轉換成 :class:`Media`；不支援的種類回傳 ``None``。"""
    try:
        media_type = MediaType(data["type"])
    except ValueError:
        return None
    return Media(
        key=data["media_key"],
        type=media_type,
        url=data.get("url"),
        variants=tuple(
            VideoVariant(
                url=v["url"],
                content_type=v.get("content_type", ""),
                # X API v2 的欄位名稱是 bit_rate。
                bitrate=v.get("bit_rate"),
            )
            for v in data.get("variants", [])
            if v.get("url")
        ),
        preview_url=data.get("preview_image_url"),
        duration_ms=_optional_int(data.get("duration_ms")),
    )


def _optional_int(value: object) -> int | None:
    """把數字欄位轉成整數；缺漏或格式不正確時回傳 ``None``。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None
