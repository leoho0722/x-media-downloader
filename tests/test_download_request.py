"""下載請求格式（POST /api/jobs 的 body 與 CLI 的 urls.json）的測試。"""

import json
from pathlib import Path
from typing import Any

import pytest

from x_media_downloader.download_request import (
    DownloadRequest,
    InvalidDownloadRequestError,
    load_urls_file,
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
        (["1"], "必須是 JSON 物件"),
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


def test_load_urls_file_keeps_order() -> None:
    urls = load_urls_file('{"urls": ["https://x.com/a/status/2", "1"]}')

    assert urls == ("https://x.com/a/status/2", "1")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "必須是 JSON"),
        ('["1"]', "必須是 JSON 物件"),
        ("{}", "請提供至少一個推文網址（urls）"),
        ('{"urls": []}', "請提供至少一個推文網址（urls）"),
        ('{"urls": [1]}', "請提供至少一個推文網址（urls）"),
        (
            '{"urls": ["1"], "note": "x", "extra": 1}',
            "只能包含 urls 陣列，不支援的欄位：extra、note$",
        ),
        (
            '{"urls": ["1"], "include_quoted": false}',
            "不支援的欄位：include_quoted（要下載被引用推文請改用"
            " --include-quoted）",
        ),
    ],
)
def test_load_urls_file_rejects_invalid_content(
    text: str, message: str
) -> None:
    with pytest.raises(InvalidDownloadRequestError, match=message):
        load_urls_file(text)


def test_urls_example_is_valid_for_cli_and_api() -> None:
    text = URLS_EXAMPLE.read_bytes()

    urls = load_urls_file(text)

    assert len(urls) == 3
    # 同一份檔案也是合法的 POST /api/jobs body。
    assert DownloadRequest.from_payload(json.loads(text)) == DownloadRequest(
        urls=urls, include_quoted=False
    )
