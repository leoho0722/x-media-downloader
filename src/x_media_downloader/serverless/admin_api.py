"""管理後台的 API（限 ``admins`` 群組）。

路由：

- ``GET /api/admin/invitations``：最近的邀請與今天的寄信額度。
- ``POST /api/admin/invitations``：邀請使用者，body 為
  ``{"emails": ["someone@example.com"]}``；核准使用者的申請也使用這個路徑。
- ``POST /api/admin/invitations/reject``：拒絕使用者的申請，body 同上；
  不是「待核准」的電子郵件會略過。
- ``GET /api/admin/users``：所有使用者。
- ``POST /api/admin/users/{user_id}/actions``：對使用者執行操作，body 為
  ``{"action": "disable"}``（見 :class:`UserAction`）。
- ``GET /api/admin/usage``：今天每位使用者的下載工作數量與寄信額度。
- ``GET /api/admin/credentials/x-api``：X API Bearer Token 的狀態。
- ``PUT /api/admin/credentials/x-api``：更換 token，body 為
  ``{"token": "..."}``。
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from x_media_downloader.logger import get_logger
from x_media_downloader.serverless.apigw import (
    BadRequestError,
    Response,
    json_body,
    json_response,
    path_parameter,
    user_id,
)
from x_media_downloader.serverless.credentials import BearerTokenStore
from x_media_downloader.serverless.invitations import (
    EMAIL_PATTERN,
    InvitationService,
    InvitationStatus,
    normalize_email,
)
from x_media_downloader.serverless.usage import UsageRepository
from x_media_downloader.serverless.users import (
    ADMIN_GROUP,
    UserAction,
    UserDirectory,
)

logger = get_logger("admin")
"""本模組的 logger。"""

ADMIN_PREFIX = "/api/admin/"
"""管理後台 API 的路徑前綴。"""

MAX_INVITES_PER_REQUEST = 10
"""每次最多邀請的人數，讓請求在 API Gateway 的逾時內完成。"""

DELETED_USER_LABEL = "（已刪除的帳號）"
"""用量紀錄中找不到對應帳號時顯示的名稱。"""


@dataclass(frozen=True, slots=True)
class AdminDependencies:
    """管理後台 API 需要的元件。"""

    invitations: InvitationService
    """邀請使用者的服務。"""

    users: UserDirectory
    """Cognito 使用者目錄。"""

    usage: UsageRepository
    """每人每日用量的儲存庫。"""

    credentials: BearerTokenStore
    """X API Bearer Token 的存放區。"""


def is_admin(claims: Mapping[str, Any]) -> bool:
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


def handle_admin(
    event: Mapping[str, Any],
    dependencies: AdminDependencies,
    claims: Mapping[str, Any],
) -> Response:
    """確認是管理員後，依 HTTP 方法與路徑分派後台請求。

    Raises:
        ApiError: 請求內容不正確或操作失敗，由呼叫端轉成回應。
    """
    method, resource = event.get("httpMethod"), event.get("resource")
    if not is_admin(claims):
        logger.warning(
            "非管理員嘗試使用管理後台", method=method, resource=resource
        )
        return json_response(403, {"message": "只有管理員可以使用管理後台"})
    match (method, resource):
        case ("GET", "/api/admin/invitations"):
            return _list_invitations(dependencies)
        case ("POST", "/api/admin/invitations"):
            return _create_invitations(event, dependencies, claims)
        case ("POST", "/api/admin/invitations/reject"):
            return _reject_invitations(event, dependencies, claims)
        case ("GET", "/api/admin/users"):
            users = dependencies.users.list_users()
            return json_response(
                200, {"users": [user.to_payload() for user in users]}
            )
        case ("POST", "/api/admin/users/{user_id}/actions"):
            return _user_action(event, dependencies, claims)
        case ("GET", "/api/admin/usage"):
            return _usage(dependencies)
        case ("GET", "/api/admin/credentials/x-api"):
            status = dependencies.credentials.status()
            return json_response(200, status.to_payload())
        case ("PUT", "/api/admin/credentials/x-api"):
            token = json_body(event).get("token")
            if not isinstance(token, str):
                raise BadRequestError("請提供新的 Bearer Token（token）")
            status = dependencies.credentials.update(token)
            return json_response(200, status.to_payload())
        case _:
            logger.warning("找不到 API 路徑", method=method, resource=resource)
            return json_response(404, {"message": "找不到此 API 路徑"})


def _list_invitations(dependencies: AdminDependencies) -> Response:
    """回應最近的邀請與今天的寄信額度。"""
    service = dependencies.invitations
    return json_response(
        200,
        {
            "invitations": [i.to_payload() for i in service.recent()],
            "email_quota": service.email_quota().to_payload(),
        },
    )


def _emails(event: Mapping[str, Any], *, action: str) -> list[str]:
    """讀取 body 的 ``emails``：去除空白與重複（保留順序）並驗證格式。

    ``action`` 是錯誤訊息中的動作，例如「邀請」。

    Raises:
        BadRequestError: 沒有電子郵件、格式不正確，或超過每次的人數上限。
    """
    emails = json_body(event).get("emails")
    if (
        not isinstance(emails, list)
        or not all(isinstance(email, str) for email in emails)
        or not any(email.strip() for email in emails)
    ):
        raise BadRequestError("請提供至少一個電子郵件（emails）")
    normalized = list(
        dict.fromkeys(filter(None, map(normalize_email, emails)))
    )
    invalid = [e for e in normalized if not EMAIL_PATTERN.fullmatch(e)]
    if invalid:
        raise BadRequestError(
            f"不是有效的電子郵件：{'、'.join(invalid)}", invalid=invalid
        )
    if len(normalized) > MAX_INVITES_PER_REQUEST:
        raise BadRequestError(f"每次最多{action} {MAX_INVITES_PER_REQUEST} 位")
    return normalized


def _admin_name(claims: Mapping[str, Any]) -> str:
    """回傳管理員的名稱（電子郵件，沒有時為 ``sub``）。"""
    return str(claims.get("email") or claims.get("sub"))


def _create_invitations(
    event: Mapping[str, Any],
    dependencies: AdminDependencies,
    claims: Mapping[str, Any],
) -> Response:
    """邀請使用者；今天的寄信額度用完時，其餘的排到之後寄送。"""
    normalized = _emails(event, action="邀請")
    service = dependencies.invitations
    invitations = service.invite(normalized, invited_by=_admin_name(claims))
    logger.info(
        "已處理邀請",
        count=len(invitations),
        sent=sum(i.status is InvitationStatus.SENT for i in invitations),
        queued=sum(i.status is InvitationStatus.QUEUED for i in invitations),
    )
    return json_response(
        200,
        {
            "invitations": [i.to_payload() for i in invitations],
            "email_quota": service.email_quota().to_payload(),
        },
    )


def _reject_invitations(
    event: Mapping[str, Any],
    dependencies: AdminDependencies,
    claims: Mapping[str, Any],
) -> Response:
    """拒絕使用者的申請；不是「待核准」的電子郵件會略過。"""
    rejected = dependencies.invitations.reject(
        _emails(event, action="拒絕"), rejected_by=_admin_name(claims)
    )
    logger.info("已處理拒絕申請", count=len(rejected))
    return json_response(
        200, {"invitations": [i.to_payload() for i in rejected]}
    )


def _user_action(
    event: Mapping[str, Any],
    dependencies: AdminDependencies,
    claims: Mapping[str, Any],
) -> Response:
    """對使用者執行操作。"""
    target = path_parameter(event, "user_id")
    action = json_body(event).get("action")
    if action not in set(UserAction):
        raise BadRequestError("不支援這個操作（action）")
    user_action = UserAction(action)
    message = dependencies.users.perform(
        target, user_action, actor=user_id(claims) or ""
    )
    return json_response(200, {"message": message})


def _usage(dependencies: AdminDependencies) -> Response:
    """回應今天每位使用者的下載工作數量與寄信額度。"""
    today = dependencies.usage.today()
    users = dependencies.users.list_users()
    emails = {user.sub: user.email for user in users}
    subs = [*emails, *(s for s in today.counts if s not in emails)]
    # 用得多的在前；數量相同時依電子郵件排序。
    subs.sort(
        key=lambda s: (
            -today.counts.get(s, 0),
            emails.get(s, DELETED_USER_LABEL),
        )
    )
    rows = [
        {
            "user_id": sub,
            "email": emails.get(sub, DELETED_USER_LABEL),
            "used": today.counts.get(sub, 0),
            "remaining": max(today.limit - today.counts.get(sub, 0), 0),
        }
        for sub in subs
    ]
    return json_response(
        200,
        {
            "date": today.day,
            "resets_at": today.resets_at.isoformat(),
            "daily_job_limit": today.limit,
            "total_jobs": sum(today.counts.values()),
            "active_users": len(today.counts),
            "users": rows,
            "email_quota": dependencies.invitations.email_quota().to_payload(),
        },
    )
