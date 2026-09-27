"""整個下載器共用的例外階層。"""

from datetime import datetime


class XMediaDownloaderError(Exception):
    """本套件所有例外的共同基底類別。"""


class InvalidTweetReferenceError(XMediaDownloaderError, ValueError):
    """輸入既不是推文網址，也不是數字推文 ID。"""

    def __init__(self, *values: str) -> None:
        """記錄所有無效的輸入值。

        Args:
            values: 無法解析的原始輸入。
        """
        listed = ", ".join(repr(v) for v in values)
        super().__init__(f"Not a tweet URL or ID: {listed}")
        self.values = values
        """無法解析的原始輸入。"""


class MediaResolutionError(XMediaDownloaderError):
    """無法從媒體項目推導出可下載的網址。"""


class ConfigurationError(XMediaDownloaderError):
    """必要設定缺漏或設定值不正確。"""


class ProviderError(XMediaDownloaderError):
    """Provider 發生會影響整批請求的錯誤。"""


class AuthenticationError(ProviderError):
    """Provider 拒絕了設定的認證資訊。"""


class RateLimitError(ProviderError):
    """已達到 Provider 的速率限制。"""

    def __init__(
        self, message: str, *, reset_at: datetime | None = None
    ) -> None:
        """建立速率限制錯誤。

        Args:
            message: 錯誤訊息。
            reset_at: 速率限制重置的時間；未知時為 ``None``。
        """
        if reset_at is not None:
            message = f"{message} (resets at {reset_at.isoformat()})"
        super().__init__(message)
        self.reset_at = reset_at
        """速率限制重置的時間；未知時為 ``None``。"""
