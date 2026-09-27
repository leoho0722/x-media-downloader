"""從 ``XMD_*`` 環境變數與 ``.env`` 載入的設定。"""

from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from x_media_downloader.logger import LogFormat, LogLevel


class Settings(BaseSettings):
    """執行期設定。

    優先順序由高到低為：明確傳入的參數（例如 CLI 選項）、環境變數、
    ``.env`` 檔案。
    """

    model_config = SettingsConfigDict(
        env_prefix="XMD_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
    """pydantic-settings 設定：環境變數前綴為 ``XMD_``。"""

    output_dir: Path = Path("downloads")
    """下載檔案的輸出目錄（``XMD_OUTPUT_DIR``）。"""

    concurrency: int = Field(default=4, ge=1, le=32)
    """同時進行的下載數量上限（``XMD_CONCURRENCY``）。"""

    timeout: float = Field(default=30.0, gt=0)
    """HTTP 請求逾時秒數（``XMD_TIMEOUT``）。"""

    retries: int = Field(default=2, ge=0, le=10)
    """下載遇到暫時性錯誤時的最大重試次數（``XMD_RETRIES``）。"""

    x_api_bearer_token: SecretStr | None = None
    """X API v2 的 App-only Bearer Token（``XMD_X_API_BEARER_TOKEN``）。"""

    log_level: LogLevel | None = None
    """最低 log 等級（``XMD_LOG_LEVEL``）。

    未設定時 CLI 為 ``WARNING``（可用 ``-v`` 調整）、Lambda 為 ``INFO``。
    """

    log_format: LogFormat = LogFormat.AUTO
    """log 輸出格式（``XMD_LOG_FORMAT``）：``auto``、``text`` 或 ``json``。"""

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
