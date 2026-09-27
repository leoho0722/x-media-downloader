"""下載工作的模型與 DynamoDB 儲存庫。"""

import hashlib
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


MAX_SELECTIONS_PER_JOB = 20
"""每個工作最多可以打包幾次選取的檔案，避免重複打包占用資源。"""


@dataclass(frozen=True, slots=True)
class JobFile:
    """工作中成功下載的一個檔案（網頁 Gallery 顯示用）。"""

    key: str
    """儲存鍵，也是 zip 內的路徑，例如 ``alice/100_1.jpg``。"""

    type: str
    """媒體種類：``photo``、``video`` 或 ``animated_gif``。"""

    tweet_id: str
    """媒體所屬的推文 ID。"""

    size: int
    """檔案大小（位元組）。"""

    thumbnail_url: str | None = None
    """縮圖網址（X CDN）；沒有時網頁顯示預設圖示。"""

    duration_ms: int | None = None
    """影片長度（毫秒）。"""

    def to_payload(self) -> dict[str, Any]:
        """轉換成 API 回應與 DynamoDB item 使用的內容。"""
        return {
            "key": self.key,
            "type": self.type,
            "tweet_id": self.tweet_id,
            "size": self.size,
            "thumbnail_url": self.thumbnail_url,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True, slots=True)
class Selection:
    """使用者從 Gallery 勾選、由 Worker 重新打包的一組檔案。"""

    id: str
    """選取 ID；同一組檔案的 ID 相同（見 :func:`selection_id`）。"""

    status: JobStatus
    """打包狀態。"""

    keys: tuple[str, ...]
    """選取的檔案（依工作中的順序）。"""

    created_at: datetime
    """建立時間（UTC）。"""

    updated_at: datetime
    """最後更新時間（UTC）。"""

    archive_key: str | None = None
    """打包好的 zip 在 S3 的物件鍵；只有成功時才有值。"""

    error: str | None = None
    """打包失敗的原因。"""


def selection_id(keys: Iterable[str]) -> str:
    """回傳一組檔案的選取 ID：同一組檔案（不論順序）得到相同的 ID。"""
    digest = hashlib.sha256("\n".join(sorted(keys)).encode()).hexdigest()
    return digest[:16]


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

    files: tuple[JobFile, ...] = ()
    """成功下載的檔案；只有成功的工作才有值。"""

    selections: tuple[Selection, ...] = ()
    """從 Gallery 勾選後打包的檔案組。"""

    def selection(self, selection_id: str) -> Selection | None:
        """回傳指定的選取；不存在時回傳 ``None``。"""
        return next((s for s in self.selections if s.id == selection_id), None)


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
        files: Iterable[JobFile] = (),
    ) -> None:
        """把工作標記為成功，並記錄 zip 位置、下載結果與檔案清單。"""
        self._finish(
            job_id,
            JobStatus.SUCCEEDED,
            archive_key=archive_key,
            saved=saved,
            failures=failures,
            tweets_without_media=tweets_without_media,
            files=files,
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
        files: Iterable[JobFile] = (),
    ) -> None:
        """寫入工作的最終狀態。"""
        self._table.update_item(
            Key={"job_id": job_id},
            UpdateExpression=(
                "SET #status = :status, updated_at = :now, "
                "archive_key = :archive_key, saved = :saved, "
                "failures = :failures, "
                "tweets_without_media = :tweets_without_media, "
                "#error = :error, files = :files"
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
                ":files": [f.to_payload() for f in files],
            },
        )

    def create_selection(
        self, job_id: str, keys: Sequence[str], *, stale_after: timedelta
    ) -> tuple[Selection, bool]:
        """建立一組選取，等待 Worker 打包。

        同一組檔案已經在打包或打包好時直接沿用；先前失敗或逾時的會重新
        建立。

        Args:
            job_id: 工作 ID。
            keys: 選取的檔案。
            stale_after: 打包超過這段時間仍未完成即視為逾時。

        Returns:
            選取，以及是否為新建立（需要啟動 Worker）。

        Raises:
            SelectionLimitError: 這個工作的打包次數已達上限。
        """
        now = self._clock()
        selection = Selection(
            id=selection_id(keys),
            status=JobStatus.PENDING,
            keys=tuple(keys),
            created_at=now,
            updated_at=now,
        )
        errors = self._table.meta.client.exceptions
        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression="SET selections.#id = :selection",
                ConditionExpression=(
                    "size(selections) < :max AND ("
                    "attribute_not_exists(selections.#id) "
                    "OR selections.#id.#status = :failed "
                    "OR selections.#id.updated_at < :stale_before)"
                ),
                ExpressionAttributeNames={
                    "#id": selection.id,
                    "#status": "status",
                },
                ExpressionAttributeValues={
                    ":selection": _selection_item(selection),
                    ":max": MAX_SELECTIONS_PER_JOB,
                    ":failed": JobStatus.FAILED.value,
                    ":stale_before": (now - stale_after).isoformat(),
                },
            )
        except errors.ConditionalCheckFailedException:
            job = self.get(job_id)
            existing = job.selection(selection.id) if job else None
            if existing is None:
                raise SelectionLimitError from None
            return existing, False
        return selection, True

    def mark_selection_running(self, job_id: str, selection_id: str) -> bool:
        """把等待中的選取標記為打包中；不是等待中時回傳 ``False``。"""
        errors = self._table.meta.client.exceptions
        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression=(
                    "SET selections.#id.#status = :running, "
                    "selections.#id.updated_at = :now"
                ),
                ConditionExpression="selections.#id.#status = :pending",
                ExpressionAttributeNames={
                    "#id": selection_id,
                    "#status": "status",
                },
                ExpressionAttributeValues={
                    ":running": JobStatus.RUNNING.value,
                    ":pending": JobStatus.PENDING.value,
                    ":now": self._clock().isoformat(),
                },
            )
        except errors.ConditionalCheckFailedException:
            return False
        return True

    def finish_selection(
        self,
        job_id: str,
        selection_id: str,
        *,
        archive_key: str | None = None,
        error: str | None = None,
    ) -> None:
        """寫入選取的打包結果：有 ``archive_key`` 為成功，否則為失敗。"""
        status = JobStatus.SUCCEEDED if archive_key else JobStatus.FAILED
        self._table.update_item(
            Key={"job_id": job_id},
            UpdateExpression=(
                "SET selections.#id.#status = :status, "
                "selections.#id.updated_at = :now, "
                "selections.#id.archive_key = :archive_key, "
                "selections.#id.#error = :error"
            ),
            ExpressionAttributeNames={
                "#id": selection_id,
                "#status": "status",
                "#error": "error",
            },
            ExpressionAttributeValues={
                ":status": status.value,
                ":now": self._clock().isoformat(),
                ":archive_key": archive_key,
                ":error": error,
            },
        )


class SelectionLimitError(Exception):
    """這個工作的打包次數已達上限（:data:`MAX_SELECTIONS_PER_JOB`）。"""


def _selection_item(selection: Selection) -> dict[str, Any]:
    """把選取轉換成 DynamoDB 的 map。"""
    return {
        "status": selection.status.value,
        "keys": list(selection.keys),
        "created_at": selection.created_at.isoformat(),
        "updated_at": selection.updated_at.isoformat(),
        "archive_key": selection.archive_key,
        "error": selection.error,
    }


def _selection_from_item(
    selection_id: str, item: Mapping[str, Any]
) -> Selection:
    """把 DynamoDB 的 map 轉換成選取。"""
    return Selection(
        id=selection_id,
        status=JobStatus(item["status"]),
        keys=tuple(item.get("keys", [])),
        created_at=datetime.fromisoformat(item["created_at"]),
        updated_at=datetime.fromisoformat(item["updated_at"]),
        archive_key=item.get("archive_key"),
        error=item.get("error"),
    )


def _file_from_item(item: Mapping[str, Any]) -> JobFile:
    """把 DynamoDB 的 map 轉換成檔案；數字欄位會以 ``Decimal`` 傳回。"""
    duration = item.get("duration_ms")
    return JobFile(
        key=item["key"],
        type=item["type"],
        tweet_id=item["tweet_id"],
        size=int(item.get("size", 0)),
        thumbnail_url=item.get("thumbnail_url"),
        duration_ms=int(duration) if duration is not None else None,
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
        "files": [f.to_payload() for f in job.files],
        # 建立空的 map，之後才能以 selections.<id> 更新單一選取。
        "selections": {s.id: _selection_item(s) for s in job.selections},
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
        files=tuple(_file_from_item(f) for f in item.get("files", [])),
        selections=tuple(
            _selection_from_item(key, value)
            for key, value in sorted(item.get("selections", {}).items())
        ),
    )
