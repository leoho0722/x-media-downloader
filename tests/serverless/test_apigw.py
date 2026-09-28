"""API Gateway 共用工具的測試。"""

from typing import Any

import pytest

from x_media_downloader.serverless.apigw import client_ip

CLOUDFRONT_IP = "130.176.0.1"
"""CloudFront 連線到 API Gateway 的 IP。"""


def _event(forwarded: str | None, source: str = CLOUDFRONT_IP) -> Any:
    """建立帶有 ``X-Forwarded-For`` 與 ``sourceIp`` 的事件。"""
    headers = {} if forwarded is None else {"X-Forwarded-For": forwarded}
    return {
        "headers": headers,
        "requestContext": {"identity": {"sourceIp": source}},
    }


@pytest.mark.parametrize(
    ("forwarded", "expected"),
    [
        # CloudFront 附加使用者的 IP，API Gateway 再附加 CloudFront 的 IP。
        (f"198.51.100.7, {CLOUDFRONT_IP}", "198.51.100.7"),
        # 使用者自己送的 X-Forwarded-For 只會在前面，不會被採用。
        (f"1.2.3.4, 198.51.100.7, {CLOUDFRONT_IP}", "198.51.100.7"),
        # API Gateway 沒有附加時，最後一個就是使用者的 IP。
        ("198.51.100.7", "198.51.100.7"),
        (f"2001:db8::1,{CLOUDFRONT_IP}", "2001:db8::1"),
    ],
)
def test_client_ip_behind_cloudfront(forwarded: str, expected: str) -> None:
    assert client_ip(_event(forwarded)) == expected


def test_client_ip_without_forwarded_header() -> None:
    assert client_ip(_event(None, source="203.0.113.5")) == "203.0.113.5"


def test_client_ip_header_name_is_case_insensitive() -> None:
    event = _event(None)
    event["headers"] = {"x-forwarded-for": f"198.51.100.7, {CLOUDFRONT_IP}"}

    assert client_ip(event) == "198.51.100.7"


def test_client_ip_without_request_context() -> None:
    assert client_ip({}) == ""
