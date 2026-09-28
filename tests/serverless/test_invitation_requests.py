"""使用者申請邀請與管理員核准、拒絕的測試。"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from x_media_downloader.logger import record_fields
from x_media_downloader.serverless.invitation_requests import (
    DailyLimitError,
    InvitationRequestService,
    RequestOutcome,
    TooManyRequestsError,
)
from x_media_downloader.serverless.invitations import (
    INVITATION_RETENTION,
    Invitation,
    InvitationRepository,
    InvitationService,
    InvitationStatus,
)

from .conftest import REQUEST_LIMITS, FakeClock, FakeCognitoIdp

IP = "198.51.100.7"
"""申請者的 IP。"""


def _emails(count: int) -> list[str]:
    """回傳 ``count`` 個不同的電子郵件。"""
    return [f"new{n}@example.com" for n in range(count)]


def _submit_all(
    service: InvitationRequestService, emails: list[str]
) -> list[RequestOutcome]:
    """以不同的 IP 送出每一筆申請（不受每個 IP 的上限影響）。"""
    return [
        service.submit(email, client_ip=f"203.0.113.{n}")
        for n, email in enumerate(emails)
    ]


def _counters(usage_table: Any) -> list[dict[str, Any]]:
    """回傳每日用量資料表中與申請有關的計數。"""
    return [
        item
        for item in usage_table.scan()["Items"]
        if str(item["usage_key"]).startswith("invitation-request")
    ]


# ── 送出申請 ──────────────────────────────────────────────


def test_submit_creates_pending_request(
    invitation_request_service: InvitationRequestService,
    invitation_repository: InvitationRepository,
    clock: FakeClock,
) -> None:
    outcome = invitation_request_service.submit(
        "new@example.com", client_ip=IP
    )

    assert outcome is RequestOutcome.CREATED
    request = invitation_repository.get("new@example.com")
    assert request == Invitation(
        email="new@example.com",
        status=InvitationStatus.REQUESTED,
        invited_by="",
        created_at=clock.now,
        updated_at=clock.now,
        expires_at=clock.now + INVITATION_RETENTION,
    )


def test_repeated_request_is_ignored(
    invitation_request_service: InvitationRequestService,
    usage_table: Any,
) -> None:
    first = invitation_request_service.submit("new@example.com", client_ip=IP)
    second = invitation_request_service.submit(
        "new@example.com", client_ip="203.0.113.1"
    )

    assert (first, second) == (RequestOutcome.CREATED, RequestOutcome.IGNORED)
    [daily] = [
        item
        for item in _counters(usage_table)
        if str(item["usage_key"]).startswith("invitation-requests#")
    ]
    assert daily["request_count"] == 1


def test_existing_account_is_ignored(
    invitation_request_service: InvitationRequestService,
    invitation_repository: InvitationRepository,
    cognito_idp: FakeCognitoIdp,
) -> None:
    # Cognito 的帳號名稱就是電子郵件（見 CognitoInviter）。
    cognito_idp.add_user("member@example.com", "member@example.com")

    outcome = invitation_request_service.submit(
        "member@example.com", client_ip=IP
    )

    assert outcome is RequestOutcome.IGNORED
    assert invitation_repository.get("member@example.com") is None


@pytest.mark.parametrize(
    "status",
    [
        InvitationStatus.SENT,
        InvitationStatus.QUEUED,
        InvitationStatus.FAILED,
        InvitationStatus.REJECTED,
    ],
)
def test_existing_invitation_is_left_unchanged(
    invitation_request_service: InvitationRequestService,
    invitation_repository: InvitationRepository,
    clock: FakeClock,
    status: InvitationStatus,
) -> None:
    existing = Invitation(
        email="known@example.com",
        status=status,
        invited_by="admin@example.com",
        created_at=clock.now,
        updated_at=clock.now,
        expires_at=clock.now + INVITATION_RETENTION,
    )
    invitation_repository.save(existing)
    clock.advance(60)

    outcome = invitation_request_service.submit(
        "known@example.com", client_ip=IP
    )

    assert outcome is RequestOutcome.IGNORED
    assert invitation_repository.get("known@example.com") == existing


def test_account_lookup_errors_do_not_block_requests(
    invitation_request_service: InvitationRequestService,
    invitation_repository: InvitationRepository,
    cognito_idp: FakeCognitoIdp,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="xmd")
    cognito_idp.errors["admin_get_user"] = ("InternalErrorException", "x")

    outcome = invitation_request_service.submit(
        "new@example.com", client_ip=IP
    )

    assert outcome is RequestOutcome.CREATED
    assert invitation_repository.get("new@example.com") is not None
    [record] = [
        r for r in caplog.records if r.name == "xmd.invitation_requests"
    ]
    assert record_fields(record) == {"code": "InternalErrorException"}


# ── 每個 IP 的上限 ────────────────────────────────────────


def test_ip_limit_per_hour(
    invitation_request_service: InvitationRequestService,
    invitation_repository: InvitationRepository,
    clock: FakeClock,
) -> None:
    limit = REQUEST_LIMITS.per_ip_per_hour
    emails = _emails(limit + 2)
    for email in emails[:limit]:
        invitation_request_service.submit(email, client_ip=IP)

    with pytest.raises(TooManyRequestsError):
        invitation_request_service.submit(emails[limit], client_ip=IP)
    assert invitation_repository.get(emails[limit]) is None

    # 其他 IP 不受影響；下一個小時重新計算。
    invitation_request_service.submit(emails[limit], client_ip="203.0.113.9")
    clock.advance(3600)
    invitation_request_service.submit(emails[limit + 1], client_ip=IP)


def test_ignored_requests_count_toward_ip_limit(
    invitation_request_service: InvitationRequestService,
) -> None:
    for _ in range(REQUEST_LIMITS.per_ip_per_hour):
        invitation_request_service.submit("same@example.com", client_ip=IP)

    with pytest.raises(TooManyRequestsError):
        invitation_request_service.submit("other@example.com", client_ip=IP)


def test_ip_is_not_stored(
    invitation_request_service: InvitationRequestService,
    usage_table: Any,
    clock: FakeClock,
) -> None:
    invitation_request_service.submit("new@example.com", client_ip=IP)

    [ip_counter] = [
        item
        for item in _counters(usage_table)
        if str(item["usage_key"]).startswith("invitation-request-ip#")
    ]
    assert IP not in str(usage_table.scan()["Items"])
    # 計數在下一個小時結束時由 TTL 刪除。
    window = clock.now.replace(minute=0, second=0, microsecond=0)
    assert ip_counter["expires_at"] == int(
        (window + timedelta(hours=2)).timestamp()
    )


# ── 每天的上限 ───────────────────────────────────────────


def test_daily_limit(
    invitation_request_service: InvitationRequestService,
    invitation_repository: InvitationRepository,
    clock: FakeClock,
) -> None:
    emails = _emails(REQUEST_LIMITS.daily + 1)
    _submit_all(invitation_request_service, emails[:-1])

    with pytest.raises(DailyLimitError):
        invitation_request_service.submit(emails[-1], client_ip="192.0.2.1")
    assert invitation_repository.get(emails[-1]) is None

    # 台灣時間隔天零點之後重新計算。
    clock.now = datetime(2026, 9, 27, 16, 0, tzinfo=UTC)
    outcome = invitation_request_service.submit(
        emails[-1], client_ip="192.0.2.1"
    )
    assert outcome is RequestOutcome.CREATED


def test_ignored_requests_do_not_use_daily_limit(
    invitation_request_service: InvitationRequestService,
) -> None:
    _submit_all(invitation_request_service, _emails(REQUEST_LIMITS.daily))

    outcome = invitation_request_service.submit(
        "new0@example.com", client_ip="192.0.2.1"
    )

    assert outcome is RequestOutcome.IGNORED


# ── 管理員核准與拒絕 ──────────────────────────────────────


def test_approving_request_sends_invitation(
    invitation_request_service: InvitationRequestService,
    invitation_service: InvitationService,
    invitation_repository: InvitationRepository,
) -> None:
    invitation_request_service.submit("new@example.com", client_ip=IP)

    [invitation] = invitation_service.invite(
        ["new@example.com"], invited_by="admin@example.com"
    )

    assert invitation.status is InvitationStatus.SENT
    assert invitation.invited_by == "admin@example.com"
    assert invitation_repository.get("new@example.com") == invitation


def test_rejecting_request(
    invitation_request_service: InvitationRequestService,
    invitation_service: InvitationService,
    invitation_repository: InvitationRepository,
    clock: FakeClock,
) -> None:
    invitation_request_service.submit("new@example.com", client_ip=IP)
    clock.advance(60)

    [rejected] = invitation_service.reject(
        ["new@example.com"], rejected_by="admin@example.com"
    )

    assert rejected.status is InvitationStatus.REJECTED
    assert rejected.invited_by == "admin@example.com"
    assert rejected.updated_at == clock.now
    assert rejected.expires_at == clock.now + INVITATION_RETENTION
    assert invitation_repository.get("new@example.com") == rejected
    # 拒絕後再申請不會重新列出。
    outcome = invitation_request_service.submit(
        "new@example.com", client_ip="192.0.2.1"
    )
    assert outcome is RequestOutcome.IGNORED


def test_reject_skips_emails_that_are_not_pending(
    invitation_service: InvitationService,
    invitation_repository: InvitationRepository,
) -> None:
    [sent] = invitation_service.invite(
        ["member@example.com"], invited_by="admin@example.com"
    )

    rejected = invitation_service.reject(
        ["member@example.com", "unknown@example.com"],
        rejected_by="admin@example.com",
    )

    assert rejected == []
    assert invitation_repository.get("member@example.com") == sent
    assert invitation_repository.get("unknown@example.com") is None
