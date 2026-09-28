"""管理後台 API 的測試。"""

import json
from typing import Any

import pytest

from x_media_downloader.serverless.api import ApiDependencies, handle_request
from x_media_downloader.serverless.invitations import (
    InviteOutcome,
    InviteResult,
)
from x_media_downloader.serverless.usage import EmailBudget, UsageRepository

from .conftest import (
    ORIGIN_HEADERS,
    OTHER_USER,
    TOKEN_PARAMETER,
    USER,
    FakeClock,
    FakeCognitoIdp,
    FakeInviter,
)

TOKEN = "AAAAAAAAAAAAAAAAAAAAAMLheAAAAAAA0%2BuSeid%2BULvsea4JtiGRiSDSJSI"
"""測試用的 Bearer Token。"""


def _event(
    method: str,
    resource: str,
    body: Any = None,
    *,
    groups: str | None = "admins",
    user_id: str | None = None,
) -> dict[str, Any]:
    """建立後台 API 的事件；預設由管理員（USER）送出。"""
    claims = {"sub": USER, "email": "admin@example.com"}
    if groups is not None:
        claims["cognito:groups"] = groups
    return {
        "httpMethod": method,
        "resource": resource,
        "headers": ORIGIN_HEADERS,
        "pathParameters": {"user_id": user_id} if user_id else None,
        "body": None if body is None else json.dumps(body),
        "requestContext": {"authorizer": {"claims": claims}},
    }


def _call(
    dependencies: ApiDependencies, *args: Any, **kwargs: Any
) -> tuple[int, Any]:
    """送出請求並回傳狀態碼與 JSON 內容。"""
    response = handle_request(_event(*args, **kwargs), dependencies)
    return response["statusCode"], json.loads(response["body"])


def _action(
    dependencies: ApiDependencies, user_id: str, action: str
) -> tuple[int, Any]:
    """對使用者執行操作。"""
    return _call(
        dependencies,
        "POST",
        "/api/admin/users/{user_id}/actions",
        {"action": action},
        user_id=user_id,
    )


# ── 權限 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "resource"),
    [
        ("GET", "/api/admin/invitations"),
        ("POST", "/api/admin/invitations"),
        ("POST", "/api/admin/invitations/reject"),
        ("GET", "/api/admin/users"),
        ("POST", "/api/admin/users/{user_id}/actions"),
        ("GET", "/api/admin/usage"),
        ("GET", "/api/admin/credentials/x-api"),
        ("PUT", "/api/admin/credentials/x-api"),
    ],
)
@pytest.mark.parametrize("groups", [None, "users", "[users other]"])
def test_admin_api_requires_admin(
    dependencies: ApiDependencies,
    cognito_idp: FakeCognitoIdp,
    inviter: FakeInviter,
    method: str,
    resource: str,
    groups: str | None,
) -> None:
    status, body = _call(
        dependencies,
        method,
        resource,
        {"emails": ["a@example.com"], "action": "disable", "token": TOKEN},
        groups=groups,
        user_id=OTHER_USER,
    )

    assert status == 403
    assert body["message"] == "只有管理員可以使用管理後台"
    assert cognito_idp.calls == []
    assert inviter.invited == []


@pytest.mark.parametrize(
    "groups", ["admins", "[admins]", "[users admins]", "users,admins"]
)
def test_admin_group_claim_formats(
    dependencies: ApiDependencies, groups: str
) -> None:
    status, _ = _call(
        dependencies, "GET", "/api/admin/invitations", groups=groups
    )

    assert status == 200


def test_unknown_admin_route(dependencies: ApiDependencies) -> None:
    status, body = _call(dependencies, "DELETE", "/api/admin/users")

    assert status == 404
    assert body["message"] == "找不到此 API 路徑"


# ── 邀請管理 ──────────────────────────────────────────────


def test_create_invitations(
    dependencies: ApiDependencies, inviter: FakeInviter
) -> None:
    status, body = _call(
        dependencies,
        "POST",
        "/api/admin/invitations",
        {
            "emails": [
                " Alice@Example.com ",
                "bob@example.com",
                "",
                "alice@example.com",
            ]
        },
    )

    assert status == 200
    # 去除空白、轉成小寫並去除重複，保留輸入順序。
    assert inviter.invited == ["alice@example.com", "bob@example.com"]
    assert [i["status"] for i in body["invitations"]] == ["sent", "sent"]
    assert body["invitations"][0]["invited_by"] == "admin@example.com"
    assert body["email_quota"] == {
        "limit": 2,
        "used": 2,
        "remaining": 0,
        "resets_at": "2026-09-28T00:00:00+08:00",
    }


def test_create_invitations_queues_when_email_quota_used_up(
    dependencies: ApiDependencies, inviter: FakeInviter
) -> None:
    emails = ["a@example.com", "b@example.com", "c@example.com"]

    _, body = _call(
        dependencies, "POST", "/api/admin/invitations", {"emails": emails}
    )

    assert [i["status"] for i in body["invitations"]] == [
        "sent",
        "sent",
        "queued",
    ]
    assert body["invitations"][2]["send_after"] == "2026-09-28T00:00:00+08:00"
    assert inviter.invited == emails[:2]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "請提供至少一個電子郵件（emails）"),
        ({"emails": []}, "請提供至少一個電子郵件（emails）"),
        ({"emails": ["  "]}, "請提供至少一個電子郵件（emails）"),
        ({"emails": "a@example.com"}, "請提供至少一個電子郵件（emails）"),
        ({"emails": [1]}, "請提供至少一個電子郵件（emails）"),
        (
            {"emails": ["a@example.com", "not-an-email", "b@c"]},
            "不是有效的電子郵件：not-an-email、b@c",
        ),
        (
            {"emails": [f"u{i}@example.com" for i in range(11)]},
            "每次最多邀請 10 位",
        ),
    ],
)
def test_create_invitations_rejects_invalid_requests(
    dependencies: ApiDependencies,
    inviter: FakeInviter,
    body: dict[str, Any],
    message: str,
) -> None:
    status, response = _call(
        dependencies, "POST", "/api/admin/invitations", body
    )

    assert status == 400
    assert response["message"] == message
    assert inviter.invited == []


# ── 使用者的申請 ──────────────────────────────────────────


def _request(dependencies: ApiDependencies, email: str) -> None:
    """以使用者身分申請邀請。"""
    dependencies.invitation_requests.submit(email, client_ip="198.51.100.7")


def test_list_invitations_includes_requests(
    dependencies: ApiDependencies,
) -> None:
    _request(dependencies, "new@example.com")

    status, response = _call(dependencies, "GET", "/api/admin/invitations")

    assert status == 200
    [request] = response["invitations"]
    assert request["email"] == "new@example.com"
    assert request["status"] == "requested"
    assert request["invited_by"] == ""


def test_approve_request(
    dependencies: ApiDependencies, inviter: FakeInviter
) -> None:
    _request(dependencies, "new@example.com")

    status, response = _call(
        dependencies,
        "POST",
        "/api/admin/invitations",
        {"emails": ["new@example.com"]},
    )

    assert status == 200
    assert inviter.invited == ["new@example.com"]
    [invitation] = response["invitations"]
    assert invitation["status"] == "sent"
    assert invitation["invited_by"] == "admin@example.com"


def test_reject_requests(
    dependencies: ApiDependencies, inviter: FakeInviter
) -> None:
    _request(dependencies, "new@example.com")
    _request(dependencies, "other@example.com")

    status, response = _call(
        dependencies,
        "POST",
        "/api/admin/invitations/reject",
        {"emails": ["New@Example.com", "unknown@example.com"]},
    )

    assert status == 200
    [rejected] = response["invitations"]
    assert rejected["email"] == "new@example.com"
    assert rejected["status"] == "rejected"
    assert rejected["invited_by"] == "admin@example.com"
    assert inviter.invited == []
    _, listing = _call(dependencies, "GET", "/api/admin/invitations")
    statuses = {i["email"]: i["status"] for i in listing["invitations"]}
    assert statuses == {
        "new@example.com": "rejected",
        "other@example.com": "requested",
    }


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "請提供至少一個電子郵件（emails）"),
        ({"emails": ["not-an-email"]}, "不是有效的電子郵件：not-an-email"),
        (
            {"emails": [f"u{i}@example.com" for i in range(11)]},
            "每次最多拒絕 10 位",
        ),
    ],
)
def test_reject_requests_validates_emails(
    dependencies: ApiDependencies, body: dict[str, Any], message: str
) -> None:
    status, response = _call(
        dependencies, "POST", "/api/admin/invitations/reject", body
    )

    assert status == 400
    assert response["message"] == message


def test_list_invitations(
    dependencies: ApiDependencies, inviter: FakeInviter, clock: FakeClock
) -> None:
    inviter.results["b@example.com"] = InviteResult(
        InviteOutcome.FAILED, "電子郵件地址無法使用"
    )
    _call(
        dependencies,
        "POST",
        "/api/admin/invitations",
        {"emails": ["a@example.com"]},
    )
    clock.advance(60)
    _call(
        dependencies,
        "POST",
        "/api/admin/invitations",
        {"emails": ["b@example.com"]},
    )

    status, body = _call(dependencies, "GET", "/api/admin/invitations")

    assert status == 200
    # 最近更新的在前。
    assert [
        (i["email"], i["status"], i["error"]) for i in body["invitations"]
    ] == [
        ("b@example.com", "failed", "電子郵件地址無法使用"),
        ("a@example.com", "sent", None),
    ]
    assert body["email_quota"]["used"] == 1


# ── 使用者管理 ────────────────────────────────────────────


def test_list_users(dependencies: ApiDependencies) -> None:
    status, body = _call(dependencies, "GET", "/api/admin/users")

    assert status == 200
    # 三位使用者跨兩頁，依電子郵件排序。
    assert body["users"] == [
        {
            "id": USER,
            "sub": USER,
            "email": "admin@example.com",
            "status": "CONFIRMED",
            "enabled": True,
            "is_admin": True,
            "created_at": "2026-09-27T12:00:00+00:00",
            "updated_at": "2026-09-27T12:00:00+00:00",
        },
        {
            "id": OTHER_USER,
            "sub": OTHER_USER,
            "email": "bob@example.com",
            "status": "CONFIRMED",
            "enabled": True,
            "is_admin": False,
            "created_at": "2026-09-27T12:00:00+00:00",
            "updated_at": "2026-09-27T12:00:00+00:00",
        },
        {
            "id": "user-3",
            "sub": "user-3",
            "email": "carol@example.com",
            "status": "FORCE_CHANGE_PASSWORD",
            "enabled": True,
            "is_admin": False,
            "created_at": "2026-09-27T12:00:00+00:00",
            "updated_at": "2026-09-27T12:00:00+00:00",
        },
    ]


@pytest.mark.parametrize(
    ("action", "call", "message"),
    [
        ("disable", "admin_disable_user", "已停用 bob@example.com"),
        ("enable", "admin_enable_user", "已啟用 bob@example.com"),
        (
            "grant_admin",
            "admin_add_user_to_group",
            "已把 bob@example.com 設為管理員",
        ),
        (
            "revoke_admin",
            "admin_remove_user_from_group",
            "已取消 bob@example.com 的管理員身分",
        ),
        (
            "reset_password",
            "admin_reset_user_password",
            "已寄出重設密碼的驗證碼給 bob@example.com",
        ),
        (
            "sign_out",
            "admin_user_global_sign_out",
            "已讓 bob@example.com 在所有裝置登出，最長 1 小時內生效",
        ),
    ],
)
def test_user_actions(
    dependencies: ApiDependencies,
    cognito_idp: FakeCognitoIdp,
    action: str,
    call: str,
    message: str,
) -> None:
    status, body = _action(dependencies, OTHER_USER, action)

    assert status == 200
    assert body["message"] == message
    assert cognito_idp.calls == [(call, OTHER_USER)]


def test_user_actions_change_state(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    _action(dependencies, OTHER_USER, "disable")
    _action(dependencies, OTHER_USER, "grant_admin")

    _, body = _call(dependencies, "GET", "/api/admin/users")

    bob = next(u for u in body["users"] if u["id"] == OTHER_USER)
    assert bob["enabled"] is False
    assert bob["is_admin"] is True


@pytest.mark.parametrize(
    ("action", "message"),
    [
        ("disable", "不能停用自己的帳號"),
        ("revoke_admin", "不能取消自己的管理員身分"),
    ],
)
def test_admin_cannot_lock_themselves_out(
    dependencies: ApiDependencies,
    cognito_idp: FakeCognitoIdp,
    action: str,
    message: str,
) -> None:
    status, body = _action(dependencies, USER, action)

    assert status == 400
    assert body["message"] == message
    assert cognito_idp.calls == []


def test_reset_password_requires_first_sign_in(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    status, body = _action(dependencies, "user-3", "reset_password")

    assert status == 400
    assert body["message"] == (
        "這個帳號還沒完成首次登入，請到「邀請管理」重新寄送邀請"
    )
    assert cognito_idp.calls == []


def test_reset_password_requires_enabled_account(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    cognito_idp.users[OTHER_USER]["Enabled"] = False

    status, body = _action(dependencies, OTHER_USER, "reset_password")

    assert status == 400
    assert body["message"] == "帳號已停用，請先啟用再重設密碼"


def test_reset_password_checks_email_quota(
    dependencies: ApiDependencies,
    cognito_idp: FakeCognitoIdp,
    budget: EmailBudget,
) -> None:
    budget.record()
    budget.record()

    status, body = _action(dependencies, OTHER_USER, "reset_password")

    assert status == 429
    assert body["message"] == "今天的寄信額度已用完，請明天再試"
    assert cognito_idp.calls == []


@pytest.mark.parametrize(
    ("code", "message", "status", "expected"),
    [
        (
            "LimitExceededException",
            "Exceeded daily email limit for the operation or the account.",
            429,
            "今天的寄信額度已用完，請明天再試",
        ),
        (
            "TooManyRequestsException",
            "Too many requests",
            429,
            "操作太頻繁，請稍後再試",
        ),
        (
            "NotAuthorizedException",
            "User is disabled.",
            400,
            "Cognito 拒絕這個操作（NotAuthorizedException）",
        ),
        (
            "InternalErrorException",
            "Internal error",
            502,
            "Cognito 暫時無法處理，請稍後再試",
        ),
    ],
)
def test_user_action_cognito_errors(
    dependencies: ApiDependencies,
    cognito_idp: FakeCognitoIdp,
    code: str,
    message: str,
    status: int,
    expected: str,
) -> None:
    cognito_idp.errors["admin_reset_user_password"] = (code, message)

    result, body = _action(dependencies, OTHER_USER, "reset_password")

    assert result == status
    assert body["message"] == expected


@pytest.mark.parametrize("action", ["delete", None, 1])
def test_unknown_user_action(
    dependencies: ApiDependencies, action: Any
) -> None:
    status, body = _action(dependencies, OTHER_USER, action)

    assert status == 400
    assert body["message"] == "不支援這個操作（action）"


def test_action_on_missing_user(dependencies: ApiDependencies) -> None:
    status, body = _action(dependencies, "missing", "enable")

    assert status == 404
    assert body["message"] == "找不到這個使用者"


def test_list_users_cognito_error(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    cognito_idp.errors["list_users"] = ("InternalErrorException", "boom")

    status, body = _call(dependencies, "GET", "/api/admin/users")

    assert status == 502
    assert body["message"] == "Cognito 暫時無法處理，請稍後再試"


# ── 用量總覽 ──────────────────────────────────────────────


def test_usage_overview(
    dependencies: ApiDependencies,
    usage: UsageRepository,
    budget: EmailBudget,
) -> None:
    usage.consume(OTHER_USER)
    usage.consume(OTHER_USER)
    usage.consume(USER)
    usage.consume("deleted-user")
    budget.record()

    status, body = _call(dependencies, "GET", "/api/admin/usage")

    assert status == 200
    assert body["date"] == "2026-09-27"
    assert body["resets_at"] == "2026-09-28T00:00:00+08:00"
    assert body["daily_job_limit"] == 2
    assert body["total_jobs"] == 4
    assert body["active_users"] == 3
    # 用得多的在前（同數量依電子郵件）；刪除的帳號也列出，沒有使用的人為 0。
    assert body["users"] == [
        {
            "user_id": OTHER_USER,
            "email": "bob@example.com",
            "used": 2,
            "remaining": 0,
        },
        {
            "user_id": USER,
            "email": "admin@example.com",
            "used": 1,
            "remaining": 1,
        },
        {
            "user_id": "deleted-user",
            "email": "（已刪除的帳號）",
            "used": 1,
            "remaining": 1,
        },
        {
            "user_id": "user-3",
            "email": "carol@example.com",
            "used": 0,
            "remaining": 2,
        },
    ]
    assert body["email_quota"]["used"] == 1


# ── 憑證管理 ──────────────────────────────────────────────


def test_credential_status_when_not_configured(
    dependencies: ApiDependencies,
) -> None:
    status, body = _call(dependencies, "GET", "/api/admin/credentials/x-api")

    assert status == 200
    assert body == {
        "configured": False,
        "last4": None,
        "updated_at": None,
        "version": None,
    }


def test_update_credential(
    dependencies: ApiDependencies,
    ssm_client: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    status, body = _call(
        dependencies,
        "PUT",
        "/api/admin/credentials/x-api",
        {"token": f"  {TOKEN}\n"},
    )

    assert status == 200
    assert body["configured"] is True
    assert body["last4"] == TOKEN[-4:]
    assert body["version"] == 1
    assert body["updated_at"]
    # 回應與 log 都不能包含完整的 token。
    assert TOKEN not in json.dumps(body)
    assert TOKEN not in caplog.text
    parameter = ssm_client.get_parameter(
        Name=TOKEN_PARAMETER, WithDecryption=True
    )["Parameter"]
    assert parameter["Value"] == TOKEN
    assert parameter["Type"] == "SecureString"

    _, updated = _call(
        dependencies,
        "PUT",
        "/api/admin/credentials/x-api",
        {"token": TOKEN[::-1]},
    )
    assert updated["version"] == 2
    assert updated["last4"] == TOKEN[::-1][-4:]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "請提供新的 Bearer Token（token）"),
        ({"token": 1}, "請提供新的 Bearer Token（token）"),
        (
            {"token": "short"},
            "Bearer Token 格式不正確，請確認貼上的是完整的 token",
        ),
        (
            {"token": f"{TOKEN} {TOKEN}"},
            "Bearer Token 格式不正確，請確認貼上的是完整的 token",
        ),
    ],
)
def test_update_credential_rejects_invalid_token(
    dependencies: ApiDependencies,
    ssm_client: Any,
    body: dict[str, Any],
    message: str,
) -> None:
    status, response = _call(
        dependencies, "PUT", "/api/admin/credentials/x-api", body
    )

    assert status == 400
    assert response["message"] == message
    assert ssm_client.describe_parameters()["Parameters"] == []
