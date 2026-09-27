"""依設定建立 Provider。"""

import httpx

from x_media_downloader.config import Settings
from x_media_downloader.errors import ConfigurationError
from x_media_downloader.providers.base import TweetProvider
from x_media_downloader.providers.x_api_provider import XApiProvider


def create_provider(
    settings: Settings, http: httpx.AsyncClient
) -> TweetProvider:
    """回傳尚未開啟的 Provider；請以非同步 context manager 使用。

    Raises:
        ConfigurationError: 缺少 X API Bearer Token。
    """
    if settings.x_api_bearer_token is None:
        raise ConfigurationError("XMD_X_API_BEARER_TOKEN is required")
    return XApiProvider(
        settings.x_api_bearer_token.get_secret_value(), http=http
    )
