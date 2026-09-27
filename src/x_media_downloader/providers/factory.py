"""依設定建立 Provider。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from x_media_downloader.config import Settings
from x_media_downloader.logger import get_logger
from x_media_downloader.providers.base import TweetProvider
from x_media_downloader.providers.x_api_auth import fetch_bearer_token
from x_media_downloader.providers.x_api_provider import XApiProvider

logger = get_logger("x_api")
"""本模組的 logger。"""


@asynccontextmanager
async def create_provider(
    settings: Settings, http: httpx.AsyncClient
) -> AsyncIterator[TweetProvider]:
    """建立並開啟 Provider，離開 ``async with`` 時關閉。

    憑證依 :meth:`Settings.x_api_credentials` 決定；沒有 Bearer Token 時，
    先以 Consumer Key 與 Secret 向 X 換取。

    Raises:
        ConfigurationError: 缺少 X API 憑證。
        AuthenticationError: X 拒絕了 Consumer Key 與 Secret。
        ProviderError: 無法換取 Bearer Token。
    """
    credentials = settings.x_api_credentials()
    # 只記錄設定名稱，方便確認用的是 Dev 還是 Prod；不含憑證本身。
    logger.info("使用 X API 憑證", source=credentials.source)
    if credentials.bearer_token is not None:
        token = credentials.bearer_token.get_secret_value()
    else:
        # x_api_credentials() 保證沒有 Bearer Token 時兩者都有值。
        assert credentials.consumer_key is not None
        assert credentials.consumer_secret is not None
        token = await fetch_bearer_token(
            http,
            credentials.consumer_key.get_secret_value(),
            credentials.consumer_secret.get_secret_value(),
            source=credentials.source,
        )
    async with XApiProvider(
        token, http=http, credential_source=credentials.source
    ) as provider:
        yield provider
