"""Cognito 自訂訊息 Lambda 的測試。"""

import logging
from typing import Any

import boto3
import pytest

from x_media_downloader.serverless import aws
from x_media_downloader.serverless.messages import (
    INVITE_SUBJECT,
    customize_message,
    handler,
    invitation_email,
)
from x_media_downloader.serverless.usage import EmailBudget

from .conftest import REGION, set_lambda_env

WEB_URL = "https://d111.cloudfront.net/"
"""測試用的 Web 網址。"""


def _event(trigger: str) -> dict[str, Any]:
    """建立 Cognito 自訂訊息事件。"""
    return {
        "version": "1",
        "triggerSource": trigger,
        "region": REGION,
        "userPoolId": "ap-northeast-1_TEST",
        "userName": "a@example.com",
        "request": {
            "userAttributes": {"email": "a@example.com"},
            "codeParameter": "{####}",
            "usernameParameter": "{username}",
        },
        "response": {
            "smsMessage": None,
            "emailMessage": None,
            "emailSubject": None,
        },
    }


def test_invitation_message_includes_link_and_placeholders(
    budget: EmailBudget,
) -> None:
    event = customize_message(
        _event("CustomMessage_AdminCreateUser"),
        budget=budget,
        web_url=lambda: WEB_URL,
    )

    response = event["response"]
    assert response["emailSubject"] == INVITE_SUBJECT
    message = response["emailMessage"]
    # Cognito 要求邀請信包含帳號與臨時密碼的佔位字串。
    assert "{username}" in message
    assert "{####}" in message
    assert f'<a href="{WEB_URL}">前往 X 媒體下載器登入</a>' in message
    assert budget.status().used == 1


def test_invitation_message_escapes_url() -> None:
    message = invitation_email(
        username="{username}",
        code="{####}",
        url='https://example.com/?a=1&b="2"',
    )

    assert 'href="https://example.com/?a=1&amp;b=&quot;2&quot;"' in message


def test_invitation_message_without_url(
    budget: EmailBudget, caplog: pytest.LogCaptureFixture
) -> None:
    def broken_url() -> str:
        raise RuntimeError("SSM 無法連線")

    event = customize_message(
        _event("CustomMessage_AdminCreateUser"),
        budget=budget,
        web_url=broken_url,
    )

    assert "請向邀請你的人索取網站網址" in event["response"]["emailMessage"]
    assert "無法取得 Web 網址" in caplog.text


@pytest.mark.parametrize(
    "trigger",
    ["CustomMessage_ForgotPassword", "CustomMessage_VerifyUserAttribute"],
)
def test_other_messages_are_counted_but_unchanged(
    budget: EmailBudget, trigger: str
) -> None:
    event = _event(trigger)

    result = customize_message(event, budget=budget, web_url=lambda: WEB_URL)

    assert result["response"] == _event(trigger)["response"]
    assert budget.status().used == 1


def test_budget_failure_does_not_block_email(
    budget: EmailBudget, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenBudget:
        def record(self) -> int:
            raise RuntimeError("DynamoDB 無法連線")

    event = customize_message(
        _event("CustomMessage_AdminCreateUser"),
        budget=BrokenBudget(),  # type: ignore[arg-type]
        web_url=lambda: WEB_URL,
    )

    assert event["response"]["emailSubject"] == INVITE_SUBJECT
    assert "無法記錄寄信數量" in caplog.text


def test_malformed_event_keeps_default_message(
    budget: EmailBudget, caplog: pytest.LogCaptureFixture
) -> None:
    event = _event("CustomMessage_AdminCreateUser")
    event["request"] = "not a mapping"

    result = customize_message(event, budget=budget, web_url=lambda: WEB_URL)

    assert result["response"]["emailMessage"] is None
    assert "無法產生邀請信" in caplog.text


def test_handler_reads_web_url_from_ssm(
    monkeypatch: pytest.MonkeyPatch,
    usage_table: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    set_lambda_env(monkeypatch)
    monkeypatch.setenv("XMD_WEB_URL_PARAMETER", "/xmd/web-url")
    boto3.client("ssm", region_name=REGION).put_parameter(
        Name="/xmd/web-url", Value=WEB_URL, Type="String"
    )
    aws.reset()
    caplog.set_level(logging.INFO, logger="xmd")

    event = handler(_event("CustomMessage_AdminCreateUser"), None)

    assert WEB_URL in event["response"]["emailMessage"]
    assert aws.email_budget().status().used == 1


def test_handler_keeps_default_message_when_misconfigured(
    monkeypatch: pytest.MonkeyPatch,
    aws_environment: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 缺少必要的環境變數：不能讓 Cognito 的寄信失敗。
    for name in ("XMD_JOBS_TABLE", "XMD_USAGE_TABLE"):
        monkeypatch.delenv(name, raising=False)
    aws.reset()
    event = _event("CustomMessage_AdminCreateUser")

    result = handler(event, None)

    assert result["response"]["emailMessage"] is None
    assert "無法載入設定" in caplog.text
