"""以 Consumer Key 與 Secret 換取 X API 的 App-only Bearer Token。"""

from urllib.parse import quote

import httpx

from x_media_downloader.errors import AuthenticationError, ProviderError
from x_media_downloader.logger import get_logger

logger = get_logger("x_api")
"""本模組的 logger。"""

TOKEN_URL = "https://api.x.com/oauth2/token"
"""換取 App-only Bearer Token 的端點（OAuth 2.0 client credentials）。"""


async def fetch_bearer_token(
    http: httpx.AsyncClient,
    consumer_key: str,
    consumer_secret: str,
    *,
    source: str,
    url: str = TOKEN_URL,
) -> str:
    """以 Consumer Key 與 Secret 向 X 換取 App-only Bearer Token。

    依 X 的規定，Consumer Key 與 Secret 先經過 URL 編碼，再以 HTTP Basic
    認證送出 ``grant_type=client_credentials``。

    Args:
        http: HTTP 客戶端。
        consumer_key: Consumer Key（API Key）。
        consumer_secret: Consumer Secret（API Key Secret）。
        source: 憑證來自哪些設定，用於錯誤訊息。
        url: 換取 Bearer Token 的端點。

    Raises:
        AuthenticationError: X 拒絕了 Consumer Key 與 Secret。
        ProviderError: 無法連線，或回應不是有效的 Bearer Token。
    """
    try:
        response = await http.post(
            url,
            auth=httpx.BasicAuth(
                quote(consumer_key, safe=""), quote(consumer_secret, safe="")
            ),
            data={"grant_type": "client_credentials"},
        )
    except httpx.TransportError as exc:
        logger.warning("無法連線到 X API 換取 Bearer Token", error=repr(exc))
        raise ProviderError(
            f"無法連線到 X API 換取 Bearer Token：{type(exc).__name__}: {exc}"
        ) from exc
    if response.status_code in (400, 401, 403):
        logger.warning("X 拒絕了 Consumer Key", status=response.status_code)
        raise AuthenticationError(
            f"X 拒絕了 Consumer Key 與 Secret（HTTP {response.status_code}）"
            f"。請確認 {source}。"
        )
    if not response.is_success:
        raise ProviderError(
            f"無法換取 Bearer Token：X API 回傳 HTTP {response.status_code}"
        )
    try:
        body = response.json()
    except ValueError:
        body = None
    token = body.get("access_token") if isinstance(body, dict) else None
    token_type = body.get("token_type") if isinstance(body, dict) else None
    if (
        not isinstance(token, str)
        or not token
        or not isinstance(token_type, str)
        or token_type.lower() != "bearer"
    ):
        raise ProviderError("X API 回傳的 Bearer Token 格式不正確")
    # 只記錄來源，不能把 token 或 Consumer Key 寫進 log。
    logger.info("已以 Consumer Key 換取 Bearer Token", source=source)
    return token
