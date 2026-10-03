"""API Lambda：透過 API Gateway 建立與查詢下載工作。

路由（API Gateway REST API，Lambda proxy integration）：

- ``POST /api/jobs``：建立下載工作，body 為
  ``{"urls": ["https://x.com/..."], "include_quoted": false}``（與 CLI 的
  ``urls.json`` 相同，見 :mod:`download_request`）。
- ``GET /api/jobs/{job_id}``：查詢工作狀態；完成後附上媒體清單（這時還沒
  下載任何媒體）。
- ``POST /api/jobs/{job_id}/selections``：依媒體清單下載要的檔案並打包成
  zip（「全部下載」時為所有檔案），body 為
  ``{"keys": ["alice_100_image_1.jpg"]}``。
- ``GET /api/jobs/{job_id}/selections/{selection_id}``：查詢打包狀態；
  完成後附上 zip 下載連結。
- ``GET /api/quota``：查詢今天剩餘的下載工作數量，另外附上每個工作最多
  可包含的推文數（``max_tweets_per_job``，網頁以此決定網址輸入框的上限）。
- ``GET /api/passkeys``：查詢使用者是否已經註冊 Passkey；以
  ``X-Cognito-Access-Token`` 標頭帶入使用者的 access token（見
  :mod:`passkeys`），回應為 ``{"registered": true}``。
- ``/api/admin/*``：管理後台（限管理員，見 :mod:`admin_api`）。
- ``POST /api/invitation-requests``：申請邀請，body 為
  ``{"email": "someone@example.com"}``；**不需要登入**（見
  :mod:`invitation_requests`），管理員核准後才寄出邀請信。

所有請求都必須經由 CloudFront 轉送（帶有 ``X-Origin-Verify`` 標頭，見
:mod:`origin`），直接呼叫 API Gateway 的請求回應 403。

除了申請邀請，登入驗證由 API Gateway 的 Cognito authorizer 處理，使用者
身分從 ``requestContext.authorizer.claims`` 取得；每人只能查詢自己的工作，
且每日可建立的工作數量有上限。屬於 ``admins`` 群組的使用者是管理員。
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from x_media_downloader.download_request import (
    DownloadRequest,
    InvalidDownloadRequestError,
)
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
    client_ip,
    header,
    json_body,
    json_response,
    path_parameter,
    user_id,
)
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.invitation_requests import (
    DailyLimitError,
    InvitationRequestService,
    TooManyRequestsError,
)
from x_media_downloader.serverless.invitations import (
    EMAIL_PATTERN,
    normalize_email,
)
from x_media_downloader.serverless.jobs import (
    MAX_SELECTIONS_PER_JOB,
    Clock,
    Job,
    JobRepository,
    JobStatus,
    Selection,
    SelectionLimitError,
    utc_now,
)
from x_media_downloader.serverless.manifest import Manifest
from x_media_downloader.serverless.origin import OriginVerifier
from x_media_downloader.serverless.passkeys import (
    InvalidAccessTokenError,
    PasskeyDirectory,
    PasskeyLookupError,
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

SELECTION_ID_PATTERN = re.compile(r"[0-9a-f]{16}")
"""選取 ID 的格式（見 :func:`jobs.selection_id`）。"""

MANIFEST_EXPIRED_MESSAGE = "媒體清單已過期，請重新建立下載工作"
"""找不到媒體清單（已被 lifecycle 規則刪除）時的訊息。"""

ACCESS_TOKEN_HEADER = "X-Cognito-Access-Token"
"""``GET /api/passkeys`` 帶入使用者 access token 的請求標頭。"""

INVITATION_REQUESTS_RESOURCE = "/api/invitation-requests"
"""申請邀請的 API 路徑（不需要登入）。"""

ORIGIN_REJECTED_MESSAGE = "請透過網站使用這個服務"
"""請求沒有經過 CloudFront（直接呼叫 API Gateway）時的訊息。"""

REQUEST_RECEIVED_MESSAGE = (
    "已收到申請。管理員核准後，邀請信會寄到這個電子郵件，"
    "請留意信箱（包含垃圾郵件）。"
)
"""收到申請時的回應；不透露電子郵件是否已有帳號或已經申請過。"""


class WorkerLauncher(Protocol):
    """啟動 Worker 處理下載工作。"""

    def launch(self, job_id: str, selection_id: str | None = None) -> None:
        """以非同步方式開始處理 ``job_id``。

        有 ``selection_id`` 時改為打包使用者選取的檔案。
        """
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

    def launch(self, job_id: str, selection_id: str | None = None) -> None:
        """非同步呼叫 Worker Lambda。

        事件內容為 ``{"job_id": ...}``；打包選取的檔案時另外帶
        ``selection_id``。
        """
        event = {"job_id": job_id}
        if selection_id:
            event["selection_id"] = selection_id
        self._client.invoke(
            FunctionName=self._function_name,
            InvocationType="Event",
            Payload=json.dumps(event).encode(),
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
    """媒體清單與 zip 檔的儲存空間，也用來簽發 zip 下載連結。"""

    launcher: WorkerLauncher
    """啟動 Worker 的元件。"""

    passkeys: PasskeyDirectory
    """查詢使用者是否已經註冊 Passkey 的元件。"""

    invitation_requests: InvitationRequestService
    """接受使用者申請邀請的元件。"""

    origin: OriginVerifier
    """確認請求經由 CloudFront 轉送的元件。"""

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
        passkeys=aws.passkey_directory(),
        invitation_requests=aws.invitation_request_service(),
        origin=aws.origin_verifier(),
    )
    with log_context(aws_request_id=getattr(context, "aws_request_id", None)):
        return handle_request(event, dependencies)


def handle_request(
    event: Mapping[str, Any], dependencies: ApiDependencies
) -> Response:
    """確認請求來源與使用者身分後，依 HTTP 方法與路徑分派請求。"""
    method, resource = event.get("httpMethod"), event.get("resource")
    if not dependencies.origin.verify(event):
        # 不記錄標頭的值與來源 IP。
        logger.warning(
            "請求沒有經過 CloudFront", method=method, resource=resource
        )
        return json_response(403, {"message": ORIGIN_REJECTED_MESSAGE})

    if (method, resource) == ("POST", INVITATION_REQUESTS_RESOURCE):
        # 不需要登入；API Gateway 對這個路徑不驗證 token。
        try:
            return _request_invitation(event, dependencies)
        except ApiError as exc:
            return _error_response(exc)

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
                case ("POST", "/api/jobs/{job_id}/selections"):
                    return _create_selection(event, dependencies, user)
                case (
                    "GET",
                    "/api/jobs/{job_id}/selections/{selection_id}",
                ):
                    return _get_selection(event, dependencies, user)
                case ("GET", "/api/quota"):
                    return _get_quota(dependencies, user)
                case ("GET", "/api/passkeys"):
                    return _get_passkeys(event, dependencies)
                case (_, str() as path) if path.startswith(ADMIN_PREFIX):
                    return handle_admin(event, dependencies.admin, verified)
                case _:
                    logger.warning(
                        "找不到 API 路徑", method=method, resource=resource
                    )
                    return json_response(404, {"message": "找不到此 API 路徑"})
        except ApiError as exc:
            return _error_response(exc)


def _error_response(exc: ApiError) -> Response:
    """記錄並回應無法完成的請求。"""
    logger.warning("請求無法完成", status=exc.status_code, reason=str(exc))
    return json_response(exc.status_code, {"message": str(exc), **exc.details})


def _request_invitation(
    event: Mapping[str, Any], dependencies: ApiDependencies
) -> Response:
    """接受使用者的邀請申請；回應不透露電子郵件是否已有帳號。"""
    email = json_body(event).get("email")
    if not isinstance(email, str):
        raise BadRequestError("請輸入電子郵件（email）")
    email = normalize_email(email)
    if not EMAIL_PATTERN.fullmatch(email):
        raise BadRequestError("請輸入有效的電子郵件")
    try:
        outcome = dependencies.invitation_requests.submit(
            email, client_ip=client_ip(event)
        )
    except TooManyRequestsError as exc:
        raise ApiError(429, "申請次數太多，請一小時後再試") from exc
    except DailyLimitError as exc:
        raise ApiError(429, "今天的申請名額已滿，請明天再試") from exc
    logger.info("收到邀請申請", email=email, outcome=outcome.value)
    return json_response(202, {"message": REQUEST_RECEIVED_MESSAGE})


def _get_quota(dependencies: ApiDependencies, user: str) -> Response:
    """回應今天的配額與每個工作的推文上限（不會扣除配額）。"""
    quota = dependencies.usage.current(user)
    return json_response(
        200,
        {
            **quota.to_payload(),
            "max_tweets_per_job": dependencies.settings.max_tweets_per_job,
        },
    )


def _get_passkeys(
    event: Mapping[str, Any], dependencies: ApiDependencies
) -> Response:
    """回應使用者是否已經註冊 Passkey。

    access token 只用來呼叫 Cognito，不寫進 log。
    """
    access_token = header(event, ACCESS_TOKEN_HEADER)
    if not access_token:
        raise BadRequestError(f"缺少 {ACCESS_TOKEN_HEADER} 標頭")
    try:
        registered = dependencies.passkeys.has_passkey(access_token)
    except InvalidAccessTokenError as exc:
        raise ApiError(401, "登入已失效，請重新登入") from exc
    except PasskeyLookupError as exc:
        raise ApiError(502, "暫時無法查詢 Passkey，請稍後再試") from exc
    logger.debug("已查詢 Passkey", registered=registered)
    return json_response(200, {"registered": registered})


def _create_job(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """建立下載工作並啟動 Worker，回應 HTTP 202。"""
    try:
        request = DownloadRequest.from_payload(json_body(event))
    except InvalidDownloadRequestError as exc:
        raise BadRequestError(str(exc)) from exc
    include_quoted = request.include_quoted

    try:
        tweet_ids = parse_tweet_ids(request.urls)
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
    """回應工作狀態；成功的工作附上媒體清單，逾時的工作視為失敗。"""
    job = _owned_job(event, dependencies, user)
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
    elif job.status is JobStatus.SUCCEEDED:
        payload["media"] = _manifest(job, dependencies).to_payload()
    return json_response(200, payload)


def _owned_job(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Job:
    """回傳路徑中的工作；不存在、已過期或不是自己的工作時回應 404。

    別人的工作一律當作不存在，不透露它是否存在。DynamoDB 的 TTL 可能晚一點
    才刪除紀錄，因此過期的工作也視為不存在。
    """
    job_id = path_parameter(event, "job_id")
    job = None
    if JOB_ID_PATTERN.fullmatch(job_id):
        job = dependencies.repository.get(job_id)
    if (
        job is None
        or job.owner != user
        or dependencies.clock() >= job.expires_at
    ):
        logger.info("找不到下載工作", job_id=job_id)
        raise ApiError(404, "找不到此下載工作")
    return job


def _create_selection(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """把要下載的檔案交給 Worker 下載並打包成 zip，回應 HTTP 202。

    「全部下載」與「下載選取的檔案」都走這裡；檔案必須在媒體清單中。同一組
    檔案已經在打包或打包好時直接沿用，不會重複下載。
    """
    job = _owned_job(event, dependencies, user)
    if job.status is not JobStatus.SUCCEEDED:
        raise ApiError(409, "下載工作還沒完成，無法打包檔案")
    keys = json_body(event).get("keys")
    if (
        not isinstance(keys, list)
        or not keys
        or not all(isinstance(key, str) for key in keys)
    ):
        raise BadRequestError("請選取至少一個檔案（keys）")
    known = _manifest(job, dependencies).files
    unknown = [key for key in dict.fromkeys(keys) if key not in known]
    if unknown:
        raise BadRequestError(
            f"找不到這些檔案：{'、'.join(unknown)}", invalid=unknown
        )
    # 依媒體清單的順序排列，同一組檔案得到相同的選取 ID。
    selected = set(keys)
    ordered = [key for key in known if key in selected]

    stale_after = timedelta(seconds=dependencies.settings.job_stale_seconds)
    try:
        selection, created = dependencies.repository.create_selection(
            job.id, ordered, stale_after=stale_after
        )
    except SelectionLimitError as exc:
        raise ApiError(
            429, f"每個下載工作最多只能打包 {MAX_SELECTIONS_PER_JOB} 次"
        ) from exc
    if created:
        try:
            dependencies.launcher.launch(job.id, selection.id)
        except Exception:
            logger.exception("無法開始打包", selection_id=selection.id)
            dependencies.repository.finish_selection(
                job.id, selection.id, error="無法開始打包"
            )
            return json_response(500, {"message": "無法開始打包，請稍後再試"})
        logger.info(
            "已建立選取",
            job_id=job.id,
            selection_id=selection.id,
            files=len(ordered),
        )
    return json_response(202, _selection_payload(job, selection, dependencies))


def _get_selection(
    event: Mapping[str, Any], dependencies: ApiDependencies, user: str
) -> Response:
    """回應選取的打包狀態；完成後附上新簽發的 zip 下載連結。"""
    job = _owned_job(event, dependencies, user)
    selection_id = path_parameter(event, "selection_id")
    selection = (
        job.selection(selection_id)
        if SELECTION_ID_PATTERN.fullmatch(selection_id)
        else None
    )
    if selection is None:
        raise ApiError(404, "找不到這次打包")
    return json_response(200, _selection_payload(job, selection, dependencies))


def _selection_payload(
    job: Job, selection: Selection, dependencies: ApiDependencies
) -> dict[str, Any]:
    """把選取轉換成回應的 JSON 內容；逾時的視為失敗。"""
    payload: dict[str, Any] = {
        "selection_id": selection.id,
        "status": selection.status.value,
        "files": len(selection.keys),
        "saved": selection.saved,
        "failures": [failure.to_payload() for failure in selection.failures],
        "created_at": selection.created_at.isoformat(),
        "updated_at": selection.updated_at.isoformat(),
        "error": selection.error,
        "progress": (
            selection.progress.to_payload() if selection.progress else None
        ),
    }
    now = dependencies.clock()
    stale_after = timedelta(seconds=dependencies.settings.job_stale_seconds)
    if (
        not selection.status.is_finished
        and now - selection.updated_at > stale_after
    ):
        logger.warning("打包逾時", selection_id=selection.id)
        payload["status"] = JobStatus.FAILED.value
        payload["error"] = "打包逾時"
    elif selection.status is JobStatus.SUCCEEDED and selection.archive_key:
        expires_in = dependencies.settings.download_url_expires
        payload["download_url"] = dependencies.archives.download_url(
            selection.archive_key,
            filename=_archive_filename(job, selection),
            expires_in=expires_in,
        )
        payload["download_expires_at"] = (
            now + timedelta(seconds=expires_in)
        ).isoformat()
    return payload


def _archive_filename(job: Job, selection: Selection) -> str:
    """回傳 zip 的下載檔名；只選取部分檔案時註明檔案數。"""
    name = f"x-media-{job.created_at:%Y%m%d-%H%M%S}"
    if len(selection.keys) < job.media_count:
        name += f"-selected-{len(selection.keys)}"
    return f"{name}.zip"


def _manifest(job: Job, dependencies: ApiDependencies) -> Manifest:
    """讀取工作的媒體清單；已被刪除時回應 410。"""
    manifest = dependencies.archives.get_manifest(job.id)
    if manifest is None:
        logger.warning("找不到媒體清單", job_id=job.id)
        raise ApiError(410, MANIFEST_EXPIRED_MESSAGE)
    return manifest


def _job_payload(job: Job) -> dict[str, Any]:
    """把工作轉換成回應的 JSON 內容。"""
    return {
        "job_id": job.id,
        "status": job.status.value,
        "tweet_ids": list(job.tweet_ids),
        "include_quoted": job.include_quoted,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "expires_at": job.expires_at.isoformat(),
        "media_count": job.media_count,
        "failures": [
            {"tweet_id": f.tweet_id, "reason": f.reason} for f in job.failures
        ],
        "tweets_without_media": list(job.tweets_without_media),
        "error": job.error,
    }
