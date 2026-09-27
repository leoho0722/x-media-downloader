"""從 ``XMD_*`` 環境變數與 ``.env`` 載入的設定。"""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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
