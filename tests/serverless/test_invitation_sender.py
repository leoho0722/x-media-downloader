"""排程寄送邀請 Lambda 的測試。"""

from types import SimpleNamespace

import pytest

from x_media_downloader.serverless import aws, invitation_sender
from x_media_downloader.serverless.invitations import InvitationService

from .conftest import USER_POOL_ID, FakeClock, FakeInviter, set_lambda_env


def _use_service(
    monkeypatch: pytest.MonkeyPatch, service: InvitationService
) -> None:
    """讓 handler 使用指定的邀請服務，不建立 AWS 資源。"""
    monkeypatch.setattr(
        invitation_sender,
        "aws",
        SimpleNamespace(
            setup_logging=lambda: None, invitation_service=lambda: service
        ),
    )


def test_handler_sends_due_invitations(
    monkeypatch: pytest.MonkeyPatch,
    invitation_service: InvitationService,
    inviter: FakeInviter,
    clock: FakeClock,
) -> None:
    emails = [f"u{i}@example.com" for i in range(3)]
    invitation_service.invite(emails, invited_by="admin@example.com")
    inviter.invited.clear()
    clock.advance(24 * 60 * 60)
    _use_service(monkeypatch, invitation_service)

    result = invitation_sender.handler({}, None)

    assert result == {"sent": 1}
    assert inviter.invited == ["u2@example.com"]


def test_handler_without_due_invitations(
    monkeypatch: pytest.MonkeyPatch, invitation_service: InvitationService
) -> None:
    _use_service(monkeypatch, invitation_service)

    assert invitation_sender.handler({}, None) == {}


def test_invitation_service_requires_user_pool(
    monkeypatch: pytest.MonkeyPatch, aws_environment: None
) -> None:
    set_lambda_env(monkeypatch)
    monkeypatch.delenv("XMD_USER_POOL_ID", raising=False)
    aws.reset()

    with pytest.raises(RuntimeError, match="XMD_USER_POOL_ID"):
        aws.invitation_service()

    monkeypatch.setenv("XMD_USER_POOL_ID", USER_POOL_ID)
    aws.reset()
    assert aws.invitation_service() is aws.invitation_service()
