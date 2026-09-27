"""每位使用者每日可建立的下載工作數量。"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from x_media_downloader.serverless.jobs import Clock, utc_now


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
        now = self._clock().astimezone(self._timezone)
        tomorrow = now.date() + timedelta(days=1)
        resets_at = datetime.combine(tomorrow, time(), tzinfo=self._timezone)
        return now.date().isoformat(), resets_at


def _usage_key(user_id: str, day: str) -> str:
    """回傳使用者某一天的計數鍵。"""
    return f"{user_id}#{day}"
