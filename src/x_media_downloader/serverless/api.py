"""API Lambda：透過 API Gateway 建立與查詢下載工作。

路由（API Gateway REST API，Lambda proxy integration）：

- ``POST /api/jobs``：建立下載工作，body 為
  ``{"urls": ["https://x.com/..."], "include_quoted": false}``。
- ``GET /api/jobs/{job_id}``：查詢工作狀態；完成後附上 zip 下載連結。
- ``GET /api/quota``：查詢今天剩餘的下載工作數量。
- ``/api/admin/*``：管理後台（限管理員，見 :mod:`admin_api`）。

登入驗證由 API Gateway 的 Cognito authorizer 處理，使用者身分從
``requestContext.authorizer.claims`` 取得；每人只能查詢自己的工作，
且每日可建立的工作數量有上限。屬於 ``admins`` 群組的使用者是管理員。
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from x_media_downloader.errors import InvalidTweetReferenceError
from x_media_downloader.logger import get_logger, log_context
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.admin_api import (
    ADMIN_PREFIX,
    AdminDependencies,
    handle_admin,
)
from x_media_downloader.serverless.apigw import (
    ApiError,
    BadRequestError,
    Response,
    claims,
    json_body,
    json_response,
    path_parameter,
    user_id,
)
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.config import ServerlessSettings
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

    admin: AdminDependencies
    """管理後台需要的元件。"""

    archives: ArchiveStore
    """zip 檔的儲存空間，用來簽發下載連結。"""

    launcher: WorkerLauncher
    """啟動 Worker 的元件。"""

    clock: Clock = utc_now
    """回傳目前時間的函式。"""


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
        admin=AdminDependencies(
            invitations=aws.invitation_service(),
            users=aws.user_directory(),
            usage=aws.usage_repository(),
            credentials=aws.bearer_token_store(),
        ),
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
    verified = claims(event)
    user = user_id(verified)
    if user is None:
        # 正常情況下 Cognito authorizer 會先擋下未登入的請求。
        logger.warning("請求沒有使用者身分", method=method, resource=resource)
        return json_response(401, {"message": "請先登入"})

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
                    return json_response(200, quota.to_payload())
                case (_, str() as path) if path.startswith(ADMIN_PREFIX):
                    return handle_admin(event, dependencies.admin, verified)
                case _:
                    logger.warning(
                        "找不到 API 路徑", method=method, resource=resource
                    )
                    return json_response(404, {"message": "找不到此 API 路徑"})
        except ApiError as exc:
            logger.warning(
                "請求無法完成", status=exc.status_code, reason=str(exc)
            )
            return json_response(
                exc.status_code, {"message": str(exc), **exc.details}
            )


def _create_job(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """建立下載工作並啟動 Worker，回應 HTTP 202。"""
    body = json_body(event)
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
        return json_response(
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
        return json_response(500, {"message": "無法啟動下載工作，請稍後再試"})
    logger.info(
        "已建立下載工作",
        job_id=job.id,
        tweets=len(tweet_ids),
        include_quoted=include_quoted,
        remaining=quota.remaining,
    )
    return json_response(
        202, {**_job_payload(job), "quota": quota.to_payload()}
    )


def _get_job(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """回應工作狀態；成功的工作會附上新簽發的 zip 下載連結。"""
    job_id = path_parameter(event, "job_id")
    job = None
    if JOB_ID_PATTERN.fullmatch(job_id):
        job = dependencies.repository.get(job_id)
    # 別人的工作一律當作不存在，不透露它是否存在。
    if job is None or job.owner != user:
        logger.info("找不到下載工作", job_id=job_id)
        return json_response(404, {"message": "找不到此下載工作"})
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
    return json_response(200, payload)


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
