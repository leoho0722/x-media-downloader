"""從 ``XMD_*`` 環境變數與 ``.env`` 載入的設定。"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from x_media_downloader.errors import ConfigurationError
from x_media_downloader.logger import LogFormat, LogLevel


class AppEnv(StrEnum):
    """使用哪一組 X API 憑證（X Developer Console 中不同環境的 App）。"""

    DEV = "dev"
    """開發用的 App：本機以 CLI 測試時使用（預設）。"""

    PROD = "prod"
    """正式環境的 App：部署到 Lambda 時使用。"""


@dataclass(frozen=True, slots=True)
class XApiCredentials:
    """呼叫 X API 使用的憑證。

    有 Bearer Token 時直接使用；沒有時以 Consumer Key 與 Secret 向 X 換取
    （OAuth 2.0 client credentials）。
    """

    source: str
    """憑證來自哪些設定，用於錯誤訊息；不含憑證本身。"""

    bearer_token: SecretStr | None = None
    """App-only Bearer Token。"""

    consumer_key: SecretStr | None = None
    """Consumer Key（X Developer Console 中的 API Key）。"""

    consumer_secret: SecretStr | None = None
    """Consumer Secret（X Developer Console 中的 API Key Secret）。"""


class Settings(BaseSettings):
    """執行期設定。

    優先順序由高到低為：明確傳入的參數（例如 CLI 選項）、環境變數、
    ``.env`` 檔案。
    """

    model_config = SettingsConfigDict(
        env_prefix="XMD_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )
    """pydantic-settings 設定：環境變數前綴為 ``XMD_``。

    空白的值視為未設定，``.env`` 範本中留空的欄位不會蓋掉預設值。
    """

    output_dir: Path = Path("downloads")
    """下載檔案的輸出目錄（``XMD_OUTPUT_DIR``）。"""

    concurrency: int = Field(default=4, ge=1, le=32)
    """同時進行的下載數量上限（``XMD_CONCURRENCY``）。"""

    timeout: float = Field(default=30.0, gt=0)
    """HTTP 請求逾時秒數（``XMD_TIMEOUT``）。"""

    retries: int = Field(default=2, ge=0, le=10)
    """下載遇到暫時性錯誤時的最大重試次數（``XMD_RETRIES``）。"""

    env: AppEnv = AppEnv.DEV
    """使用哪一組 X API 憑證（``XMD_ENV``）：``dev`` 或 ``prod``。"""

    dev_x_api_consumer_key: SecretStr | None = None
    """Dev App 的 Consumer Key（``XMD_DEV_X_API_CONSUMER_KEY``）。"""

    dev_x_api_consumer_secret: SecretStr | None = None
    """Dev App 的 Consumer Secret（``XMD_DEV_X_API_CONSUMER_SECRET``）。"""

    dev_x_api_bearer_token: SecretStr | None = None
    """Dev App 的 Bearer Token（``XMD_DEV_X_API_BEARER_TOKEN``）。"""

    prod_x_api_consumer_key: SecretStr | None = None
    """Prod App 的 Consumer Key（``XMD_PROD_X_API_CONSUMER_KEY``）。"""

    prod_x_api_consumer_secret: SecretStr | None = None
    """Prod App 的 Consumer Secret（``XMD_PROD_X_API_CONSUMER_SECRET``）。"""

    prod_x_api_bearer_token: SecretStr | None = None
    """Prod App 的 Bearer Token（``XMD_PROD_X_API_BEARER_TOKEN``）。"""

    x_api_bearer_token: SecretStr | None = None
    """直接指定的 Bearer Token（``XMD_X_API_BEARER_TOKEN``）。

    有值時優先使用，不看 ``XMD_ENV``；Lambda 從 SSM 讀取 token 後以此傳入。
    """

    log_level: LogLevel = LogLevel.INFO
    """最低 log 等級（``XMD_LOG_LEVEL``）；CLI 的 ``-v`` 會改為 ``DEBUG``。"""

    log_format: LogFormat = LogFormat.AUTO
    """log 輸出格式（``XMD_LOG_FORMAT``）：``auto``、``text`` 或 ``json``。"""

    @field_validator("env", mode="before")
    @classmethod
    def _normalize_env(cls, value: object) -> object:
        """讓 ``XMD_ENV`` 不分大小寫。"""
        return value.lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        """讓 ``XMD_LOG_LEVEL`` 不分大小寫。"""
        return value.upper() if isinstance(value, str) else value

    @field_validator("log_format", mode="before")
    @classmethod
    def _normalize_log_format(cls, value: object) -> object:
        """讓 ``XMD_LOG_FORMAT`` 不分大小寫。"""
        return value.lower() if isinstance(value, str) else value

    def x_api_credentials(self) -> XApiCredentials:
        """回傳目前要使用的 X API 憑證。

        優先順序：``XMD_X_API_BEARER_TOKEN``；其次是 ``XMD_ENV`` 那一組的
        Bearer Token；最後是同一組的 Consumer Key 與 Secret。

        Raises:
            ConfigurationError: 沒有可用的憑證，或 Consumer Key 與 Secret
                只設定了其中一個。
        """
        if self.x_api_bearer_token is not None:
            return XApiCredentials(
                source=self._bearer_token_source(),
                bearer_token=self.x_api_bearer_token,
            )
        if self.env is AppEnv.PROD:
            token = self.prod_x_api_bearer_token
            key = self.prod_x_api_consumer_key
            secret = self.prod_x_api_consumer_secret
        else:
            token = self.dev_x_api_bearer_token
            key = self.dev_x_api_consumer_key
            secret = self.dev_x_api_consumer_secret
        prefix = f"XMD_{self.env.value.upper()}_X_API_"
        if token is not None:
            return XApiCredentials(
                source=f"{prefix}BEARER_TOKEN", bearer_token=token
            )
        if key is not None and secret is not None:
            return XApiCredentials(
                source=f"{prefix}CONSUMER_KEY 與 {prefix}CONSUMER_SECRET",
                consumer_key=key,
                consumer_secret=secret,
            )
        if key is not None or secret is not None:
            missing = "CONSUMER_SECRET" if key is not None else "CONSUMER_KEY"
            raise ConfigurationError(f"缺少 {prefix}{missing} 設定")
        raise ConfigurationError(
            f"缺少 X API 憑證（XMD_ENV={self.env.value}）：請設定 "
            f"{prefix}BEARER_TOKEN，或 {prefix}CONSUMER_KEY 與 "
            f"{prefix}CONSUMER_SECRET"
        )

    def _bearer_token_source(self) -> str:
        """``XMD_X_API_BEARER_TOKEN`` 的來源說明，用於錯誤訊息。"""
        return "XMD_X_API_BEARER_TOKEN"
