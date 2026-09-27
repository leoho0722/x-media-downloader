"""下載工作的模型與 DynamoDB 儲存庫。"""

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from x_media_downloader.models import FetchFailure


class JobStatus(StrEnum):
    """下載工作的狀態。"""

    PENDING = "pending"
    """已建立，等待 Worker 開始處理。"""

    RUNNING = "running"
    """Worker 處理中。"""

    SUCCEEDED = "succeeded"
    """已完成，zip 檔可供下載。"""

    FAILED = "failed"
    """失敗，沒有可下載的 zip 檔。"""

    @property
    def is_finished(self) -> bool:
        """工作是否已經結束（成功或失敗）。"""
        return self in (JobStatus.SUCCEEDED, JobStatus.FAILED)


@dataclass(frozen=True, slots=True)
class Job:
    """一個下載工作。"""

    id: str
    """工作 ID（32 個十六進位字元）。"""

    status: JobStatus
    """目前狀態。"""

    tweet_ids: tuple[str, ...]
    """要下載的推文 ID。"""

    include_quoted: bool
    """是否一併下載被引用推文的媒體。"""

    created_at: datetime
    """建立時間（UTC）。"""

    updated_at: datetime
    """最後更新時間（UTC）。"""

    expires_at: datetime
    """紀錄到期時間（UTC），到期後由 DynamoDB TTL 刪除。"""

    owner: str
    """建立工作的使用者（Cognito 的 ``sub``）；只有本人可以查詢。"""

    archive_key: str | None = None
    """zip 檔在 S3 的物件鍵；只有成功的工作才有值。"""

    saved: int = 0
    """成功下載的檔案數。"""

    failures: tuple[FetchFailure, ...] = ()
    """失敗的推文或檔案。"""

    tweets_without_media: tuple[str, ...] = ()
    """沒有任何可下載媒體的推文 ID。"""

    error: str | None = None
    """整個工作失敗的原因；成功時為 ``None``。"""


def utc_now() -> datetime:
    """回傳目前的 UTC 時間（去除微秒）。"""
    return datetime.now(UTC).replace(microsecond=0)


type Clock = Callable[[], datetime]
"""回傳目前時間的函式型別，測試時可替換。"""


class JobRepository:
    """以 DynamoDB 資料表存放下載工作。

    資料表的 partition key 為 ``job_id``，並以 ``expires_at``（epoch 秒）
    作為 TTL 屬性。
    """

    def __init__(
        self,
        table: Any,
        *,
        retention: timedelta,
        clock: Clock = utc_now,
    ) -> None:
        """建立儲存庫。

        Args:
            table: boto3 的 DynamoDB ``Table`` 資源。
            retention: 工作紀錄保留的時間長度。
            clock: 回傳目前時間的函式。
        """
        self._table = table
        self._retention = retention
        self._clock = clock

    def create(
        self, tweet_ids: Sequence[str], *, include_quoted: bool, owner: str
    ) -> Job:
        """建立狀態為 :attr:`JobStatus.PENDING` 的新工作。"""
        now = self._clock()
        job = Job(
            id=uuid.uuid4().hex,
            status=JobStatus.PENDING,
            tweet_ids=tuple(tweet_ids),
            include_quoted=include_quoted,
            created_at=now,
            updated_at=now,
            expires_at=now + self._retention,
            owner=owner,
        )
        self._table.put_item(
            Item=_to_item(job),
            ConditionExpression="attribute_not_exists(job_id)",
        )
        return job

    def get(self, job_id: str) -> Job | None:
        """回傳指定的工作；不存在時回傳 ``None``。"""
        response = self._table.get_item(
            Key={"job_id": job_id}, ConsistentRead=True
        )
        item = response.get("Item")
        return _from_item(item) if item else None

    def mark_running(self, job_id: str) -> bool:
        """把等待中的工作標記為處理中。

        Returns:
            是否成功標記；工作不是等待中（例如已被處理）時回傳 ``False``。
        """
        errors = self._table.meta.client.exceptions
        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression="SET #status = :running, updated_at = :now",
                ConditionExpression="#status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":running": JobStatus.RUNNING.value,
                    ":pending": JobStatus.PENDING.value,
                    ":now": self._clock().isoformat(),
                },
            )
        except errors.ConditionalCheckFailedException:
            return False
        return True

    def mark_succeeded(
        self,
        job_id: str,
        *,
        archive_key: str,
        saved: int,
        failures: Iterable[FetchFailure] = (),
        tweets_without_media: Iterable[str] = (),
    ) -> None:
        """把工作標記為成功，並記錄 zip 位置與下載結果。"""
        self._finish(
            job_id,
            JobStatus.SUCCEEDED,
            archive_key=archive_key,
            saved=saved,
            failures=failures,
            tweets_without_media=tweets_without_media,
        )

    def mark_failed(
        self,
        job_id: str,
        error: str,
        *,
        failures: Iterable[FetchFailure] = (),
        tweets_without_media: Iterable[str] = (),
    ) -> None:
        """把工作標記為失敗，並記錄原因。"""
        self._finish(
            job_id,
            JobStatus.FAILED,
            error=error,
            failures=failures,
            tweets_without_media=tweets_without_media,
        )

    def _finish(
        self,
        job_id: str,
        status: JobStatus,
        *,
        archive_key: str | None = None,
        saved: int = 0,
        error: str | None = None,
        failures: Iterable[FetchFailure],
        tweets_without_media: Iterable[str],
    ) -> None:
        """寫入工作的最終狀態。"""
        self._table.update_item(
            Key={"job_id": job_id},
            UpdateExpression=(
                "SET #status = :status, updated_at = :now, "
                "archive_key = :archive_key, saved = :saved, "
                "failures = :failures, "
                "tweets_without_media = :tweets_without_media, "
                "#error = :error"
            ),
            ExpressionAttributeNames={"#status": "status", "#error": "error"},
            ExpressionAttributeValues={
                ":status": status.value,
                ":now": self._clock().isoformat(),
                ":archive_key": archive_key,
                ":saved": saved,
                ":failures": [
                    {"tweet_id": f.tweet_id, "reason": f.reason}
                    for f in failures
                ],
                ":tweets_without_media": list(tweets_without_media),
                ":error": error,
            },
        )


def _to_item(job: Job) -> dict[str, Any]:
    """把工作轉換成 DynamoDB item。"""
    return {
        "job_id": job.id,
        "status": job.status.value,
        "tweet_ids": list(job.tweet_ids),
        "include_quoted": job.include_quoted,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "expires_at": int(job.expires_at.timestamp()),
        "owner": job.owner,
        "archive_key": job.archive_key,
        "saved": job.saved,
        "failures": [
            {"tweet_id": f.tweet_id, "reason": f.reason} for f in job.failures
        ],
        "tweets_without_media": list(job.tweets_without_media),
        "error": job.error,
    }


def _from_item(item: Mapping[str, Any]) -> Job:
    """把 DynamoDB item 轉換成工作；數字欄位會以 ``Decimal`` 傳回。"""
    return Job(
        id=item["job_id"],
        status=JobStatus(item["status"]),
        tweet_ids=tuple(item.get("tweet_ids", [])),
        include_quoted=bool(item.get("include_quoted", False)),
        created_at=datetime.fromisoformat(item["created_at"]),
        updated_at=datetime.fromisoformat(item["updated_at"]),
        expires_at=datetime.fromtimestamp(int(item["expires_at"]), tz=UTC),
        owner=item.get("owner", ""),
        archive_key=item.get("archive_key"),
        saved=int(item.get("saved", 0)),
        failures=tuple(
            FetchFailure(tweet_id=f["tweet_id"], reason=f["reason"])
            for f in item.get("failures", [])
        ),
        tweets_without_media=tuple(item.get("tweets_without_media", [])),
        error=item.get("error"),
    )
