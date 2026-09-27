"""API Lambda：透過 API Gateway 建立與查詢下載工作。

路由（API Gateway REST API，Lambda proxy integration）：

- ``POST /api/jobs``：建立下載工作，body 為
  ``{"urls": ["https://x.com/..."], "include_quoted": false}``。
- ``GET /api/jobs/{job_id}``：查詢工作狀態；完成後附上 zip 下載連結。
- ``GET /api/quota``：查詢今天剩餘的下載工作數量。
- ``GET /api/invitations``：列出最近的邀請與今天的寄信額度（限管理員）。
- ``POST /api/invitations``：邀請使用者，body 為
  ``{"emails": ["someone@example.com"]}``（限管理員）。

登入驗證由 API Gateway 的 Cognito authorizer 處理，使用者身分從
``requestContext.authorizer.claims`` 取得；每人只能查詢自己的工作，
且每日可建立的工作數量有上限。屬於 ``admins`` 群組的使用者是管理員。
"""

import base64
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from x_media_downloader.errors import InvalidTweetReferenceError
from x_media_downloader.logger import get_logger, log_context
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.invitations import (
    EMAIL_PATTERN,
    InvitationService,
    InvitationStatus,
    normalize_email,
)
from x_media_downloader.serverless.jobs import (
    Clock,
    Job,
    JobRepository,
    JobStatus,
    utc_now,
)
from x_media_downloader.serverless.usage import (
    QuotaExceededError,
    UsageRepository,
)
from x_media_downloader.tweet_url import parse_tweet_ids

logger = get_logger("api")
"""本模組的 logger。"""

JOB_ID_PATTERN = re.compile(r"[0-9a-f]{32}")
"""工作 ID 的格式（UUID4 的十六進位字串）。"""

ADMIN_GROUP = "admins"
"""管理員所屬的 Cognito 群組；需與 SAM template 的 AdminGroup 一致。"""

MAX_INVITES_PER_REQUEST = 10
"""每次最多邀請的人數，讓請求在 API Gateway 的逾時內完成。"""

RESPONSE_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
}
"""所有 API 回應共用的 HTTP 標頭。"""

type Response = dict[str, Any]
"""API Gateway Lambda proxy integration 的回應格式。"""


class WorkerLauncher(Protocol):
    """啟動 Worker 處理下載工作。"""

    def launch(self, job_id: str) -> None:
        """以非同步方式開始處理 ``job_id``。"""
        ...


class LambdaWorkerLauncher:
    """以非同步呼叫（``InvocationType=Event``）啟動 Worker Lambda。"""

    def __init__(self, lambda_client: Any, function_name: str) -> None:
        """建立啟動器。

        Args:
            lambda_client: boto3 的 Lambda client。
            function_name: Worker Lambda 的函式名稱或 ARN。
        """
        self._client = lambda_client
        self._function_name = function_name

    def launch(self, job_id: str) -> None:
        """非同步呼叫 Worker Lambda，事件內容為 ``{"job_id": ...}``。"""
        self._client.invoke(
            FunctionName=self._function_name,
            InvocationType="Event",
            Payload=json.dumps({"job_id": job_id}).encode(),
        )


@dataclass(frozen=True, slots=True)
class ApiDependencies:
    """API 處理請求時需要的元件。"""

    settings: ServerlessSettings
    """Lambda 設定。"""

    repository: JobRepository
    """下載工作的儲存庫。"""

    usage: UsageRepository
    """每人每日用量的儲存庫。"""

    invitations: InvitationService
    """邀請使用者的服務。"""

    archives: ArchiveStore
    """zip 檔的儲存空間，用來簽發下載連結。"""

    launcher: WorkerLauncher
    """啟動 Worker 的元件。"""

    clock: Clock = utc_now
    """回傳目前時間的函式。"""


class BadRequestError(Exception):
    """請求內容不正確，回應 HTTP 400。"""

    def __init__(self, message: str, **details: Any) -> None:
        """建立錯誤。

        Args:
            message: 顯示給使用者的錯誤訊息。
            details: 附加在回應中的其他欄位。
        """
        super().__init__(message)
        self.details = details
        """附加在回應中的其他欄位。"""


def handler(event: Mapping[str, Any], context: object) -> Response:
    """Lambda 進入點。"""
    aws.setup_logging()
    config = aws.settings()
    if not config.worker_function:
        raise RuntimeError("未設定 XMD_WORKER_FUNCTION")
    dependencies = ApiDependencies(
        settings=config,
        repository=aws.job_repository(),
        usage=aws.usage_repository(),
        invitations=aws.invitation_service(),
        archives=aws.archive_store(),
        launcher=LambdaWorkerLauncher(
            aws.lambda_client(), config.worker_function
        ),
    )
    with log_context(aws_request_id=getattr(context, "aws_request_id", None)):
        return handle_request(event, dependencies)


def handle_request(
    event: Mapping[str, Any], dependencies: ApiDependencies
) -> Response:
    """確認使用者身分後，依 HTTP 方法與路徑分派請求。"""
    method, resource = event.get("httpMethod"), event.get("resource")
    claims = _claims(event)
    user = _user_id(claims)
    if user is None:
        # 正常情況下 Cognito authorizer 會先擋下未登入的請求。
        logger.warning("請求沒有使用者身分", method=method, resource=resource)
        return _response(401, {"message": "請先登入"})

    with log_context(user=user):
        logger.debug("收到 API 請求", method=method, resource=resource)
        try:
            match (method, resource):
                case ("POST", "/api/jobs"):
                    return _create_job(event, dependencies, user)
                case ("GET", "/api/jobs/{job_id}"):
                    return _get_job(event, dependencies, user)
                case ("GET", "/api/quota"):
                    quota = dependencies.usage.current(user)
                    return _response(200, quota.to_payload())
                case ("GET" | "POST", "/api/invitations"):
                    return _handle_invitations(event, dependencies, claims)
                case _:
                    logger.warning(
                        "找不到 API 路徑", method=method, resource=resource
                    )
                    return _response(404, {"message": "找不到此 API 路徑"})
        except BadRequestError as exc:
            logger.warning("請求內容不正確", reason=str(exc))
            return _response(400, {"message": str(exc), **exc.details})


def _claims(event: Mapping[str, Any]) -> Mapping[str, Any]:
    """取出 Cognito authorizer 驗證過的 ID token claims。"""
    context = event.get("requestContext") or {}
    claims = (context.get("authorizer") or {}).get("claims")
    return claims if isinstance(claims, Mapping) else {}


def _user_id(claims: Mapping[str, Any]) -> str | None:
    """從 claims 取出使用者 ID（``sub``）。"""
    sub = claims.get("sub")
    return sub if isinstance(sub, str) and sub else None


def _is_admin(claims: Mapping[str, Any]) -> bool:
    """使用者是否屬於管理員群組。

    ``cognito:groups`` 經 API Gateway 傳入時是字串（例如 ``admins`` 或
    ``[admins other]``），直接呼叫時則可能是清單，兩種格式都接受。
    """
    groups = claims.get("cognito:groups")
    if isinstance(groups, str):
        names = re.split(r"[\s,]+", groups.strip("[]"))
    elif isinstance(groups, list):
        names = [str(group) for group in groups]
    else:
        names = []
    return ADMIN_GROUP in names


def _create_job(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """建立下載工作並啟動 Worker，回應 HTTP 202。"""
    body = _json_body(event)
    urls = body.get("urls")
    if (
        not isinstance(urls, list)
        or not urls
        or not all(isinstance(url, str) for url in urls)
    ):
        raise BadRequestError("請提供至少一個推文網址（urls）")
    include_quoted = body.get("include_quoted", False)
    if not isinstance(include_quoted, bool):
        raise BadRequestError("include_quoted 必須是布林值")

    try:
        tweet_ids = parse_tweet_ids(urls)
    except InvalidTweetReferenceError as exc:
        raise BadRequestError(str(exc), invalid=list(exc.values)) from exc
    limit = dependencies.settings.max_tweets_per_job
    if len(tweet_ids) > limit:
        raise BadRequestError(f"每個工作最多 {limit} 則推文")

    try:
        quota = dependencies.usage.consume(user)
    except QuotaExceededError as exc:
        logger.warning("已達每日下載工作上限", limit=exc.quota.limit)
        return _response(
            429, {"message": str(exc), "quota": exc.quota.to_payload()}
        )

    job = dependencies.repository.create(
        tweet_ids, include_quoted=include_quoted, owner=user
    )
    try:
        dependencies.launcher.launch(job.id)
    except Exception:
        logger.exception("無法啟動下載工作", job_id=job.id)
        dependencies.repository.mark_failed(job.id, "無法啟動下載工作")
        dependencies.usage.refund(user)
        return _response(500, {"message": "無法啟動下載工作，請稍後再試"})
    logger.info(
        "已建立下載工作",
        job_id=job.id,
        tweets=len(tweet_ids),
        include_quoted=include_quoted,
        remaining=quota.remaining,
    )
    return _response(202, {**_job_payload(job), "quota": quota.to_payload()})


def _get_job(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """回應工作狀態；成功的工作會附上新簽發的 zip 下載連結。"""
    job_id = (event.get("pathParameters") or {}).get("job_id", "")
    job = None
    if JOB_ID_PATTERN.fullmatch(job_id):
        job = dependencies.repository.get(job_id)
    # 別人的工作一律當作不存在，不透露它是否存在。
    if job is None or job.owner != user:
        logger.info("找不到下載工作", job_id=job_id)
        return _response(404, {"message": "找不到此下載工作"})
    logger.debug("查詢下載工作", job_id=job.id, status=job.status.value)

    now = dependencies.clock()
    stale_after = timedelta(seconds=dependencies.settings.job_stale_seconds)
    payload = _job_payload(job)
    if not job.status.is_finished and now - job.updated_at > stale_after:
        # Worker 超過執行上限仍未回報結果，視為逾時失敗。
        logger.warning(
            "下載工作逾時",
            job_id=job.id,
            status=job.status.value,
            updated_at=job.updated_at.isoformat(),
        )
        payload["status"] = JobStatus.FAILED.value
        payload["error"] = "下載工作逾時"
    elif job.status is JobStatus.SUCCEEDED and job.archive_key:
        expires_in = dependencies.settings.download_url_expires
        payload["download_url"] = dependencies.archives.download_url(
            job.archive_key,
            filename=f"x-media-{job.created_at:%Y%m%d-%H%M%S}.zip",
            expires_in=expires_in,
        )
        payload["download_expires_at"] = (
            now + timedelta(seconds=expires_in)
        ).isoformat()
    return _response(200, payload)


def _handle_invitations(
    event: Mapping[str, Any],
    dependencies: ApiDependencies,
    claims: Mapping[str, Any],
) -> Response:
    """確認是管理員後，列出或建立邀請。"""
    method = event.get("httpMethod")
    if not _is_admin(claims):
        logger.warning("非管理員嘗試使用邀請功能", method=method)
        return _response(403, {"message": "只有管理員可以邀請使用者"})
    if method == "POST":
        return _create_invitations(event, dependencies, claims)
    return _list_invitations(dependencies)


def _list_invitations(dependencies: ApiDependencies) -> Response:
    """回應最近的邀請與今天的寄信額度。"""
    service = dependencies.invitations
    return _response(
        200,
        {
            "invitations": [i.to_payload() for i in service.recent()],
            "email_quota": service.email_quota().to_payload(),
        },
    )


def _create_invitations(
    event: Mapping[str, Any],
    dependencies: ApiDependencies,
    claims: Mapping[str, Any],
) -> Response:
    """邀請使用者；今天的寄信額度用完時，其餘的排到之後寄送。"""
    emails = _json_body(event).get("emails")
    if (
        not isinstance(emails, list)
        or not all(isinstance(email, str) for email in emails)
        or not any(email.strip() for email in emails)
    ):
        raise BadRequestError("請提供至少一個電子郵件（emails）")
    # 去除空白與重複，保留輸入順序。
    normalized = list(
        dict.fromkeys(filter(None, map(normalize_email, emails)))
    )
    invalid = [e for e in normalized if not EMAIL_PATTERN.fullmatch(e)]
    if invalid:
        raise BadRequestError(
            f"不是有效的電子郵件：{'、'.join(invalid)}", invalid=invalid
        )
    if len(normalized) > MAX_INVITES_PER_REQUEST:
        raise BadRequestError(f"每次最多邀請 {MAX_INVITES_PER_REQUEST} 位")

    inviter = str(claims.get("email") or claims.get("sub"))
    service = dependencies.invitations
    invitations = service.invite(normalized, invited_by=inviter)
    logger.info(
        "已處理邀請",
        count=len(invitations),
        sent=sum(i.status is InvitationStatus.SENT for i in invitations),
        queued=sum(i.status is InvitationStatus.QUEUED for i in invitations),
    )
    return _response(
        200,
        {
            "invitations": [i.to_payload() for i in invitations],
            "email_quota": service.email_quota().to_payload(),
        },
    )


def _json_body(event: Mapping[str, Any]) -> dict[str, Any]:
    """解析請求的 JSON body。"""
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise BadRequestError("請求內容必須是 JSON") from exc
    if not isinstance(body, dict):
        raise BadRequestError("請求內容必須是 JSON 物件")
    return body


def _job_payload(job: Job) -> dict[str, Any]:
    """把工作轉換成回應的 JSON 內容。"""
    return {
        "job_id": job.id,
        "status": job.status.value,
        "tweet_ids": list(job.tweet_ids),
        "include_quoted": job.include_quoted,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "saved": job.saved,
        "failures": [
            {"tweet_id": f.tweet_id, "reason": f.reason} for f in job.failures
        ],
        "tweets_without_media": list(job.tweets_without_media),
        "error": job.error,
    }


def _response(status_code: int, body: Mapping[str, Any]) -> Response:
    """建立 Lambda proxy integration 的回應。"""
    return {
        "statusCode": status_code,
        "headers": RESPONSE_HEADERS,
        "body": json.dumps(body, ensure_ascii=False),
    }
