"""邀請服務與 Cognito 邀請元件的測試。"""

from datetime import datetime, timedelta
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from x_media_downloader.serverless.invitations import (
    INVITATION_RETENTION,
    MAX_RETRY_ATTEMPTS,
    RETRY_INTERVAL,
    CognitoInviter,
    Invitation,
    InvitationRepository,
    InvitationService,
    InvitationStatus,
    InviteOutcome,
    InviteResult,
)
from x_media_downloader.serverless.usage import EmailBudget

from .conftest import NOW, REGION, TAIPEI, USER_POOL_ID, FakeClock, FakeInviter

ADMIN = "admin@example.com"
"""發出邀請的管理員。"""

TOMORROW = datetime(2026, 9, 28, tzinfo=TAIPEI)
"""NOW（台北時間 20:00）之後的下一次換日時間。"""


# ── 邀請服務 ──────────────────────────────────────────────


def test_invite_sends_and_saves(
    invitation_service: InvitationService,
    invitation_repository: InvitationRepository,
    inviter: FakeInviter,
    invitations_table: Any,
) -> None:
    [invitation] = invitation_service.invite(
        ["a@example.com"], invited_by=ADMIN
    )

    assert invitation == Invitation(
        email="a@example.com",
        status=InvitationStatus.SENT,
        invited_by=ADMIN,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW + INVITATION_RETENTION,
        sent_at=NOW,
        attempts=1,
    )
    assert inviter.invited == ["a@example.com"]
    assert invitation_repository.get("a@example.com") == invitation
    item = invitations_table.get_item(Key={"email": "a@example.com"})["Item"]
    assert item["expires_at"] == int((NOW + INVITATION_RETENTION).timestamp())


def test_invite_queues_rest_when_email_budget_used_up(
    invitation_service: InvitationService,
    inviter: FakeInviter,
    budget: EmailBudget,
) -> None:
    emails = ["a@example.com", "b@example.com", "c@example.com", "d@x.com"]

    invitations = invitation_service.invite(emails, invited_by=ADMIN)

    assert [i.status for i in invitations] == [
        InvitationStatus.SENT,
        InvitationStatus.SENT,
        InvitationStatus.QUEUED,
        InvitationStatus.QUEUED,
    ]
    # 額度用完後不再呼叫 Cognito，排到隔天零點（台北時間）之後。
    assert inviter.invited == emails[:2]
    assert {i.send_after for i in invitations[2:]} == {TOMORROW}
    assert {i.attempts for i in invitations[2:]} == {0}
    assert invitations[2].expires_at == TOMORROW + INVITATION_RETENTION
    assert budget.status().remaining == 0


def test_invite_counts_emails_sent_by_others(
    invitation_service: InvitationService,
    inviter: FakeInviter,
    budget: EmailBudget,
) -> None:
    # 例如忘記密碼的驗證碼信也會用掉額度。
    budget.record()
    budget.record()

    [invitation] = invitation_service.invite(
        ["a@example.com"], invited_by=ADMIN
    )

    assert invitation.status is InvitationStatus.QUEUED
    assert invitation.send_after == TOMORROW
    assert inviter.invited == []


def test_invite_queues_when_cognito_reports_quota_exceeded(
    invitation_service: InvitationService, inviter: FakeInviter
) -> None:
    inviter.results["a@example.com"] = InviteResult(
        InviteOutcome.QUOTA_EXCEEDED, "今天的寄信額度已用完"
    )

    invitations = invitation_service.invite(
        ["a@example.com", "b@example.com"], invited_by=ADMIN
    )

    # Cognito 的額度比本地計數先用完：一小時後重試，其餘的也一併排程。
    assert [i.status for i in invitations] == [
        InvitationStatus.QUEUED,
        InvitationStatus.QUEUED,
    ]
    assert {i.send_after for i in invitations} == {NOW + RETRY_INTERVAL}
    assert [i.attempts for i in invitations] == [1, 0]
    assert inviter.invited == ["a@example.com"]


def test_invite_retries_temporary_errors(
    invitation_service: InvitationService, inviter: FakeInviter
) -> None:
    inviter.results["a@example.com"] = InviteResult(
        InviteOutcome.RETRY, "Cognito 暫時無法處理（TooManyRequestsException）"
    )

    invitations = invitation_service.invite(
        ["a@example.com", "b@example.com"], invited_by=ADMIN
    )

    # 暫時性錯誤只影響這一封，其餘照常寄出。
    assert invitations[0].status is InvitationStatus.QUEUED
    assert invitations[0].send_after == NOW + RETRY_INTERVAL
    assert invitations[0].error == (
        "Cognito 暫時無法處理（TooManyRequestsException）"
    )
    assert invitations[1].status is InvitationStatus.SENT


def test_invite_gives_up_after_max_retries(
    invitation_service: InvitationService,
    inviter: FakeInviter,
    clock: FakeClock,
) -> None:
    inviter.results["a@example.com"] = InviteResult(
        InviteOutcome.RETRY, "Cognito 暫時無法處理（InternalErrorException）"
    )
    invitation_service.invite(["a@example.com"], invited_by=ADMIN)

    statuses = []
    for _ in range(MAX_RETRY_ATTEMPTS - 1):
        clock.advance(RETRY_INTERVAL.total_seconds())
        [invitation] = invitation_service.send_due()
        statuses.append(invitation.status)

    assert statuses[:-1] == [InvitationStatus.QUEUED] * (
        MAX_RETRY_ATTEMPTS - 2
    )
    assert statuses[-1] is InvitationStatus.FAILED
    assert invitation.attempts == MAX_RETRY_ATTEMPTS
    assert invitation.error == "Cognito 暫時無法處理（InternalErrorException）"


@pytest.mark.parametrize(
    ("result", "status", "error"),
    [
        (InviteResult(InviteOutcome.EXISTS), InvitationStatus.EXISTS, None),
        (
            InviteResult(InviteOutcome.FAILED, "電子郵件地址無法使用"),
            InvitationStatus.FAILED,
            "電子郵件地址無法使用",
        ),
    ],
)
def test_invite_records_final_outcomes(
    invitation_service: InvitationService,
    inviter: FakeInviter,
    result: InviteResult,
    status: InvitationStatus,
    error: str | None,
) -> None:
    inviter.results["a@example.com"] = result

    [invitation] = invitation_service.invite(
        ["a@example.com"], invited_by=ADMIN
    )

    assert invitation.status is status
    assert invitation.error == error
    assert invitation.send_after is None
    assert invitation.sent_at is None


def test_send_due_sends_queued_invitations_next_day(
    invitation_service: InvitationService,
    inviter: FakeInviter,
    clock: FakeClock,
) -> None:
    emails = [f"u{i}@example.com" for i in range(5)]
    invitation_service.invite(emails, invited_by=ADMIN)
    inviter.invited.clear()

    # 還沒到隔天：不寄送。
    clock.now = TOMORROW - timedelta(minutes=1)
    assert invitation_service.send_due() == []
    assert inviter.invited == []

    # 隔天：依邀請順序寄出，額度再次用完時其餘的排到後天。
    clock.now = TOMORROW + timedelta(minutes=5)
    invitations = invitation_service.send_due()

    assert inviter.invited == emails[2:4]
    assert [(i.email, i.status) for i in invitations] == [
        ("u2@example.com", InvitationStatus.SENT),
        ("u3@example.com", InvitationStatus.SENT),
        ("u4@example.com", InvitationStatus.QUEUED),
    ]
    assert invitations[0].created_at == NOW
    assert invitations[0].invited_by == ADMIN
    assert invitations[0].sent_at == clock.now
    assert invitations[2].send_after == TOMORROW + timedelta(days=1)


def test_send_due_without_queued_invitations(
    invitation_service: InvitationService, inviter: FakeInviter
) -> None:
    invitation_service.invite(["a@example.com"], invited_by=ADMIN)

    assert invitation_service.send_due() == []
    assert inviter.invited == ["a@example.com"]


def test_recent_and_email_quota(
    invitation_service: InvitationService, clock: FakeClock
) -> None:
    invitation_service.invite(["a@example.com"], invited_by=ADMIN)
    clock.advance(60)
    invitation_service.invite(["b@example.com"], invited_by=ADMIN)

    assert [i.email for i in invitation_service.recent()] == [
        "b@example.com",
        "a@example.com",
    ]
    assert [i.email for i in invitation_service.recent(limit=1)] == [
        "b@example.com"
    ]
    assert invitation_service.email_quota().remaining == 0


def test_invitation_payload() -> None:
    invitation = Invitation(
        email="a@example.com",
        status=InvitationStatus.QUEUED,
        invited_by=ADMIN,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW + INVITATION_RETENTION,
        send_after=TOMORROW,
    )

    assert invitation.to_payload() == {
        "email": "a@example.com",
        "status": "queued",
        "invited_by": ADMIN,
        "created_at": "2026-09-27T12:00:00+00:00",
        "updated_at": "2026-09-27T12:00:00+00:00",
        "send_after": "2026-09-28T00:00:00+08:00",
        "sent_at": None,
        "attempts": 0,
        "error": None,
    }


# ── Cognito 邀請元件 ──────────────────────────────────────

CREATE_PARAMS = {
    "UserPoolId": USER_POOL_ID,
    "Username": "a@example.com",
    "UserAttributes": [
        {"Name": "email", "Value": "a@example.com"},
        {"Name": "email_verified", "Value": "true"},
    ],
    "DesiredDeliveryMediums": ["EMAIL"],
}
"""建立帳號並寄出邀請信的請求參數。"""

RESEND_PARAMS = {
    "UserPoolId": USER_POOL_ID,
    "Username": "a@example.com",
    "MessageAction": "RESEND",
    "DesiredDeliveryMediums": ["EMAIL"],
}
"""重寄邀請信的請求參數。"""

GET_USER_PARAMS = {"UserPoolId": USER_POOL_ID, "Username": "a@example.com"}
"""查詢帳號狀態的請求參數。"""


@pytest.fixture
def cognito() -> Any:
    """回傳不會連到 AWS 的 Cognito client。"""
    return boto3.client(
        "cognito-idp",
        region_name=REGION,
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def _user(status: str) -> dict[str, Any]:
    """回傳 ``AdminGetUser`` 的回應。"""
    return {"Username": "a@example.com", "UserStatus": status}


def test_cognito_inviter_creates_user(cognito: Any) -> None:
    with Stubber(cognito) as stubber:
        stubber.add_response("admin_create_user", {}, CREATE_PARAMS)

        result = CognitoInviter(cognito, USER_POOL_ID).invite("a@example.com")

        stubber.assert_no_pending_responses()
    assert result == InviteResult(InviteOutcome.SENT)


def test_cognito_inviter_resends_to_user_without_first_sign_in(
    cognito: Any,
) -> None:
    with Stubber(cognito) as stubber:
        stubber.add_client_error(
            "admin_create_user",
            service_error_code="UsernameExistsException",
            expected_params=CREATE_PARAMS,
        )
        stubber.add_response(
            "admin_get_user", _user("FORCE_CHANGE_PASSWORD"), GET_USER_PARAMS
        )
        stubber.add_response("admin_create_user", {}, RESEND_PARAMS)

        result = CognitoInviter(cognito, USER_POOL_ID).invite("a@example.com")

        stubber.assert_no_pending_responses()
    assert result == InviteResult(InviteOutcome.SENT)


def test_cognito_inviter_skips_registered_user(cognito: Any) -> None:
    with Stubber(cognito) as stubber:
        stubber.add_client_error(
            "admin_create_user", service_error_code="UsernameExistsException"
        )
        stubber.add_response(
            "admin_get_user", _user("CONFIRMED"), GET_USER_PARAMS
        )

        result = CognitoInviter(cognito, USER_POOL_ID).invite("a@example.com")

        stubber.assert_no_pending_responses()
    assert result == InviteResult(InviteOutcome.EXISTS)


def test_cognito_inviter_detects_quota_on_resend(cognito: Any) -> None:
    with Stubber(cognito) as stubber:
        stubber.add_client_error(
            "admin_create_user", service_error_code="UsernameExistsException"
        )
        stubber.add_response(
            "admin_get_user", _user("FORCE_CHANGE_PASSWORD"), GET_USER_PARAMS
        )
        stubber.add_client_error(
            "admin_create_user",
            service_error_code="LimitExceededException",
            service_message="Exceeded daily email limit for the operation.",
        )

        result = CognitoInviter(cognito, USER_POOL_ID).invite("a@example.com")

    assert result.outcome is InviteOutcome.QUOTA_EXCEEDED


@pytest.mark.parametrize(
    ("code", "message", "outcome", "error"),
    [
        (
            "LimitExceededException",
            "Exceeded daily email limit for the operation or the account.",
            InviteOutcome.QUOTA_EXCEEDED,
            "今天的寄信額度已用完",
        ),
        (
            # 錯誤代碼不同，但訊息指出寄信額度已用完。
            "CodeDeliveryFailureException",
            "Exceeded daily email limit for the operation or the account.",
            InviteOutcome.QUOTA_EXCEEDED,
            "今天的寄信額度已用完",
        ),
        (
            "TooManyRequestsException",
            "Too many requests",
            InviteOutcome.RETRY,
            "Cognito 暫時無法處理（TooManyRequestsException）",
        ),
        (
            "UnexpectedLambdaException",
            "Lambda failed",
            InviteOutcome.RETRY,
            "Cognito 暫時無法處理（UnexpectedLambdaException）",
        ),
        (
            "InvalidParameterException",
            "Invalid email address format.",
            InviteOutcome.FAILED,
            "電子郵件地址無法使用",
        ),
        (
            "CodeDeliveryFailureException",
            "Unable to deliver",
            InviteOutcome.FAILED,
            "邀請信無法寄達，請確認電子郵件地址",
        ),
        (
            "NotAuthorizedException",
            "Not authorized",
            InviteOutcome.FAILED,
            "無法寄出邀請（NotAuthorizedException）",
        ),
    ],
)
def test_cognito_inviter_classifies_errors(
    cognito: Any,
    code: str,
    message: str,
    outcome: InviteOutcome,
    error: str,
) -> None:
    with Stubber(cognito) as stubber:
        stubber.add_client_error(
            "admin_create_user",
            service_error_code=code,
            service_message=message,
        )

        result = CognitoInviter(cognito, USER_POOL_ID).invite("a@example.com")

    assert result == InviteResult(outcome, error)
