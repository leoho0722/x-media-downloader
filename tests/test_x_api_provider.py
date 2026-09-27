"""X 官方 API v2 Provider 的測試。"""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import respx

from x_media_downloader.errors import (
    AuthenticationError,
    ProviderError,
    RateLimitError,
)
from x_media_downloader.models import MediaType, VideoVariant
from x_media_downloader.providers.x_api_provider import (
    DEFAULT_BASE_URL,
    XApiProvider,
)

TWEETS_URL = f"{DEFAULT_BASE_URL}/tweets"
"""``GET /2/tweets`` 的完整網址。"""

TOKEN = "test-bearer-token"
"""測試用的 Bearer Token。"""

LOOKUP_RESPONSE = {
    "data": [
        {
            "id": "100",
            "author_id": "1",
            "attachments": {"media_keys": ["3_1", "7_2", "16_3"]},
            "referenced_tweets": [
                {"type": "replied_to", "id": "50"},
                {"type": "quoted", "id": "200"},
            ],
        },
        {"id": "101", "author_id": "1"},
    ],
    "includes": {
        "media": [
            {
                "media_key": "3_1",
                "type": "photo",
                "url": "https://pbs.twimg.com/media/PHOTO.jpg",
            },
            {
                "media_key": "7_2",
                "type": "video",
                "preview_image_url": "https://pbs.twimg.com/thumb/V.jpg",
                "duration_ms": 15250,
                "variants": [
                    {
                        "bit_rate": 256000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/v/480x270/a.mp4",
                    },
                    {
                        "content_type": "application/x-mpegURL",
                        "url": "https://video.twimg.com/pl/a.m3u8",
                    },
                ],
            },
            {
                "media_key": "16_3",
                "type": "animated_gif",
                "variants": [
                    {
                        "bit_rate": 0,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/tweet_video/G.mp4",
                    }
                ],
            },
            {
                "media_key": "3_9",
                "type": "photo",
                "url": "https://pbs.twimg.com/media/QUOTED.png",
            },
        ],
        "users": [
            {"id": "1", "username": "alice"},
            {"id": "2", "username": "bob"},
        ],
        "tweets": [
            {
                "id": "200",
                "author_id": "2",
                "attachments": {"media_keys": ["3_9"]},
            }
        ],
    },
    "errors": [
        {
            "value": "404",
            "detail": "Could not find tweet with ids: [404].",
            "title": "Not Found Error",
            "resource_type": "tweet",
            "parameter": "ids",
            "resource_id": "404",
            "type": "https://api.x.com/2/problems/resource-not-found",
        }
    ],
}
"""包含照片、影片、GIF、引用推文與找不到推文的查詢回應。"""


@pytest.fixture
async def provider() -> AsyncIterator[XApiProvider]:
    """提供已開啟、使用共用 HTTP 客戶端的 Provider。"""
    async with (
        httpx.AsyncClient() as http,
        XApiProvider(TOKEN, http=http) as p,
    ):
        yield p


async def test_get_tweets_sends_expected_request(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(TWEETS_URL).respond(json={"data": []})

    await provider.get_tweets(["1", "2"])

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    params = request.url.params
    assert params["ids"] == "1,2"
    assert "attachments.media_keys" in params["expansions"].split(",")
    assert "referenced_tweets.id.attachments.media_keys" in params[
        "expansions"
    ].split(",")
    assert set(params["media.fields"].split(",")) >= {
        "type",
        "url",
        "variants",
        "preview_image_url",
        "duration_ms",
    }
    assert params["user.fields"] == "username"


async def test_get_tweets_parses_media_quotes_and_failures(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)

    result = await provider.get_tweets(["100", "101", "404"])

    first, second = result.tweets
    assert first.id == "100"
    assert first.author == "alice"
    assert [m.type for m in first.media] == [
        MediaType.PHOTO,
        MediaType.VIDEO,
        MediaType.ANIMATED_GIF,
    ]
    assert first.media[0].url == "https://pbs.twimg.com/media/PHOTO.jpg"
    assert first.media[0].preview_url is None
    assert first.media[1].preview_url == "https://pbs.twimg.com/thumb/V.jpg"
    assert first.media[1].duration_ms == 15250
    assert first.media[2].duration_ms is None
    assert first.media[1].variants == (
        VideoVariant(
            "https://video.twimg.com/v/480x270/a.mp4", "video/mp4", 256000
        ),
        VideoVariant(
            "https://video.twimg.com/pl/a.m3u8", "application/x-mpegURL"
        ),
    )
    assert first.quoted is not None
    assert first.quoted.id == "200"
    assert first.quoted.author == "bob"
    assert first.quoted.media[0].url == (
        "https://pbs.twimg.com/media/QUOTED.png"
    )

    assert second.id == "101"
    assert second.media == ()
    assert second.quoted is None

    [failure] = result.failures
    assert failure.tweet_id == "404"
    assert failure.reason == "Could not find tweet with ids: [404]."


async def test_errors_for_expanded_objects_are_not_failures(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={
            "data": [
                {
                    "id": "100",
                    "author_id": "1",
                    "referenced_tweets": [{"type": "quoted", "id": "200"}],
                }
            ],
            "includes": {"users": [{"id": "1", "username": "alice"}]},
            "errors": [
                {
                    "value": "200",
                    "detail": "Could not find tweet with "
                    "referenced_tweets.id: [200].",
                    "parameter": "referenced_tweets.id",
                    "resource_id": "200",
                }
            ],
        }
    )

    result = await provider.get_tweets(["100"])

    assert [t.id for t in result.tweets] == ["100"]
    assert result.tweets[0].quoted is None
    assert result.failures == []


async def test_missing_tweet_without_error_is_a_failure(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(json={})

    result = await provider.get_tweets(["100"])

    assert result.tweets == []
    assert result.failures[0].reason == "X API 未回傳此推文"


async def test_unknown_media_types_are_ignored(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={
            "data": [
                {"id": "1", "attachments": {"media_keys": ["x_1", "3_2"]}}
            ],
            "includes": {
                "media": [
                    {"media_key": "x_1", "type": "hologram"},
                    {
                        "media_key": "3_2",
                        "type": "photo",
                        "url": "https://pbs.twimg.com/media/P.jpg",
                    },
                ]
            },
        }
    )

    result = await provider.get_tweets(["1"])

    assert [m.key for m in result.tweets[0].media] == ["3_2"]


async def test_get_tweets_batches_one_hundred_ids_per_request(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        """把請求中的每個 ID 都當成存在的推文回傳。"""
        ids = request.url.params["ids"].split(",")
        return httpx.Response(
            200, json={"data": [{"id": i, "author_id": "1"} for i in ids]}
        )

    route = respx_mock.get(TWEETS_URL).mock(side_effect=respond)
    tweet_ids = [str(i) for i in range(1, 251)]

    result = await provider.get_tweets(tweet_ids)

    sizes = [
        len(call.request.url.params["ids"].split(",")) for call in route.calls
    ]
    assert sizes == [100, 100, 50]
    assert [t.id for t in result.tweets] == tweet_ids


async def test_unauthorized_raises_authentication_error(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        401, json={"title": "Unauthorized", "detail": "Unauthorized"}
    )

    with pytest.raises(AuthenticationError, match="XMD_X_API_BEARER_TOKEN"):
        await provider.get_tweets(["1"])


async def test_unauthorized_names_credential_source(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(401, json={"title": "Unauthorized"})

    async with XApiProvider(
        "token", credential_source="XMD_PROD_X_API_BEARER_TOKEN"
    ) as provider:
        with pytest.raises(
            AuthenticationError, match="請確認 XMD_PROD_X_API_BEARER_TOKEN"
        ):
            await provider.get_tweets(["1"])


async def test_rate_limit_raises_with_reset_time(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        429,
        json={"title": "Too Many Requests"},
        headers={"x-rate-limit-reset": "1767225600"},
    )

    with pytest.raises(RateLimitError) as info:
        await provider.get_tweets(["1"])

    assert info.value.reset_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert "2026-01-01T00:00:00+00:00 重置" in str(info.value)


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
        httpx.ProxyError("403 Forbidden"),
    ],
)
async def test_network_errors_raise_provider_error(
    provider: XApiProvider,
    respx_mock: respx.MockRouter,
    error: httpx.TransportError,
) -> None:
    respx_mock.get(TWEETS_URL).mock(side_effect=error)

    with pytest.raises(ProviderError, match="無法連線到 X API"):
        await provider.get_tweets(["1"])


async def test_invalid_json_raises_provider_error(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(200, text="<html>maintenance</html>")

    with pytest.raises(ProviderError, match="內容格式不正確"):
        await provider.get_tweets(["1"])


async def test_other_errors_raise_provider_error_with_detail(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        403,
        content=json.dumps(
            {"title": "Client Forbidden", "detail": "Not enrolled"}
        ),
    )

    with pytest.raises(ProviderError, match="HTTP 403：Not enrolled"):
        await provider.get_tweets(["1"])


async def test_non_json_error_body_is_reported(
    provider: XApiProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(502, text="Bad Gateway")

    with pytest.raises(ProviderError, match="HTTP 502：Bad Gateway"):
        await provider.get_tweets(["1"])


async def test_provider_creates_and_closes_its_own_client(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(json={"data": []})
    provider = XApiProvider(TOKEN)

    async with provider:
        await provider.get_tweets(["1"])
        http = provider._http
        assert http is not None

    assert http.is_closed


async def test_shared_client_is_left_open() -> None:
    async with httpx.AsyncClient() as http:
        async with XApiProvider(TOKEN, http=http):
            pass

        assert not http.is_closed


async def test_bearer_token_is_not_set_on_shared_client() -> None:
    async with httpx.AsyncClient() as http, XApiProvider(TOKEN, http=http):
        assert "Authorization" not in http.headers
