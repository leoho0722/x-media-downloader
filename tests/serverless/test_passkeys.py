"""passkey 查詢的測試。"""

import logging
from datetime import UTC, datetime
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from x_media_downloader.logger import record_fields
from x_media_downloader.serverless.passkeys import (
    InvalidAccessTokenError,
    PasskeyDirectory,
    PasskeyLookupError,
)

from .conftest import REGION

ACCESS_TOKEN = "eyJ.access.token"
"""測試用的 access token。"""


@pytest.fixture
def client() -> Any:
    """回傳真正的 boto3 Cognito client，以 Stubber 模擬回應。"""
    return boto3.client("cognito-idp", region_name=REGION)


def _credential() -> dict[str, Any]:
    """回傳一筆 ``ListWebAuthnCredentials`` 的 passkey。"""
    return {
        "CredentialId": "credential-1",
        "FriendlyCredentialName": "MacBook",
        "RelyingPartyId": "xmd.auth.example.test",
        "AuthenticatorTransports": ["internal"],
        "CreatedAt": datetime(2026, 9, 28, tzinfo=UTC),
    }


def test_has_passkey_when_one_is_registered(client: Any) -> None:
    with Stubber(client) as stubber:
        stubber.add_response(
            "list_web_authn_credentials",
            {"Credentials": [_credential()]},
            {"AccessToken": ACCESS_TOKEN, "MaxResults": 1},
        )

        assert PasskeyDirectory(client).has_passkey(ACCESS_TOKEN) is True

        stubber.assert_no_pending_responses()


def test_has_no_passkey(client: Any) -> None:
    with Stubber(client) as stubber:
        stubber.add_response(
            "list_web_authn_credentials",
            {"Credentials": []},
            {"AccessToken": ACCESS_TOKEN, "MaxResults": 1},
        )

        assert PasskeyDirectory(client).has_passkey(ACCESS_TOKEN) is False


def test_rejected_access_token(client: Any) -> None:
    with Stubber(client) as stubber:
        stubber.add_client_error(
            "list_web_authn_credentials",
            service_error_code="NotAuthorizedException",
            service_message="Access Token has expired",
        )

        with pytest.raises(InvalidAccessTokenError):
            PasskeyDirectory(client).has_passkey(ACCESS_TOKEN)


def test_other_cognito_errors_are_logged_without_token(
    client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="xmd")
    with Stubber(client) as stubber:
        stubber.add_client_error(
            "list_web_authn_credentials",
            service_error_code="TooManyRequestsException",
            service_message="Too many requests",
        )

        with pytest.raises(PasskeyLookupError) as caught:
            PasskeyDirectory(client).has_passkey(ACCESS_TOKEN)

    assert not isinstance(caught.value, InvalidAccessTokenError)
    [record] = [r for r in caplog.records if r.name == "xmd.passkeys"]
    assert record.getMessage() == "無法向 Cognito 查詢 passkey"
    assert record_fields(record) == {"code": "TooManyRequestsException"}
    assert ACCESS_TOKEN not in caplog.text
