"""Lambda 執行期設定，由 SAM template 以環境變數提供。"""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import SettingsConfigDict

from x_media_downloader.config import AppEnv, Settings


class ServerlessSettings(Settings):
    """Lambda 的設定；繼承 CLI 的下載設定（並行數、逾時、重試）。

    Lambda 一律使用 Prod App 的憑證：Bearer Token 不放在環境變數，而是
    執行時從 SSM Parameter Store 讀取，再以 ``x_api_bearer_token`` 傳入。
    """

    model_config = SettingsConfigDict(
        env_prefix="XMD_", env_file=None, extra="ignore"
    )
    """只讀取 ``XMD_*`` 環境變數；Lambda 上沒有 ``.env`` 檔。"""

    env: AppEnv = AppEnv.PROD
    """Lambda 使用 Prod App 的憑證（見 ``x_api_bearer_token_parameter``）。"""

    jobs_table: str
    """存放下載工作狀態的 DynamoDB 資料表名稱（``XMD_JOBS_TABLE``）。"""

    archive_bucket: str
    """存放個別檔案與 zip 檔的 S3 bucket 名稱（``XMD_ARCHIVE_BUCKET``）。"""

    usage_table: str
    """記錄每人每日用量的 DynamoDB 資料表名稱（``XMD_USAGE_TABLE``）。"""

    daily_job_limit: int = Field(default=20, ge=1)
    """每人每日可建立的下載工作數量（``XMD_DAILY_JOB_LIMIT``）。"""

    quota_timezone: str = "Asia/Taipei"
    """判斷每日配額換日的時區（``XMD_QUOTA_TIMEZONE``）。"""

    invitations_table: str
    """記錄邀請的 DynamoDB 資料表名稱（``XMD_INVITATIONS_TABLE``）。"""

    email_daily_limit: int = Field(default=50, ge=1)
    """Cognito 每天可以寄出的信件數量（``XMD_EMAIL_DAILY_LIMIT``）。

    Cognito 內建的寄信功能每個 AWS 帳號每天最多 50 封；超過的邀請會排到
    隔天寄送。
    """

    invitation_requests_per_ip_per_hour: int = Field(default=3, ge=1)
    """同一個 IP 每小時可以申請邀請的次數。

    環境變數為 ``XMD_INVITATION_REQUESTS_PER_IP_PER_HOUR``。
    """

    invitation_request_daily_limit: int = Field(default=20, ge=1)
    """整個服務每天可以接受的邀請申請數量。

    環境變數為 ``XMD_INVITATION_REQUEST_DAILY_LIMIT``。
    """

    user_pool_id: str | None = None
    """Cognito User Pool ID（``XMD_USER_POOL_ID``）。

    只有邀請使用者的 API 與排程 Lambda 需要此設定。
    """

    web_url_parameter: str | None = None
    """存放 Web 網址的 SSM 參數名稱（``XMD_WEB_URL_PARAMETER``）。

    只有產生邀請信的自訂訊息 Lambda 需要此設定。
    """

    x_api_bearer_token_parameter: str
    """存放 Prod App Bearer Token 的 SSM 參數名稱。

    環境變數為 ``XMD_X_API_BEARER_TOKEN_PARAMETER``。
    """

    origin_verify_secret_id: str | None = None
    """CloudFront 附加的來源驗證值存在哪個 Secrets Manager secret。

    環境變數為 ``XMD_ORIGIN_VERIFY_SECRET_ID``（secret 的 ARN）；只有 API
    Lambda 需要此設定，見 :mod:`origin`。
    """

    worker_function: str | None = None
    """Worker Lambda 的函式名稱（``XMD_WORKER_FUNCTION``）。

    只有 API Lambda 需要此設定。
    """

    max_tweets_per_job: int = Field(default=20, ge=1, le=100)
    """每個下載工作最多可包含的推文數（``XMD_MAX_TWEETS_PER_JOB``）。"""

    download_url_expires: int = Field(default=3600, ge=60, le=604800)
    """zip 下載連結的有效秒數（``XMD_DOWNLOAD_URL_EXPIRES``）。"""

    job_retention_days: int = Field(default=1, ge=1, le=365)
    """下載工作紀錄保留天數（``XMD_JOB_RETENTION_DAYS``）。

    到期後由 DynamoDB TTL 自動刪除。
    """

    job_stale_seconds: int = Field(default=960, ge=60)
    """工作超過此秒數仍未完成即視為逾時（``XMD_JOB_STALE_SECONDS``）。

    預設為 Worker 的 15 分鐘上限再加 1 分鐘。
    """

    @field_validator("quota_timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        """確認時區是有效的 IANA 名稱，避免到第一次建立工作時才出錯。"""
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError(f"不是有效的時區：{value}") from exc
        return value

    def _bearer_token_source(self) -> str:
        """Lambda 的 Bearer Token 來自 SSM 參數，錯誤訊息指向它。"""
        return (
            f"SSM 參數 {self.x_api_bearer_token_parameter}"
            "（Prod App 的 Bearer Token，可在管理後台的憑證管理更換）"
        )
