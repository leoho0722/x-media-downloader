"""邀請使用者：建立 Cognito 帳號並寄出邀請信。

邀請由管理員發出；使用者也可以在網頁申請（見 :mod:`invitation_requests`），
申請以「待核准」的狀態存在同一個資料表，管理員核准後才寄出、拒絕則標示為
「已拒絕」。

Cognito 內建的寄信功能每天有寄送上限。寄信前先確認今天的額度，額度用完時
把邀請排到隔天（配額時區的零點之後）寄送，由排程 Lambda 每小時寄出到期的
邀請；Cognito 回報額度已用完時（例如與本地計數的換日時間不同），一小時後
再重試。
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from botocore.exceptions import ClientError

from x_media_downloader.logger import get_logger
from x_media_downloader.serverless.jobs import Clock, utc_now
from x_media_downloader.serverless.usage import EmailBudget, Quota

logger = get_logger("invitations")
"""本模組的 logger。"""

EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
"""電子郵件地址的基本格式；詳細驗證交給 Cognito。"""

INVITATION_RETENTION = timedelta(days=30)
"""邀請紀錄保留的時間長度，到期後由 DynamoDB TTL 刪除。"""

RETRY_INTERVAL = timedelta(hours=1)
"""暫時無法寄出時，下次重試前等待的時間。"""

MAX_RETRY_ATTEMPTS = 5
"""Cognito 暫時性錯誤最多重試的次數；額度用完的排程不受此限。"""

RESENDABLE_STATUS = "FORCE_CHANGE_PASSWORD"
"""可以重寄邀請信的 Cognito 使用者狀態（還沒完成首次登入）。"""

RETRYABLE_ERRORS = frozenset(
    {
        "TooManyRequestsException",
        "InternalErrorException",
        "UnexpectedLambdaException",
        "InvalidLambdaResponseException",
        "UserLambdaValidationException",
    }
)
"""暫時性的 Cognito 錯誤，稍後重試可能成功。"""


class InvitationStatus(StrEnum):
    """邀請的狀態。"""

    SENT = "sent"
    """已寄出邀請信。"""

    QUEUED = "queued"
    """暫時無法寄出（例如今天的寄信額度已用完），已排程稍後寄送。"""

    EXISTS = "exists"
    """這個電子郵件已經完成註冊，不需要邀請。"""

    FAILED = "failed"
    """無法寄出，需要管理員確認後重新寄送。"""

    REQUESTED = "requested"
    """使用者在網頁申請，等待管理員核准。"""

    REJECTED = "rejected"
    """管理員拒絕了申請；紀錄保留期間，同一個電子郵件再申請不會列出。"""


@dataclass(frozen=True, slots=True)
class Invitation:
    """一筆邀請。"""

    email: str
    """受邀者的電子郵件（小寫）。"""

    status: InvitationStatus
    """目前狀態。"""

    invited_by: str
    """發出邀請或處理申請的管理員；使用者申請、還沒處理時為空字串。"""

    created_at: datetime
    """發出邀請（或使用者申請）的時間（UTC）。"""

    updated_at: datetime
    """最後更新時間（UTC）。"""

    expires_at: datetime
    """紀錄到期時間（UTC），到期後由 DynamoDB TTL 刪除。"""

    send_after: datetime | None = None
    """排程寄送的最早時間；只有排程中的邀請才有值。"""

    sent_at: datetime | None = None
    """寄出邀請信的時間；只有已寄出的邀請才有值。"""

    attempts: int = 0
    """嘗試寄送的次數。"""

    error: str | None = None
    """最近一次無法寄出的原因。"""

    def to_payload(self) -> dict[str, Any]:
        """轉換成 API 回應的 JSON 內容。"""
        return {
            "email": self.email,
            "status": self.status.value,
            "invited_by": self.invited_by,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "send_after": _isoformat(self.send_after),
            "sent_at": _isoformat(self.sent_at),
            "attempts": self.attempts,
            "error": self.error,
        }


class InvitationRepository:
    """以 DynamoDB 資料表存放邀請。

    資料表的 partition key 為 ``email``，並以 ``expires_at``（epoch 秒）作為
    TTL 屬性。邀請的數量不多，列表直接以 scan 取得。
    """

    def __init__(self, table: Any) -> None:
        """建立儲存庫。

        Args:
            table: boto3 的 DynamoDB ``Table`` 資源。
        """
        self._table = table

    def get(self, email: str) -> Invitation | None:
        """回傳指定電子郵件的邀請；不存在時回傳 ``None``。"""
        response = self._table.get_item(
            Key={"email": email}, ConsistentRead=True
        )
        item = response.get("Item")
        return _from_item(item) if item else None

    def save(self, invitation: Invitation) -> None:
        """新增或覆寫邀請。"""
        self._table.put_item(Item=_to_item(invitation))

    def list_recent(self, limit: int = 100) -> list[Invitation]:
        """回傳最近更新的邀請（新的在前）。"""
        invitations = [_from_item(item) for item in self._scan()]
        invitations.sort(key=lambda i: i.updated_at, reverse=True)
        return invitations[:limit]

    def list_due(self, now: datetime) -> list[Invitation]:
        """回傳已到寄送時間的排程邀請（先邀請的在前）。"""
        due = [
            invitation
            for invitation in map(_from_item, self._scan())
            if invitation.status is InvitationStatus.QUEUED
            and invitation.send_after is not None
            and invitation.send_after <= now
        ]
        due.sort(key=lambda i: (i.created_at, i.email))
        return due

    def _scan(self) -> Iterable[Mapping[str, Any]]:
        """逐頁讀取資料表的所有 item。"""
        kwargs: dict[str, Any] = {"ConsistentRead": True}
        while True:
            response = self._table.scan(**kwargs)
            yield from response.get("Items", [])
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                return
            kwargs["ExclusiveStartKey"] = last_key


class InviteOutcome(StrEnum):
    """向 Cognito 寄出一封邀請的結果。"""

    SENT = "sent"
    """已寄出（新帳號，或重寄給還沒完成首次登入的帳號）。"""

    EXISTS = "exists"
    """帳號已經完成註冊。"""

    QUOTA_EXCEEDED = "quota_exceeded"
    """Cognito 回報今天的寄信額度已用完。"""

    RETRY = "retry"
    """暫時性錯誤，稍後重試可能成功。"""

    FAILED = "failed"
    """無法寄出，重試也不會成功。"""


@dataclass(frozen=True, slots=True)
class InviteResult:
    """寄出一封邀請的結果。"""

    outcome: InviteOutcome
    """結果種類。"""

    error: str | None = None
    """無法寄出的原因。"""


class Inviter(Protocol):
    """建立帳號並寄出邀請信。"""

    def invite(self, email: str) -> InviteResult:
        """邀請 ``email``；已存在但還沒完成首次登入的帳號會重寄邀請信。"""
        ...


class CognitoInviter:
    """以 Cognito ``AdminCreateUser`` 建立帳號並寄出邀請信。"""

    def __init__(self, client: Any, user_pool_id: str) -> None:
        """建立邀請元件。

        Args:
            client: boto3 的 ``cognito-idp`` client。
            user_pool_id: Cognito User Pool ID。
        """
        self._client = client
        self._user_pool_id = user_pool_id

    def invite(self, email: str) -> InviteResult:
        """建立帳號並寄出邀請信；帳號已存在時改為重寄。"""
        try:
            self._client.admin_create_user(
                UserPoolId=self._user_pool_id,
                Username=email,
                UserAttributes=[
                    {"Name": "email", "Value": email},
                    {"Name": "email_verified", "Value": "true"},
                ],
                DesiredDeliveryMediums=["EMAIL"],
            )
        except ClientError as exc:
            if _error_code(exc) == "UsernameExistsException":
                return self._resend(email)
            return _classify(exc)
        return InviteResult(InviteOutcome.SENT)

    def _resend(self, email: str) -> InviteResult:
        """帳號還沒完成首次登入時重寄邀請信（會產生新的臨時密碼）。"""
        try:
            user = self._client.admin_get_user(
                UserPoolId=self._user_pool_id, Username=email
            )
            if user.get("UserStatus") != RESENDABLE_STATUS:
                return InviteResult(InviteOutcome.EXISTS)
            self._client.admin_create_user(
                UserPoolId=self._user_pool_id,
                Username=email,
                MessageAction="RESEND",
                DesiredDeliveryMediums=["EMAIL"],
            )
        except ClientError as exc:
            return _classify(exc)
        return InviteResult(InviteOutcome.SENT)


@dataclass(slots=True)
class _Batch:
    """同一批寄送的共用狀態。"""

    blocked_until: datetime | None = None
    """確定暫時寄不出去時，其餘邀請排程寄送的時間。"""


class InvitationService:
    """寄出邀請，並在寄信額度用完時排程到之後寄送。"""

    def __init__(
        self,
        repository: InvitationRepository,
        inviter: Inviter,
        budget: EmailBudget,
        *,
        clock: Clock = utc_now,
    ) -> None:
        """建立邀請服務。

        Args:
            repository: 邀請的儲存庫。
            inviter: 建立帳號並寄出邀請信的元件。
            budget: Cognito 的每日寄信額度。
            clock: 回傳目前時間的函式。
        """
        self._repository = repository
        self._inviter = inviter
        self._budget = budget
        self._clock = clock

    def invite(
        self, emails: Sequence[str], *, invited_by: str
    ) -> list[Invitation]:
        """依序邀請 ``emails``；今天的額度用完時，其餘的排到之後寄送。"""
        now = self._clock()
        batch = _Batch()
        return [
            self._deliver(
                email, invited_by=invited_by, created_at=now, batch=batch
            )
            for email in emails
        ]

    def send_due(self) -> list[Invitation]:
        """寄出已到寄送時間的排程邀請（先邀請的先寄）。"""
        batch = _Batch()
        return [
            self._deliver(
                queued.email,
                invited_by=queued.invited_by,
                created_at=queued.created_at,
                attempts=queued.attempts,
                batch=batch,
            )
            for queued in self._repository.list_due(self._clock())
        ]

    def recent(self, limit: int = 100) -> list[Invitation]:
        """回傳最近更新的邀請（新的在前）。"""
        return self._repository.list_recent(limit)

    def reject(
        self, emails: Sequence[str], *, rejected_by: str
    ) -> list[Invitation]:
        """拒絕使用者的申請；不是「待核准」的電子郵件會略過。

        拒絕的紀錄保留 :data:`INVITATION_RETENTION`，這段期間同一個電子郵件
        再申請不會列出；管理員仍然可以直接邀請。
        """
        now = self._clock()
        rejected = []
        for email in emails:
            invitation = self._repository.get(email)
            if (
                invitation is None
                or invitation.status is not InvitationStatus.REQUESTED
            ):
                continue
            invitation = replace(
                invitation,
                status=InvitationStatus.REJECTED,
                invited_by=rejected_by,
                updated_at=now,
                expires_at=now + INVITATION_RETENTION,
            )
            self._repository.save(invitation)
            rejected.append(invitation)
            logger.info("已拒絕邀請申請", email=email)
        return rejected

    def email_quota(self) -> Quota:
        """回傳今天的寄信額度狀態。"""
        return self._budget.status()

    def _deliver(
        self,
        email: str,
        *,
        invited_by: str,
        created_at: datetime,
        batch: _Batch,
        attempts: int = 0,
    ) -> Invitation:
        """寄出一封邀請，或在額度用完時排程，並保存結果。"""
        now = self._clock()
        base = Invitation(
            email=email,
            status=InvitationStatus.QUEUED,
            invited_by=invited_by,
            created_at=created_at,
            updated_at=now,
            expires_at=now + INVITATION_RETENTION,
            attempts=attempts,
        )
        if batch.blocked_until is None:
            quota = self._budget.status()
            if quota.remaining <= 0:
                batch.blocked_until = quota.resets_at
        if batch.blocked_until is not None:
            invitation = _queued(base, batch.blocked_until)
            logger.info(
                "今天的寄信額度已用完，排程寄送邀請",
                email=email,
                send_after=batch.blocked_until.isoformat(),
            )
            self._repository.save(invitation)
            return invitation

        result = self._inviter.invite(email)
        base = replace(base, attempts=attempts + 1)
        match result.outcome:
            case InviteOutcome.SENT:
                invitation = replace(
                    base, status=InvitationStatus.SENT, sent_at=now
                )
                logger.info("已寄出邀請", email=email)
            case InviteOutcome.EXISTS:
                invitation = replace(base, status=InvitationStatus.EXISTS)
                logger.info("帳號已經完成註冊，不需要邀請", email=email)
            case InviteOutcome.QUOTA_EXCEEDED:
                # 本地計數還有額度、Cognito 卻已用完（例如換日時間不同）：
                # 這一批其餘的邀請也一併排程，一小時後再試。
                batch.blocked_until = now + RETRY_INTERVAL
                invitation = _queued(base, batch.blocked_until)
                logger.warning(
                    "Cognito 回報寄信額度已用完，排程寄送邀請",
                    email=email,
                    send_after=batch.blocked_until.isoformat(),
                )
            case InviteOutcome.RETRY if base.attempts < MAX_RETRY_ATTEMPTS:
                invitation = replace(
                    _queued(base, now + RETRY_INTERVAL), error=result.error
                )
                logger.warning(
                    "暫時無法寄出邀請，稍後重試",
                    email=email,
                    reason=result.error,
                    attempts=base.attempts,
                )
            case _:
                invitation = replace(
                    base, status=InvitationStatus.FAILED, error=result.error
                )
                logger.error(
                    "無法寄出邀請",
                    email=email,
                    reason=result.error,
                    attempts=base.attempts,
                )
        self._repository.save(invitation)
        return invitation


def normalize_email(value: str) -> str:
    """去除空白並轉成小寫；User Pool 的帳號不分大小寫。"""
    return value.strip().lower()


def _queued(base: Invitation, send_after: datetime) -> Invitation:
    """回傳排程到 ``send_after`` 寄送的邀請。"""
    return replace(
        base,
        status=InvitationStatus.QUEUED,
        send_after=send_after,
        # 排程中的紀錄保留到預定寄送時間之後。
        expires_at=send_after + INVITATION_RETENTION,
    )


def _error_code(exc: ClientError) -> str:
    """回傳 AWS 錯誤代碼。"""
    return str(exc.response.get("Error", {}).get("Code", ""))


def _classify(exc: ClientError) -> InviteResult:
    """把 Cognito 的錯誤轉換成邀請結果。"""
    code = _error_code(exc)
    message = str(exc.response.get("Error", {}).get("Message", ""))
    if code == "LimitExceededException" or "email limit" in message.lower():
        return InviteResult(
            InviteOutcome.QUOTA_EXCEEDED, "今天的寄信額度已用完"
        )
    if code in RETRYABLE_ERRORS:
        return InviteResult(
            InviteOutcome.RETRY, f"Cognito 暫時無法處理（{code}）"
        )
    if code == "InvalidParameterException":
        return InviteResult(InviteOutcome.FAILED, "電子郵件地址無法使用")
    if code == "CodeDeliveryFailureException":
        return InviteResult(
            InviteOutcome.FAILED, "邀請信無法寄達，請確認電子郵件地址"
        )
    return InviteResult(InviteOutcome.FAILED, f"無法寄出邀請（{code}）")


def _isoformat(value: datetime | None) -> str | None:
    """把時間轉成 ISO 8601 字串；``None`` 維持 ``None``。"""
    return value.isoformat() if value else None


def _to_item(invitation: Invitation) -> dict[str, Any]:
    """把邀請轉換成 DynamoDB item。"""
    return {
        "email": invitation.email,
        "status": invitation.status.value,
        "invited_by": invitation.invited_by,
        "created_at": invitation.created_at.isoformat(),
        "updated_at": invitation.updated_at.isoformat(),
        "expires_at": int(invitation.expires_at.timestamp()),
        "send_after": _isoformat(invitation.send_after),
        "sent_at": _isoformat(invitation.sent_at),
        "attempts": invitation.attempts,
        "error": invitation.error,
    }


def _from_item(item: Mapping[str, Any]) -> Invitation:
    """把 DynamoDB item 轉換成邀請；數字欄位會以 ``Decimal`` 傳回。"""
    return Invitation(
        email=item["email"],
        status=InvitationStatus(item["status"]),
        invited_by=item.get("invited_by", ""),
        created_at=datetime.fromisoformat(item["created_at"]),
        updated_at=datetime.fromisoformat(item["updated_at"]),
        expires_at=datetime.fromtimestamp(int(item["expires_at"]), tz=UTC),
        send_after=_parse_time(item.get("send_after")),
        sent_at=_parse_time(item.get("sent_at")),
        attempts=int(item.get("attempts", 0)),
        error=item.get("error"),
    )


def _parse_time(value: str | None) -> datetime | None:
    """解析 ISO 8601 字串；空值回傳 ``None``。"""
    return datetime.fromisoformat(value) if value else None
