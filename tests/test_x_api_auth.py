"""以 Consumer Key 與 Secret 換取 Bearer Token 的測試。"""

import base64
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from x_media_downloader.errors import AuthenticationError, ProviderError
from x_media_downloader.providers.x_api_auth import (
    TOKEN_URL,
    fetch_bearer_token,
)

SOURCE = "XMD_DEV_X_API_CONSUMER_KEY 與 XMD_DEV_X_API_CONSUMER_SECRET"
"""錯誤訊息中的憑證來源。"""


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    """提供測試用的 HTTP 客戶端。"""
    async with httpx.AsyncClient() as client:
        yield client


async def test_exchanges_url_encoded_keys_with_basic_auth(
    http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(TOKEN_URL).respond(
        json={"token_type": "bearer", "access_token": "AAAA%2FAAA%3D"}
    )

    token = await fetch_bearer_token(http, "key+1", "sec/ret", source=SOURCE)

    assert token == "AAAA%2FAAA%3D"
    request = route.calls.last.request
    # 依 X 的規定，先把 Consumer Key 與 Secret 做 URL 編碼。
    expected = base64.b64encode(b"key%2B1:sec%2Fret").decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    assert request.headers["Content-Type"] == (
        "application/x-www-form-urlencoded"
    )
    assert request.content == b"grant_type=client_credentials"


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_rejected_keys_raise_authentication_error(
    http: httpx.AsyncClient, respx_mock: respx.MockRouter, status: int
) -> None:
    respx_mock.post(TOKEN_URL).respond(status, json={"errors": []})

    with pytest.raises(AuthenticationError) as info:
        await fetch_bearer_token(http, "key", "wrong", source=SOURCE)

    assert f"HTTP {status}" in str(info.value)
    assert SOURCE in str(info.value)
    # 錯誤訊息不能包含憑證本身。
    assert "wrong" not in str(info.value)


async def test_server_error_raises_provider_error(
    http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TOKEN_URL).respond(503)

    with pytest.raises(ProviderError, match="HTTP 503"):
        await fetch_bearer_token(http, "key", "secret", source=SOURCE)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["bearer"]),
        httpx.Response(200, json={"token_type": "bearer"}),
        httpx.Response(200, json={"token_type": "mac", "access_token": "x"}),
        httpx.Response(200, json={"token_type": "bearer", "access_token": ""}),
    ],
)
async def test_invalid_response_raises_provider_error(
    http: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
    response: httpx.Response,
) -> None:
    respx_mock.post(TOKEN_URL).mock(return_value=response)

    with pytest.raises(ProviderError, match="格式不正確"):
        await fetch_bearer_token(http, "key", "secret", source=SOURCE)


async def test_network_error_raises_provider_error(
    http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TOKEN_URL).mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    with pytest.raises(ProviderError, match="無法連線到 X API"):
        await fetch_bearer_token(http, "key", "secret", source=SOURCE)
