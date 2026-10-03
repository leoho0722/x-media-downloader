"""API Lambda 的測試。"""

import base64
import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from x_media_downloader.downloader import DownloadTask
from x_media_downloader.logger import record_fields
from x_media_downloader.models import MediaType
from x_media_downloader.serverless import api, aws, jobs
from x_media_downloader.serverless.api import (
    ApiDependencies,
    LambdaWorkerLauncher,
    handle_request,
    handler,
)
from x_media_downloader.serverless.jobs import (
    FileFailure,
    JobRepository,
    JobStatus,
    SelectionProgress,
    SelectionStage,
)
from x_media_downloader.serverless.manifest import Manifest

from .conftest import (
    ACCESS_TOKEN,
    ARCHIVE_BUCKET,
    ORIGIN_HEADERS,
    ORIGIN_SECRET,
    OTHER_USER,
    REGION,
    REQUEST_LIMITS,
    USER,
    USER_POOL_ID,
    FakeClock,
    FakeCognitoIdp,
    FakeLauncher,
    set_lambda_env,
)

JOBS_RESOURCE = "/api/jobs"
"""建立工作的 API 路徑。"""

JOB_RESOURCE = "/api/jobs/{job_id}"
"""查詢工作的 API 路徑（API Gateway resource 格式）。"""


def _request_context(
    user: str | None, *, groups: str | None = None
) -> dict[str, Any]:
    """建立 Cognito authorizer 驗證通過後的 ``requestContext``。"""
    if user is None:
        return {}
    claims = {"sub": user, "email": "a@b.test"}
    if groups is not None:
        claims["cognito:groups"] = groups
    return {"authorizer": {"claims": claims}}


def _post(
    body: Any, *, raw: str | None = None, user: str | None = USER
) -> dict[str, Any]:
    """建立 ``POST /api/jobs`` 的 API Gateway 事件。"""
    return {
        "httpMethod": "POST",
        "resource": JOBS_RESOURCE,
        "headers": ORIGIN_HEADERS,
        "body": raw if raw is not None else json.dumps(body),
        "isBase64Encoded": False,
        "requestContext": _request_context(user),
    }


def _get(job_id: str, *, user: str | None = USER) -> dict[str, Any]:
    """建立 ``GET /api/jobs/{job_id}`` 的 API Gateway 事件。"""
    return {
        "httpMethod": "GET",
        "resource": JOB_RESOURCE,
        "headers": ORIGIN_HEADERS,
        "pathParameters": {"job_id": job_id},
        "requestContext": _request_context(user),
    }


def _body(response: dict[str, Any]) -> Any:
    """解析回應的 JSON body。"""
    return json.loads(response["body"])


def test_create_job_stores_job_and_launches_worker(
    dependencies: ApiDependencies,
    repository: JobRepository,
    launcher: FakeLauncher,
) -> None:
    response = handle_request(
        _post(
            {
                "urls": [
                    "https://x.com/a/status/1",
                    "2",
                    "https://twitter.com/a/status/1/photo/1",
                ],
                "include_quoted": True,
            }
        ),
        dependencies,
    )

    assert response["statusCode"] == 202
    assert response["headers"]["Cache-Control"] == "no-store"
    body = _body(response)
    assert body["status"] == "pending"
    assert body["tweet_ids"] == ["1", "2"]
    assert body["include_quoted"] is True
    assert body["quota"] == {
        "limit": 2,
        "used": 1,
        "remaining": 1,
        "resets_at": "2026-09-28T00:00:00+08:00",
    }
    assert launcher.launched == [body["job_id"]]
    stored = repository.get(body["job_id"])
    assert stored is not None
    assert stored.tweet_ids == ("1", "2")
    assert stored.owner == USER


def test_create_job_accepts_base64_body(
    dependencies: ApiDependencies,
) -> None:
    event = _post(None, raw=base64.b64encode(b'{"urls": ["1"]}').decode())
    event["isBase64Encoded"] = True

    response = handle_request(event, dependencies)

    assert response["statusCode"] == 202
    assert _body(response)["include_quoted"] is False


def test_create_job_accepts_cli_urls_file(
    dependencies: ApiDependencies, launcher: FakeLauncher
) -> None:
    # CLI 的 urls.json 範本可以直接當成 POST /api/jobs 的 body。
    example = Path(__file__).resolve().parents[2] / "urls.example.json"

    response = handle_request(
        _post(None, raw=example.read_text("utf-8")), dependencies
    )

    assert response["statusCode"] == 202
    body = _body(response)
    assert body["tweet_ids"] == [
        "1234567890123456789",
        "9876543210987654321",
        "1111111111111111111",
    ]
    assert body["include_quoted"] is False
    assert launcher.launched == [body["job_id"]]


@pytest.mark.parametrize(
    ("event", "message"),
    [
        (_post(None, raw="not json"), "請求內容必須是 JSON"),
        (_post(["1"]), "請求內容必須是 JSON 物件"),
        (_post({}), "請提供至少一個推文網址（urls）"),
        (_post({"urls": []}), "請提供至少一個推文網址（urls）"),
        (_post({"urls": "1"}), "請提供至少一個推文網址（urls）"),
        (_post({"urls": [1]}), "請提供至少一個推文網址（urls）"),
        (
            _post({"urls": ["1"], "include_quoted": "yes"}),
            "include_quoted 必須是布林值",
        ),
        (
            _post({"urls": [str(i) for i in range(1, 22)]}),
            "每個工作最多 20 則推文",
        ),
    ],
)
def test_create_job_rejects_invalid_requests(
    dependencies: ApiDependencies,
    launcher: FakeLauncher,
    event: dict[str, Any],
    message: str,
) -> None:
    response = handle_request(event, dependencies)

    assert response["statusCode"] == 400
    assert _body(response)["message"] == message
    assert launcher.launched == []


def test_create_job_lists_invalid_urls(dependencies: ApiDependencies) -> None:
    response = handle_request(
        _post({"urls": ["1", "bad", "https://example.com/a/status/2"]}),
        dependencies,
    )

    assert response["statusCode"] == 400
    assert _body(response)["invalid"] == [
        "bad",
        "https://example.com/a/status/2",
    ]


def test_create_job_marks_job_failed_when_worker_cannot_start(
    dependencies: ApiDependencies, jobs_table: Any
) -> None:
    failing = replace(
        dependencies, launcher=FakeLauncher(RuntimeError("Lambda 無法呼叫"))
    )

    response = handle_request(_post({"urls": ["1"]}), failing)

    assert response["statusCode"] == 500
    [item] = jobs_table.scan()["Items"]
    assert item["status"] == "failed"
    assert item["error"] == "無法啟動下載工作"
    # 沒啟動成功的工作不算進每日配額。
    assert dependencies.usage.consume(USER).used == 1


def test_create_job_requires_login(
    dependencies: ApiDependencies, launcher: FakeLauncher, jobs_table: Any
) -> None:
    response = handle_request(_post({"urls": ["1"]}, user=None), dependencies)

    assert response["statusCode"] == 401
    assert _body(response)["message"] == "請先登入"
    assert launcher.launched == []
    assert jobs_table.scan()["Items"] == []


def test_create_job_enforces_daily_limit(
    dependencies: ApiDependencies, launcher: FakeLauncher, jobs_table: Any
) -> None:
    for _ in range(2):
        response = handle_request(_post({"urls": ["1"]}), dependencies)
        assert response["statusCode"] == 202

    response = handle_request(_post({"urls": ["1"]}), dependencies)

    assert response["statusCode"] == 429
    body = _body(response)
    assert body["message"] == "今天已達每日 2 個下載工作的上限，請明天再試。"
    assert body["quota"] == {
        "limit": 2,
        "used": 2,
        "remaining": 0,
        "resets_at": "2026-09-28T00:00:00+08:00",
    }
    assert len(launcher.launched) == 2
    assert len(jobs_table.scan()["Items"]) == 2


def test_daily_limit_is_per_user(dependencies: ApiDependencies) -> None:
    for _ in range(2):
        handle_request(_post({"urls": ["1"]}), dependencies)

    response = handle_request(
        _post({"urls": ["1"]}, user=OTHER_USER), dependencies
    )

    assert response["statusCode"] == 202
    assert _body(response)["quota"]["remaining"] == 1


def test_invalid_request_does_not_use_quota(
    dependencies: ApiDependencies,
) -> None:
    handle_request(_post({"urls": ["bad"]}), dependencies)

    assert dependencies.usage.consume(USER).used == 1


def test_get_pending_job(dependencies: ApiDependencies) -> None:
    job = dependencies.repository.create(
        ["1"], include_quoted=False, owner=USER
    )

    response = handle_request(_get(job.id), dependencies)

    assert response["statusCode"] == 200
    body = _body(response)
    assert body["status"] == "pending"
    assert "download_url" not in body


def test_get_succeeded_job_includes_manifest_but_no_zip(
    dependencies: ApiDependencies,
) -> None:
    job_id = _succeeded_job(dependencies)

    response = handle_request(_get(job_id), dependencies)

    body = _body(response)
    assert body["status"] == "succeeded"
    assert body["media_count"] == 3
    # 媒體清單照 S3 上的 key-value 格式回傳，依推文順序。
    assert body["media"] == MANIFEST.to_payload()
    assert list(body["media"]) == ["alice_100", "bob_200"]
    assert body["media"]["alice_100"][1] == {
        "file": "alice_100_video_2.mp4",
        "type": "video",
        "url": "https://video.twimg.com/v/1280x720/hi.mp4",
        "thumbnail_url": "https://pbs.twimg.com/thumb/V.jpg",
        "duration_ms": 15250,
    }
    # 還沒下載也還沒打包 zip（見 selections API）。
    assert "download_url" not in body
    assert body["expires_at"] == "2026-09-28T12:00:00+00:00"


def test_get_succeeded_job_without_manifest_returns_410(
    dependencies: ApiDependencies, s3_client: Any
) -> None:
    job_id = _succeeded_job(dependencies)
    s3_client.delete_object(
        Bucket=ARCHIVE_BUCKET, Key=f"manifests/{job_id}.json"
    )

    response = handle_request(_get(job_id), dependencies)

    assert response["statusCode"] == 410
    assert _body(response)["message"] == "媒體清單已過期，請重新建立下載工作"


def test_get_expired_job_returns_404(
    dependencies: ApiDependencies, clock: FakeClock
) -> None:
    job_id = _succeeded_job(dependencies)
    # DynamoDB TTL 還沒刪除紀錄，但已經過了保留期限。
    clock.advance(24 * 60 * 60)

    response = handle_request(_get(job_id), dependencies)

    assert response["statusCode"] == 404
    assert _body(response)["message"] == "找不到此下載工作"


def test_get_stale_job_is_reported_as_timed_out(
    dependencies: ApiDependencies, clock: FakeClock
) -> None:
    job = dependencies.repository.create(
        ["1"], include_quoted=False, owner=USER
    )
    dependencies.repository.mark_running(job.id)
    clock.advance(961)

    body = _body(handle_request(_get(job.id), dependencies))

    assert body["status"] == "failed"
    assert body["error"] == "下載工作逾時"


def test_get_recent_running_job_is_not_stale(
    dependencies: ApiDependencies, clock: FakeClock
) -> None:
    job = dependencies.repository.create(
        ["1"], include_quoted=False, owner=USER
    )
    dependencies.repository.mark_running(job.id)
    clock.advance(900)

    body = _body(handle_request(_get(job.id), dependencies))

    assert body["status"] == "running"


def test_get_requires_login(dependencies: ApiDependencies) -> None:
    job = dependencies.repository.create(
        ["1"], include_quoted=False, owner=USER
    )

    response = handle_request(_get(job.id, user=None), dependencies)

    assert response["statusCode"] == 401


def test_get_other_users_job_returns_404(
    dependencies: ApiDependencies,
) -> None:
    job = dependencies.repository.create(
        ["1"], include_quoted=False, owner=USER
    )

    response = handle_request(_get(job.id, user=OTHER_USER), dependencies)

    assert response["statusCode"] == 404
    assert _body(response)["message"] == "找不到此下載工作"


@pytest.mark.parametrize("job_id", ["0" * 32, "not-a-job", "../../etc"])
def test_get_unknown_job_returns_404(
    dependencies: ApiDependencies, job_id: str
) -> None:
    response = handle_request(_get(job_id), dependencies)

    assert response["statusCode"] == 404
    assert _body(response)["message"] == "找不到此下載工作"


def test_get_quota(dependencies: ApiDependencies) -> None:
    handle_request(_post({"urls": ["1"]}), dependencies)
    event = {
        "httpMethod": "GET",
        "resource": "/api/quota",
        "headers": ORIGIN_HEADERS,
        "requestContext": _request_context(USER),
    }

    response = handle_request(event, dependencies)

    assert response["statusCode"] == 200
    assert _body(response) == {
        "limit": 2,
        "used": 1,
        "remaining": 1,
        "resets_at": "2026-09-28T00:00:00+08:00",
        "max_tweets_per_job": 20,
    }
    # 查詢不會用掉配額。
    assert _body(handle_request(event, dependencies))["used"] == 1


def test_get_quota_follows_max_tweets_per_job(
    dependencies: ApiDependencies,
) -> None:
    settings = dependencies.settings.model_copy(
        update={"max_tweets_per_job": 5}
    )
    event = {
        "httpMethod": "GET",
        "resource": "/api/quota",
        "headers": ORIGIN_HEADERS,
        "requestContext": _request_context(USER),
    }

    response = handle_request(event, replace(dependencies, settings=settings))

    assert _body(response)["max_tweets_per_job"] == 5


def _get_passkeys(
    token: str | None = ACCESS_TOKEN,
    *,
    header_name: str = "X-Cognito-Access-Token",
    user: str | None = USER,
) -> dict[str, Any]:
    """建立 ``GET /api/passkeys`` 的 API Gateway 事件。"""
    return {
        "httpMethod": "GET",
        "resource": "/api/passkeys",
        "headers": (
            ORIGIN_HEADERS
            if token is None
            else {**ORIGIN_HEADERS, header_name: token}
        ),
        "requestContext": _request_context(user),
    }


def test_get_passkeys_before_registering(
    dependencies: ApiDependencies,
) -> None:
    response = handle_request(_get_passkeys(), dependencies)

    assert response["statusCode"] == 200
    assert _body(response) == {"registered": False}


def test_get_passkeys_after_registering(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    cognito_idp.passkeys[ACCESS_TOKEN] = 2

    response = handle_request(_get_passkeys(), dependencies)

    assert response["statusCode"] == 200
    assert _body(response) == {"registered": True}


def test_get_passkeys_header_name_is_case_insensitive(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    cognito_idp.passkeys[ACCESS_TOKEN] = 1

    response = handle_request(
        _get_passkeys(header_name="x-cognito-access-token"), dependencies
    )

    assert _body(response) == {"registered": True}


def test_get_passkeys_requires_access_token(
    dependencies: ApiDependencies,
) -> None:
    response = handle_request(_get_passkeys(None), dependencies)

    assert response["statusCode"] == 400
    assert "X-Cognito-Access-Token" in _body(response)["message"]


def test_get_passkeys_requires_login(dependencies: ApiDependencies) -> None:
    response = handle_request(_get_passkeys(user=None), dependencies)

    assert response["statusCode"] == 401


def test_get_passkeys_with_rejected_access_token(
    dependencies: ApiDependencies,
) -> None:
    response = handle_request(_get_passkeys("revoked-token"), dependencies)

    assert response["statusCode"] == 401
    assert _body(response)["message"] == "登入已失效，請重新登入"


def test_get_passkeys_when_cognito_fails(
    dependencies: ApiDependencies, cognito_idp: FakeCognitoIdp
) -> None:
    cognito_idp.errors["list_web_authn_credentials"] = (
        "InternalErrorException",
        "Internal error",
    )

    response = handle_request(_get_passkeys(), dependencies)

    assert response["statusCode"] == 502


def test_get_passkeys_does_not_log_access_token(
    dependencies: ApiDependencies, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="xmd")

    handle_request(_get_passkeys(), dependencies)
    handle_request(_get_passkeys("revoked-token"), dependencies)

    assert "已查詢 Passkey" in caplog.text
    assert ACCESS_TOKEN not in caplog.text
    assert "revoked-token" not in caplog.text


def _request_invitation(
    body: Any, *, forwarded: str = "198.51.100.7, 130.176.0.1"
) -> dict[str, Any]:
    """建立 ``POST /api/invitation-requests`` 的事件（沒有登入）。"""
    return {
        "httpMethod": "POST",
        "resource": "/api/invitation-requests",
        "headers": {**ORIGIN_HEADERS, "X-Forwarded-For": forwarded},
        "body": json.dumps(body),
        "isBase64Encoded": False,
        "requestContext": {"identity": {"sourceIp": "130.176.0.1"}},
    }


def test_request_invitation_without_login(
    dependencies: ApiDependencies, invitations_table: Any
) -> None:
    response = handle_request(
        _request_invitation({"email": "  New@Example.com "}), dependencies
    )

    assert response["statusCode"] == 202
    assert _body(response) == {"message": api.REQUEST_RECEIVED_MESSAGE}
    [item] = invitations_table.scan()["Items"]
    assert (item["email"], item["status"]) == ("new@example.com", "requested")


def test_request_invitation_does_not_reveal_existing_accounts(
    dependencies: ApiDependencies,
    cognito_idp: FakeCognitoIdp,
    invitations_table: Any,
) -> None:
    cognito_idp.add_user("member@example.com", "member@example.com")

    existing = handle_request(
        _request_invitation({"email": "member@example.com"}), dependencies
    )
    new = handle_request(
        _request_invitation({"email": "new@example.com"}), dependencies
    )

    assert existing["statusCode"] == new["statusCode"] == 202
    assert existing["body"] == new["body"]
    assert [i["email"] for i in invitations_table.scan()["Items"]] == [
        "new@example.com"
    ]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "請輸入電子郵件（email）"),
        ({"email": 1}, "請輸入電子郵件（email）"),
        ({"email": "not-an-email"}, "請輸入有效的電子郵件"),
        ({"email": " "}, "請輸入有效的電子郵件"),
    ],
)
def test_request_invitation_rejects_invalid_email(
    dependencies: ApiDependencies, body: Any, message: str
) -> None:
    response = handle_request(_request_invitation(body), dependencies)

    assert response["statusCode"] == 400
    assert _body(response)["message"] == message


def test_request_invitation_limits_each_ip(
    dependencies: ApiDependencies,
) -> None:
    for n in range(REQUEST_LIMITS.per_ip_per_hour):
        response = handle_request(
            _request_invitation({"email": f"new{n}@example.com"}),
            dependencies,
        )
        assert response["statusCode"] == 202

    blocked = handle_request(
        _request_invitation({"email": "late@example.com"}), dependencies
    )
    # 使用者自己加在前面的 X-Forwarded-For 不會被當成 IP。
    spoofed = handle_request(
        _request_invitation(
            {"email": "late@example.com"},
            forwarded="1.2.3.4, 198.51.100.7, 130.176.0.1",
        ),
        dependencies,
    )
    other = handle_request(
        _request_invitation(
            {"email": "late@example.com"},
            forwarded="203.0.113.9, 130.176.0.1",
        ),
        dependencies,
    )

    assert blocked["statusCode"] == spoofed["statusCode"] == 429
    assert _body(blocked)["message"] == "申請次數太多，請一小時後再試"
    assert other["statusCode"] == 202


def test_request_invitation_daily_limit(
    dependencies: ApiDependencies,
) -> None:
    for n in range(REQUEST_LIMITS.daily):
        handle_request(
            _request_invitation(
                {"email": f"new{n}@example.com"},
                forwarded=f"203.0.113.{n}, 130.176.0.1",
            ),
            dependencies,
        )

    response = handle_request(
        _request_invitation({"email": "late@example.com"}), dependencies
    )

    assert response["statusCode"] == 429
    assert _body(response)["message"] == "今天的申請名額已滿，請明天再試"


def test_other_routes_still_require_login(
    dependencies: ApiDependencies,
) -> None:
    event = _request_invitation({"email": "new@example.com"})
    event["resource"] = JOBS_RESOURCE

    response = handle_request(event, dependencies)

    assert response["statusCode"] == 401


# ── 確認請求經由 CloudFront 轉送 ─────────────────────────


def _without_origin(
    event: dict[str, Any], value: str | None
) -> dict[str, Any]:
    """把事件的來源驗證值換成 ``value``；``None`` 表示沒有這個標頭。"""
    headers = {
        name: item
        for name, item in event.get("headers", {}).items()
        if name != "X-Origin-Verify"
    }
    if value is not None:
        headers["X-Origin-Verify"] = value
    return {**event, "headers": headers}


@pytest.mark.parametrize(
    "value", [None, "", "wrong", ORIGIN_SECRET[:-1], ORIGIN_SECRET + "x"]
)
def test_requests_not_from_cloudfront_are_rejected(
    dependencies: ApiDependencies,
    launcher: FakeLauncher,
    jobs_table: Any,
    invitations_table: Any,
    value: str | None,
) -> None:
    events = [
        _post({"urls": ["https://x.com/a/status/1"]}),
        _request_invitation({"email": "new@example.com"}),
        {
            "httpMethod": "GET",
            "resource": "/api/admin/users",
            "headers": ORIGIN_HEADERS,
            "requestContext": _request_context(USER, groups="admins"),
        },
    ]

    responses = [
        handle_request(_without_origin(event, value), dependencies)
        for event in events
    ]

    assert [r["statusCode"] for r in responses] == [403, 403, 403]
    assert {_body(r)["message"] for r in responses} == {
        api.ORIGIN_REJECTED_MESSAGE
    }
    assert launcher.launched == []
    assert jobs_table.scan()["Items"] == []
    assert invitations_table.scan()["Items"] == []


def test_origin_is_checked_before_login(
    dependencies: ApiDependencies,
) -> None:
    response = handle_request(
        _without_origin(_get("0" * 32, user=None), None), dependencies
    )

    assert response["statusCode"] == 403


def test_origin_header_name_is_case_insensitive(
    dependencies: ApiDependencies,
) -> None:
    event = _without_origin(_get("0" * 32), None)
    event["headers"] = {"x-origin-verify": ORIGIN_SECRET}

    response = handle_request(event, dependencies)

    assert response["statusCode"] == 404


def test_origin_secret_is_not_logged(
    dependencies: ApiDependencies, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="xmd")

    handle_request(_get("0" * 32), dependencies)
    handle_request(
        _without_origin(_get("0" * 32), "guessed-value"), dependencies
    )

    assert "請求沒有經過 CloudFront" in caplog.text
    assert ORIGIN_SECRET not in caplog.text
    assert "guessed-value" not in caplog.text


def test_unknown_route_returns_404(dependencies: ApiDependencies) -> None:
    response = handle_request(
        {
            "httpMethod": "DELETE",
            "resource": JOBS_RESOURCE,
            "headers": ORIGIN_HEADERS,
            "requestContext": _request_context(USER),
        },
        dependencies,
    )

    assert response["statusCode"] == 404


def test_lambda_worker_launcher_invokes_asynchronously() -> None:
    client = boto3.client("lambda", region_name=REGION)
    with Stubber(client) as stubber:
        stubber.add_response(
            "invoke",
            {"StatusCode": 202},
            {
                "FunctionName": "xmd-worker",
                "InvocationType": "Event",
                "Payload": b'{"job_id": "abc"}',
            },
        )

        LambdaWorkerLauncher(client, "xmd-worker").launch("abc")

        stubber.assert_no_pending_responses()


def _set_api_env(monkeypatch: pytest.MonkeyPatch, origin_secret: str) -> None:
    """設定 API Lambda 的環境變數（SAM template 的 ApiFunction）。"""
    set_lambda_env(monkeypatch)
    monkeypatch.setenv("XMD_WORKER_FUNCTION", "xmd-worker")
    monkeypatch.setenv("XMD_USER_POOL_ID", USER_POOL_ID)
    monkeypatch.setenv("XMD_ORIGIN_VERIFY_SECRET_ID", origin_secret)
    aws.reset()


def test_handler_wires_aws_resources(
    monkeypatch: pytest.MonkeyPatch,
    jobs_table: Any,
    usage_table: Any,
    s3_client: Any,
    origin_secret: str,
) -> None:
    _set_api_env(monkeypatch, origin_secret)
    job = aws.job_repository().create(["1"], include_quoted=False, owner=USER)

    response = handler(_get(job.id), None)

    assert response["statusCode"] == 200
    assert _body(response)["status"] == JobStatus.PENDING.value


def test_handler_rejects_direct_api_gateway_calls(
    monkeypatch: pytest.MonkeyPatch,
    jobs_table: Any,
    usage_table: Any,
    s3_client: Any,
    origin_secret: str,
) -> None:
    _set_api_env(monkeypatch, origin_secret)
    job = aws.job_repository().create(["1"], include_quoted=False, owner=USER)
    event = _get(job.id)
    event["headers"] = {}

    response = handler(event, None)

    assert response["statusCode"] == 403


def test_handler_requires_origin_secret(
    monkeypatch: pytest.MonkeyPatch, aws_environment: None
) -> None:
    set_lambda_env(monkeypatch)
    monkeypatch.setenv("XMD_WORKER_FUNCTION", "xmd-worker")
    monkeypatch.setenv("XMD_USER_POOL_ID", USER_POOL_ID)
    monkeypatch.delenv("XMD_ORIGIN_VERIFY_SECRET_ID", raising=False)
    aws.reset()

    with pytest.raises(RuntimeError, match="XMD_ORIGIN_VERIFY_SECRET_ID"):
        handler(_get("0" * 32), None)


def test_handler_requires_worker_function(
    monkeypatch: pytest.MonkeyPatch, aws_environment: None
) -> None:
    set_lambda_env(monkeypatch)
    monkeypatch.delenv("XMD_WORKER_FUNCTION", raising=False)
    aws.reset()

    with pytest.raises(RuntimeError, match="XMD_WORKER_FUNCTION"):
        handler(_get("0" * 32), None)


def test_create_job_is_logged(
    dependencies: ApiDependencies, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="xmd")

    response = handle_request(_post({"urls": ["1", "2"]}), dependencies)

    [record] = [r for r in caplog.records if r.name == "xmd.api"]
    assert record.getMessage() == "已建立下載工作"
    assert record_fields(record) == {
        "user": USER,
        "job_id": _body(response)["job_id"],
        "tweets": 2,
        "include_quoted": False,
        "remaining": 1,
    }


def test_admin_routes_are_delegated(dependencies: ApiDependencies) -> None:
    event = {
        "httpMethod": "GET",
        "resource": "/api/admin/users",
        "headers": ORIGIN_HEADERS,
        "requestContext": _request_context(USER, groups="admins"),
    }

    response = handle_request(event, dependencies)

    assert response["statusCode"] == 200
    assert [u["email"] for u in _body(response)["users"]] == [
        "admin@example.com",
        "bob@example.com",
        "carol@example.com",
    ]


def test_admin_errors_become_responses(dependencies: ApiDependencies) -> None:
    event = {
        "httpMethod": "POST",
        "resource": "/api/admin/users/{user_id}/actions",
        "headers": ORIGIN_HEADERS,
        "pathParameters": {"user_id": "missing"},
        "body": json.dumps({"action": "disable"}),
        "requestContext": _request_context(USER, groups="admins"),
    }

    response = handle_request(event, dependencies)

    assert response["statusCode"] == 404
    assert _body(response)["message"] == "找不到這個使用者"


MANIFEST = Manifest.from_tasks(
    [
        DownloadTask(
            tweet_id="100",
            author="alice",
            media_type=MediaType.PHOTO,
            url="https://pbs.twimg.com/media/A?format=jpg&name=orig",
            key="alice_100_image_1.jpg",
            thumbnail_url=(
                "https://pbs.twimg.com/media/A?format=jpg&name=small"
            ),
        ),
        DownloadTask(
            tweet_id="100",
            author="alice",
            media_type=MediaType.VIDEO,
            url="https://video.twimg.com/v/1280x720/hi.mp4",
            key="alice_100_video_2.mp4",
            thumbnail_url="https://pbs.twimg.com/thumb/V.jpg",
            duration_ms=15250,
        ),
        DownloadTask(
            tweet_id="200",
            author="bob",
            media_type=MediaType.PHOTO,
            url="https://pbs.twimg.com/media/B?format=png&name=orig",
            key="bob_200_image_1.png",
        ),
    ]
)
"""成功工作的媒體清單（兩則推文、三個媒體）。"""

SELECTIONS_RESOURCE = "/api/jobs/{job_id}/selections"
"""建立選取的 API 路徑。"""

SELECTION_RESOURCE = "/api/jobs/{job_id}/selections/{selection_id}"
"""查詢選取的 API 路徑。"""


def _succeeded_job(dependencies: ApiDependencies) -> str:
    """建立一個成功、媒體清單有三個檔案的工作，回傳工作 ID。"""
    job = dependencies.repository.create(
        ["100", "200"], include_quoted=False, owner=USER
    )
    dependencies.archives.put_manifest(job.id, MANIFEST)
    dependencies.repository.mark_succeeded(job.id, media_count=len(MANIFEST))
    return job.id


def _select(
    job_id: str, body: Any, *, user: str | None = USER
) -> dict[str, Any]:
    """建立 ``POST /api/jobs/{job_id}/selections`` 的事件。"""
    return {
        "httpMethod": "POST",
        "resource": SELECTIONS_RESOURCE,
        "headers": ORIGIN_HEADERS,
        "pathParameters": {"job_id": job_id},
        "body": json.dumps(body),
        "requestContext": _request_context(user),
    }


def _get_selection(
    job_id: str, selection_id: str, *, user: str | None = USER
) -> dict[str, Any]:
    """建立 ``GET /api/jobs/{job_id}/selections/{selection_id}`` 的事件。"""
    return {
        "httpMethod": "GET",
        "resource": SELECTION_RESOURCE,
        "headers": ORIGIN_HEADERS,
        "pathParameters": {"job_id": job_id, "selection_id": selection_id},
        "requestContext": _request_context(user),
    }


def test_create_selection_launches_worker(
    dependencies: ApiDependencies, launcher: FakeLauncher
) -> None:
    job_id = _succeeded_job(dependencies)

    response = handle_request(
        _select(
            job_id, {"keys": ["bob_200_image_1.png", "alice_100_image_1.jpg"]}
        ),
        dependencies,
    )

    assert response["statusCode"] == 202
    body = _body(response)
    assert body["status"] == "pending"
    assert body["files"] == 2
    assert "download_url" not in body
    assert launcher.selections == [(job_id, body["selection_id"])]
    job = dependencies.repository.get(job_id)
    assert job is not None
    selection = job.selection(body["selection_id"])
    assert selection is not None
    # 依工作中的順序打包。
    assert selection.keys == ("alice_100_image_1.jpg", "bob_200_image_1.png")


def test_create_selection_reuses_same_selection(
    dependencies: ApiDependencies, launcher: FakeLauncher
) -> None:
    job_id = _succeeded_job(dependencies)
    first = _body(
        handle_request(
            _select(job_id, {"keys": ["alice_100_image_1.jpg"]}), dependencies
        )
    )

    again = _body(
        handle_request(
            _select(
                job_id,
                {"keys": ["alice_100_image_1.jpg", "alice_100_image_1.jpg"]},
            ),
            dependencies,
        )
    )

    assert again["selection_id"] == first["selection_id"]
    assert len(launcher.selections) == 1


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "請選取至少一個檔案（keys）"),
        ({"keys": []}, "請選取至少一個檔案（keys）"),
        ({"keys": "alice_100_image_1.jpg"}, "請選取至少一個檔案（keys）"),
        ({"keys": [1]}, "請選取至少一個檔案（keys）"),
        (
            {"keys": ["alice_100_image_1.jpg", "../../etc/passwd"]},
            "找不到這些檔案：../../etc/passwd",
        ),
    ],
)
def test_create_selection_rejects_invalid_keys(
    dependencies: ApiDependencies,
    launcher: FakeLauncher,
    body: dict[str, Any],
    message: str,
) -> None:
    job_id = _succeeded_job(dependencies)

    response = handle_request(_select(job_id, body), dependencies)

    assert response["statusCode"] == 400
    assert _body(response)["message"] == message
    assert launcher.selections == []


def test_create_selection_requires_finished_job(
    dependencies: ApiDependencies,
) -> None:
    job = dependencies.repository.create(
        ["100"], include_quoted=False, owner=USER
    )

    response = handle_request(
        _select(job.id, {"keys": ["alice_100_image_1.jpg"]}), dependencies
    )

    assert response["statusCode"] == 409
    assert _body(response)["message"] == "下載工作還沒完成，無法打包檔案"


def test_create_selection_on_other_users_job(
    dependencies: ApiDependencies,
) -> None:
    job_id = _succeeded_job(dependencies)

    response = handle_request(
        _select(job_id, {"keys": ["alice_100_image_1.jpg"]}, user=OTHER_USER),
        dependencies,
    )

    assert response["statusCode"] == 404


def test_create_selection_limit(
    dependencies: ApiDependencies, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "MAX_SELECTIONS_PER_JOB", 1)
    monkeypatch.setattr(api, "MAX_SELECTIONS_PER_JOB", 1)
    job_id = _succeeded_job(dependencies)
    handle_request(
        _select(job_id, {"keys": ["alice_100_image_1.jpg"]}), dependencies
    )

    response = handle_request(
        _select(job_id, {"keys": ["bob_200_image_1.png"]}), dependencies
    )

    assert response["statusCode"] == 429
    assert _body(response)["message"] == "每個下載工作最多只能打包 1 次"


def test_create_selection_launch_failure(
    dependencies: ApiDependencies,
) -> None:
    failing = replace(
        dependencies, launcher=FakeLauncher(RuntimeError("Lambda 無法呼叫"))
    )
    job_id = _succeeded_job(dependencies)

    response = handle_request(
        _select(job_id, {"keys": ["alice_100_image_1.jpg"]}), failing
    )

    assert response["statusCode"] == 500
    job = dependencies.repository.get(job_id)
    assert job is not None
    assert [s.status for s in job.selections] == [JobStatus.FAILED]


def test_get_selection(
    dependencies: ApiDependencies, clock: FakeClock
) -> None:
    job_id = _succeeded_job(dependencies)
    created = _body(
        handle_request(
            _select(job_id, {"keys": ["alice_100_video_2.mp4"]}), dependencies
        )
    )
    selection_id = created["selection_id"]

    pending = _body(
        handle_request(_get_selection(job_id, selection_id), dependencies)
    )
    assert pending["status"] == "pending"
    assert pending["progress"] is None

    dependencies.repository.mark_selection_running(job_id, selection_id)
    dependencies.repository.update_selection_progress(
        job_id,
        selection_id,
        SelectionProgress(SelectionStage.DOWNLOADING, 0, 1, 40),
    )
    running = _body(
        handle_request(_get_selection(job_id, selection_id), dependencies)
    )
    assert running["status"] == "running"
    assert running["progress"] == {
        "stage": "downloading",
        "done": 0,
        "total": 1,
        "percent": 40,
    }

    dependencies.repository.finish_selection(
        job_id,
        selection_id,
        archive_key=f"archives/{job_id}/{selection_id}.zip",
        saved=1,
    )
    done = _body(
        handle_request(_get_selection(job_id, selection_id), dependencies)
    )
    assert done["status"] == "succeeded"
    assert done["saved"] == 1
    assert done["failures"] == []
    assert (
        f"{ARCHIVE_BUCKET}.s3.{REGION}.amazonaws.com" in done["download_url"]
    )
    assert f"/archives/{job_id}/{selection_id}.zip" in done["download_url"]
    assert "x-media-20260927-120000-selected-1.zip" in done["download_url"]
    assert done["download_expires_at"] == "2026-09-27T13:00:00+00:00"


def test_download_all_files_uses_job_filename(
    dependencies: ApiDependencies, launcher: FakeLauncher
) -> None:
    job_id = _succeeded_job(dependencies)
    keys = MANIFEST.files
    created = _body(
        handle_request(_select(job_id, {"keys": keys}), dependencies)
    )
    selection_id = created["selection_id"]
    assert created["files"] == len(MANIFEST)
    assert launcher.selections == [(job_id, selection_id)]

    dependencies.repository.mark_selection_running(job_id, selection_id)
    dependencies.repository.finish_selection(
        job_id,
        selection_id,
        archive_key=f"archives/{job_id}/{selection_id}.zip",
        saved=2,
        failures=[FileFailure("alice_100_video_2.mp4", "HTTP 403")],
    )
    done = _body(
        handle_request(_get_selection(job_id, selection_id), dependencies)
    )
    # 全部下載的 zip 不註明檔案數；下載失敗的檔案列在 failures。
    assert "x-media-20260927-120000.zip" in done["download_url"]
    assert "selected" not in done["download_url"]
    assert done["files"] == 3
    assert done["saved"] == 2
    assert done["failures"] == [
        {"file": "alice_100_video_2.mp4", "reason": "HTTP 403"}
    ]


def test_get_failed_selection_reports_error_and_failures(
    dependencies: ApiDependencies,
) -> None:
    job_id = _succeeded_job(dependencies)
    created = _body(
        handle_request(
            _select(job_id, {"keys": ["bob_200_image_1.png"]}), dependencies
        )
    )
    selection_id = created["selection_id"]
    dependencies.repository.finish_selection(
        job_id,
        selection_id,
        failures=[FileFailure("bob_200_image_1.png", "HTTP 404")],
        error="選擇的檔案都無法下載",
    )

    done = _body(
        handle_request(_get_selection(job_id, selection_id), dependencies)
    )

    assert done["status"] == "failed"
    assert done["error"] == "選擇的檔案都無法下載"
    assert done["failures"] == [
        {"file": "bob_200_image_1.png", "reason": "HTTP 404"}
    ]
    assert "download_url" not in done


def test_create_selection_without_manifest_returns_410(
    dependencies: ApiDependencies, launcher: FakeLauncher, s3_client: Any
) -> None:
    job_id = _succeeded_job(dependencies)
    s3_client.delete_object(
        Bucket=ARCHIVE_BUCKET, Key=f"manifests/{job_id}.json"
    )

    response = handle_request(
        _select(job_id, {"keys": ["alice_100_image_1.jpg"]}), dependencies
    )

    assert response["statusCode"] == 410
    assert launcher.selections == []


def test_get_stale_selection_is_reported_as_timed_out(
    dependencies: ApiDependencies, clock: FakeClock
) -> None:
    job_id = _succeeded_job(dependencies)
    created = _body(
        handle_request(
            _select(job_id, {"keys": ["alice_100_image_1.jpg"]}), dependencies
        )
    )
    clock.advance(961)

    body = _body(
        handle_request(
            _get_selection(job_id, created["selection_id"]), dependencies
        )
    )

    assert body["status"] == "failed"
    assert body["error"] == "打包逾時"


@pytest.mark.parametrize("selection_id", ["0" * 16, "not-an-id", "../x"])
def test_get_unknown_selection(
    dependencies: ApiDependencies, selection_id: str
) -> None:
    job_id = _succeeded_job(dependencies)

    response = handle_request(
        _get_selection(job_id, selection_id), dependencies
    )

    assert response["statusCode"] == 404
    assert _body(response)["message"] == "找不到這次打包"


def test_lambda_worker_launcher_sends_selection() -> None:
    client = boto3.client("lambda", region_name=REGION)
    with Stubber(client) as stubber:
        stubber.add_response(
            "invoke",
            {"StatusCode": 202},
            {
                "FunctionName": "xmd-worker",
                "InvocationType": "Event",
                "Payload": b'{"job_id": "abc", "selection_id": "def"}',
            },
        )

        LambdaWorkerLauncher(client, "xmd-worker").launch("abc", "def")

        stubber.assert_no_pending_responses()
