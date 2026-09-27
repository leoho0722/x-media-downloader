"""下載請求格式（CLI 的 urls.json 與 POST /api/jobs 的 body）的測試。"""

from pathlib import Path
from typing import Any

import pytest

from x_media_downloader.download_request import (
    DownloadRequest,
    InvalidDownloadRequestError,
)

URLS_EXAMPLE = Path(__file__).resolve().parents[1] / "urls.example.json"
"""repository 中的 urls.json 範本。"""


def test_from_payload_keeps_order_and_defaults() -> None:
    request = DownloadRequest.from_payload(
        {"urls": ["https://x.com/a/status/2", "1"], "extra": "ignored"}
    )

    assert request == DownloadRequest(
        urls=("https://x.com/a/status/2", "1"), include_quoted=False
    )


def test_from_payload_reads_include_quoted() -> None:
    request = DownloadRequest.from_payload(
        {"urls": ["1"], "include_quoted": True}
    )

    assert request.include_quoted is True


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (["1"], "請求內容必須是 JSON 物件"),
        ({}, "請提供至少一個推文網址（urls）"),
        ({"urls": []}, "請提供至少一個推文網址（urls）"),
        ({"urls": "1"}, "請提供至少一個推文網址（urls）"),
        ({"urls": [1]}, "請提供至少一個推文網址（urls）"),
        (
            {"urls": ["1"], "include_quoted": "yes"},
            "include_quoted 必須是布林值",
        ),
    ],
)
def test_from_payload_rejects_invalid_content(
    payload: Any, message: str
) -> None:
    with pytest.raises(InvalidDownloadRequestError, match=message):
        DownloadRequest.from_payload(payload)


def test_from_json_rejects_invalid_json() -> None:
    with pytest.raises(InvalidDownloadRequestError, match="必須是 JSON"):
        DownloadRequest.from_json("not json")


def test_urls_example_is_valid() -> None:
    request = DownloadRequest.from_json(URLS_EXAMPLE.read_bytes())

    assert len(request.urls) == 3
    assert request.include_quoted is False
