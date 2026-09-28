"""使用者在網頁申請邀請（不需要登入），由管理員核准後才寄出邀請信。

申請以「待核准」的狀態存在邀請資料表（見 :mod:`invitations`）。管理員核准時
以 :class:`~invitations.InvitationService` 寄出邀請，拒絕時標示為「已拒絕」。

防濫用：

- 同一個 IP 每小時可以申請的次數有上限；只保存 IP 的雜湊值，2 小時後刪除。
- 整個服務每天可以接受的新申請數量有上限（依配額時區換日）。
- 回應不透露電子郵件是否已有帳號或已經申請過，避免被用來查詢帳號。
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from enum import StrEnum
from typing import Any, Protocol

from botocore.exceptions import ClientError

from x_media_downloader.logger import get_logger
from x_media_downloader.serverless.invitations import (
    INVITATION_RETENTION,
    Invitation,
    InvitationRepository,
    InvitationStatus,
)
from x_media_downloader.serverless.jobs import Clock, utc_now
from x_media_downloader.serverless.usage import quota_day

logger = get_logger("invitation_requests")
"""本模組的 logger。"""

IP_WINDOW = timedelta(hours=1)
"""計算同一個 IP 申請次數的時間區間。"""

IP_COUNTER_PREFIX = "invitation-request-ip"
"""每日用量資料表中，每個 IP 申請次數的計數鍵前綴。"""

DAILY_COUNTER_PREFIX = "invitation-requests"
"""每日用量資料表中，每天申請數量的計數鍵前綴。"""


class TooManyRequestsError(Exception):
    """同一個 IP 在這個小時內的申請次數已達上限。"""


class DailyLimitError(Exception):
    """今天可以接受的申請數量已達上限。"""


class RequestOutcome(StrEnum):
    """處理一筆申請的結果；兩者對使用者的回應相同。"""

    CREATED = "created"
    """已建立待核准的申請。"""

    IGNORED = "ignored"
    """已有帳號、已經申請過或已有邀請紀錄，不需要建立申請。"""


@dataclass(frozen=True, slots=True)
class RequestLimits:
    """申請邀請的防濫用上限。"""

    per_ip_per_hour: int
    """同一個 IP 每小時可以申請的次數。"""

    daily: int
    """整個服務每天可以接受的新申請數量。"""


class RequestLimiter:
    """以每日用量資料表計算申請次數。

    計數以條件式更新完成，同時送出的請求也不會超過上限；計數項目以
    ``expires_at`` 由 DynamoDB TTL 刪除。
    """

    def __init__(
        self,
        table: Any,
        limits: RequestLimits,
        *,
        timezone: tzinfo,
        clock: Clock = utc_now,
    ) -> None:
        """建立計數元件。

        Args:
            table: boto3 的 DynamoDB ``Table`` 資源（每日用量資料表）。
            limits: 防濫用上限。
            timezone: 判斷「今天」使用的時區。
            clock: 回傳目前時間的函式。
        """
        self._table = table
        self._limits = limits
        self._timezone = timezone
        self._clock = clock

    def consume_ip(self, ip: str) -> None:
        """記錄 ``ip`` 申請一次。

        Raises:
            TooManyRequestsError: 這個小時的申請次數已達上限。
        """
        now = self._clock()
        window = now.replace(minute=0, second=0, microsecond=0)
        key = (
            f"{IP_COUNTER_PREFIX}#{_ip_digest(ip)}"
            f"#{window.strftime('%Y-%m-%dT%H')}"
        )
        if not self._consume(
            key, self._limits.per_ip_per_hour, window + 2 * IP_WINDOW
        ):
            raise TooManyRequestsError

    def consume_daily(self) -> None:
        """記錄今天接受一筆新申請。

        Raises:
            DailyLimitError: 今天的申請數量已達上限。
        """
        day, resets_at = quota_day(self._clock(), self._timezone)
        key = f"{DAILY_COUNTER_PREFIX}#{day}"
        if not self._consume(
            key, self._limits.daily, resets_at + timedelta(days=1)
        ):
            raise DailyLimitError

    def _consume(self, key: str, limit: int, expires_at: datetime) -> bool:
        """在上限內把計數加一；已達上限時回傳 ``False``。"""
        errors = self._table.meta.client.exceptions
        try:
            self._table.update_item(
                Key={"usage_key": key},
                UpdateExpression=(
                    "ADD request_count :one SET expires_at = :expires"
                ),
                ConditionExpression=(
                    "attribute_not_exists(request_count) "
                    "OR request_count < :limit"
                ),
                ExpressionAttributeValues={
                    ":one": 1,
                    ":limit": limit,
                    ":expires": int(expires_at.timestamp()),
                },
            )
        except errors.ConditionalCheckFailedException:
            return False
        return True


class AccountLookup(Protocol):
    """查詢電子郵件是否已經有帳號。"""

    def exists(self, email: str) -> bool:
        """回傳 ``email`` 是否已經有帳號。"""
        ...


class CognitoAccounts:
    """以 Cognito ``AdminGetUser`` 查詢帳號（帳號名稱就是電子郵件）。"""

    def __init__(self, client: Any, user_pool_id: str) -> None:
        """建立查詢元件。

        Args:
            client: boto3 的 ``cognito-idp`` client。
            user_pool_id: Cognito User Pool ID。
        """
        self._client = client
        self._user_pool_id = user_pool_id

    def exists(self, email: str) -> bool:
        """回傳 ``email`` 是否已經有帳號。

        查詢失敗時視為沒有帳號：申請仍會列給管理員，核准時邀請服務會再
        確認一次。
        """
        try:
            self._client.admin_get_user(
                UserPoolId=self._user_pool_id, Username=email
            )
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code != "UserNotFoundException":
                logger.warning("無法確認帳號是否存在", code=code)
            return False
        return True


class InvitationRequestService:
    """接受使用者在網頁送出的邀請申請。"""

    def __init__(
        self,
        repository: InvitationRepository,
        accounts: AccountLookup,
        limiter: RequestLimiter,
        *,
        clock: Clock = utc_now,
    ) -> None:
        """建立申請服務。

        Args:
            repository: 邀請的儲存庫。
            accounts: 查詢帳號是否存在的元件。
            limiter: 防濫用的計數元件。
            clock: 回傳目前時間的函式。
        """
        self._repository = repository
        self._accounts = accounts
        self._limiter = limiter
        self._clock = clock

    def submit(self, email: str, *, client_ip: str) -> RequestOutcome:
        """處理 ``email`` 的申請。

        ``email`` 必須已經轉成小寫並驗證過格式。同一個 IP 的每次申請都會
        計數；只有真的建立申請時才用掉每日名額。

        Raises:
            TooManyRequestsError: 這個 IP 這個小時的申請次數已達上限。
            DailyLimitError: 今天的申請數量已達上限。
        """
        self._limiter.consume_ip(client_ip)
        if self._repository.get(email) is not None:
            return RequestOutcome.IGNORED
        if self._accounts.exists(email):
            return RequestOutcome.IGNORED
        self._limiter.consume_daily()
        now = self._clock()
        self._repository.save(
            Invitation(
                email=email,
                status=InvitationStatus.REQUESTED,
                invited_by="",
                created_at=now,
                updated_at=now,
                expires_at=now + INVITATION_RETENTION,
            )
        )
        return RequestOutcome.CREATED


def _ip_digest(ip: str) -> str:
    """回傳 IP 的雜湊值（不在資料表中保存原始 IP）。"""
    return hashlib.sha256(ip.encode()).hexdigest()[:32]
