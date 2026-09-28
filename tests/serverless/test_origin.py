"""確認 API 請求經由 CloudFront 轉送的測試。"""

from typing import Any

import boto3
import pytest

from x_media_downloader.serverless.origin import (
    ORIGIN_VERIFY_HEADER,
    OriginVerifier,
    load_origin_verifier,
)

from .conftest import ORIGIN_HEADERS, ORIGIN_SECRET, REGION


def _event(headers: dict[str, Any] | None) -> dict[str, Any]:
    """建立帶有 ``headers`` 的 API Gateway 事件。"""
    return {"httpMethod": "GET", "resource": "/api/quota", "headers": headers}


def test_accepts_value_added_by_cloudfront(
    origin_verifier: OriginVerifier,
) -> None:
    assert origin_verifier.verify(_event(ORIGIN_HEADERS))
    assert origin_verifier.verify(
        _event({ORIGIN_VERIFY_HEADER.lower(): ORIGIN_SECRET})
    )


@pytest.mark.parametrize(
    "headers",
    [
        None,
        {},
        {ORIGIN_VERIFY_HEADER: ""},
        {ORIGIN_VERIFY_HEADER: "wrong"},
        {ORIGIN_VERIFY_HEADER: ORIGIN_SECRET.upper()},
        {ORIGIN_VERIFY_HEADER: f" {ORIGIN_SECRET}"},
        {ORIGIN_VERIFY_HEADER: "\ud800"},
        {ORIGIN_VERIFY_HEADER: ["not", "a", "string"]},
        {"X-Origin": ORIGIN_SECRET},
    ],
)
def test_rejects_missing_or_wrong_value(
    origin_verifier: OriginVerifier, headers: dict[str, Any] | None
) -> None:
    assert not origin_verifier.verify(_event(headers))


def test_empty_secret_is_a_configuration_error() -> None:
    with pytest.raises(ValueError, match="不能是空的"):
        OriginVerifier("")


def test_secret_is_hidden_from_repr(origin_verifier: OriginVerifier) -> None:
    assert ORIGIN_SECRET not in repr(origin_verifier)
    assert ORIGIN_SECRET not in str(origin_verifier)


def test_loads_secret_from_secrets_manager(origin_secret: str) -> None:
    client = boto3.client("secretsmanager", region_name=REGION)

    verifier = load_origin_verifier(client, origin_secret)

    assert verifier.verify(_event(ORIGIN_HEADERS))
    assert not verifier.verify(_event({ORIGIN_VERIFY_HEADER: "wrong"}))
