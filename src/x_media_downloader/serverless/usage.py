"""每日用量：每位使用者可建立的下載工作數量，以及 Cognito 的寄信數量。"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from x_media_downloader.serverless.jobs import Clock, utc_now

EMAIL_USAGE_ID = "cognito-email"
"""記錄 Cognito 寄信數量時使用的計數對象；不會與使用者 ID（UUID）重複。"""


@dataclass(frozen=True, slots=True)
class Quota:
    """使用者今天的配額狀態。"""

    limit: int
    """每日可建立的下載工作數量。"""

    used: int
    """今天已建立的下載工作數量。"""

    resets_at: datetime
    """配額重置的時間（配額時區的隔天零點）。"""

    @property
    def remaining(self) -> int:
        """今天還可以建立的下載工作數量。"""
        return max(self.limit - self.used, 0)

    def to_payload(self) -> dict[str, Any]:
        """轉換成 API 回應的 JSON 內容。"""
        return {
            "limit": self.limit,
            "used": self.used,
            "remaining": self.remaining,
            "resets_at": self.resets_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class DailyUsage:
    """今天所有使用者建立的下載工作數量（後台的用量總覽）。"""

    day: str
    """配額時區的日期（ISO 8601）。"""

    resets_at: datetime
    """配額重置的時間。"""

    limit: int
    """每人每日可建立的下載工作數量。"""

    counts: dict[str, int]
    """每位使用者（``sub``）今天建立的下載工作數量；沒有建立的不列出。"""


class QuotaExceededError(Exception):
    """使用者今天的下載工作已達上限。"""

    def __init__(self, quota: Quota) -> None:
        """記錄達到上限時的配額狀態。"""
        super().__init__(
            f"今天已達每日 {quota.limit} 個下載工作的上限，請明天再試。"
        )
        self.quota = quota
        """達到上限時的配額狀態。"""


class UsageRepository:
    """以 DynamoDB 資料表記錄每人每日的下載工作數量。

    資料表的 partition key 為 ``usage_key``（``<使用者>#<日期>``），並以
    ``expires_at``（epoch 秒）作為 TTL 屬性。計數以條件式更新完成，
    同時送出的請求也不會超過上限。
    """

    def __init__(
        self,
        table: Any,
        *,
        limit: int,
        timezone: tzinfo,
        clock: Clock = utc_now,
    ) -> None:
        """建立儲存庫。

        Args:
            table: boto3 的 DynamoDB ``Table`` 資源。
            limit: 每人每日可建立的下載工作數量。
            timezone: 判斷「今天」使用的時區。
            clock: 回傳目前時間的函式。
        """
        self._table = table
        self._limit = limit
        self._timezone = timezone
        self._clock = clock

    @property
    def limit(self) -> int:
        """每人每日可建立的下載工作數量。"""
        return self._limit

    def today(self) -> DailyUsage:
        """回傳今天所有使用者建立的下載工作數量。

        使用者不多，直接以 scan 讀取今天的計數（排除寄信數量的計數）。
        """
        day, resets_at = self._today()
        counts: dict[str, int] = {}
        kwargs: dict[str, Any] = {
            "FilterExpression": "#day = :day AND attribute_exists(job_count)",
            "ExpressionAttributeNames": {"#day": "day"},
            "ExpressionAttributeValues": {":day": day},
        }
        while True:
            response = self._table.scan(**kwargs)
            for item in response.get("Items", []):
                # 退回配額後可能是 0，視為今天沒有建立工作。
                if int(item["job_count"]) > 0:
                    counts[str(item["user_id"])] = int(item["job_count"])
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            kwargs["ExclusiveStartKey"] = last_key
        return DailyUsage(day, resets_at, self._limit, counts)

    def consume(self, user_id: str) -> Quota:
        """用掉一次今天的配額。

        Raises:
            QuotaExceededError: 今天的配額已經用完。
        """
        day, resets_at = self._today()
        errors = self._table.meta.client.exceptions
        try:
            response = self._table.update_item(
                Key={"usage_key": _usage_key(user_id, day)},
                UpdateExpression=(
                    "ADD job_count :one "
                    "SET user_id = :user, #day = :day, expires_at = :expires"
                ),
                ConditionExpression=(
                    "attribute_not_exists(job_count) OR job_count < :limit"
                ),
                ExpressionAttributeNames={"#day": "day"},
                ExpressionAttributeValues={
                    ":one": 1,
                    ":limit": self._limit,
                    ":user": user_id,
                    ":day": day,
                    # 保留到重置後一天，方便事後查詢。
                    ":expires": int(
                        (resets_at + timedelta(days=1)).timestamp()
                    ),
                },
                ReturnValues="UPDATED_NEW",
            )
        except errors.ConditionalCheckFailedException:
            raise QuotaExceededError(
                Quota(self._limit, self._limit, resets_at)
            ) from None
        used = int(response["Attributes"]["job_count"])
        return Quota(self._limit, used, resets_at)

    def current(self, user_id: str) -> Quota:
        """回傳使用者今天的配額狀態，不會用掉配額。"""
        day, resets_at = self._today()
        response = self._table.get_item(
            Key={"usage_key": _usage_key(user_id, day)}, ConsistentRead=True
        )
        used = int(response.get("Item", {}).get("job_count", 0))
        return Quota(self._limit, min(used, self._limit), resets_at)

    def refund(self, user_id: str) -> None:
        """退回一次今天的配額，例如下載工作無法啟動時。"""
        day, _ = self._today()
        errors = self._table.meta.client.exceptions
        try:
            self._table.update_item(
                Key={"usage_key": _usage_key(user_id, day)},
                UpdateExpression="ADD job_count :minus_one",
                ConditionExpression="job_count > :zero",
                ExpressionAttributeValues={":minus_one": -1, ":zero": 0},
            )
        except errors.ConditionalCheckFailedException:
            # 沒有可退回的配額（例如已經換日），不需要處理。
            return

    def _today(self) -> tuple[str, datetime]:
        """回傳配額時區的今天日期，以及隔天零點。"""
        return quota_day(self._clock(), self._timezone)


class EmailBudget:
    """Cognito 內建寄信功能的每日額度。

    Cognito 以預設方式寄信時，每個 AWS 帳號每天最多只能寄 50 封（邀請信、
    驗證碼與忘記密碼的信都算在內）。自訂訊息 Lambda 每寄一封信就記錄一次，
    邀請服務寄信前先確認今天還有額度；計數與使用者的配額存在同一個資料表，
    並依配額時區換日。
    """

    def __init__(
        self,
        table: Any,
        *,
        limit: int,
        timezone: tzinfo,
        clock: Clock = utc_now,
    ) -> None:
        """建立寄信額度。

        Args:
            table: boto3 的 DynamoDB ``Table`` 資源（每日用量資料表）。
            limit: 每天可以寄出的信件數量。
            timezone: 判斷「今天」使用的時區。
            clock: 回傳目前時間的函式。
        """
        self._table = table
        self._limit = limit
        self._timezone = timezone
        self._clock = clock

    def record(self) -> int:
        """記錄寄出一封信。

        Returns:
            今天已經寄出的信件數量。
        """
        day, resets_at = quota_day(self._clock(), self._timezone)
        response = self._table.update_item(
            Key={"usage_key": _usage_key(EMAIL_USAGE_ID, day)},
            UpdateExpression=(
                "ADD email_count :one "
                "SET user_id = :user, #day = :day, expires_at = :expires"
            ),
            ExpressionAttributeNames={"#day": "day"},
            ExpressionAttributeValues={
                ":one": 1,
                ":user": EMAIL_USAGE_ID,
                ":day": day,
                ":expires": int((resets_at + timedelta(days=1)).timestamp()),
            },
            ReturnValues="UPDATED_NEW",
        )
        return int(response["Attributes"]["email_count"])

    def status(self) -> Quota:
        """回傳今天的寄信額度狀態。"""
        day, resets_at = quota_day(self._clock(), self._timezone)
        response = self._table.get_item(
            Key={"usage_key": _usage_key(EMAIL_USAGE_ID, day)},
            ConsistentRead=True,
        )
        sent = int(response.get("Item", {}).get("email_count", 0))
        return Quota(self._limit, min(sent, self._limit), resets_at)


def quota_day(now: datetime, timezone: tzinfo) -> tuple[str, datetime]:
    """回傳 ``now`` 在配額時區的日期，以及配額重置的時間（隔天零點）。"""
    local = now.astimezone(timezone)
    tomorrow = local.date() + timedelta(days=1)
    resets_at = datetime.combine(tomorrow, time(), tzinfo=timezone)
    return local.date().isoformat(), resets_at


def _usage_key(user_id: str, day: str) -> str:
    """回傳計數對象某一天的計數鍵。"""
    return f"{user_id}#{day}"
