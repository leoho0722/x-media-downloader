"""推文網址解析的測試。"""

import pytest

from x_media_downloader.errors import InvalidTweetReferenceError
from x_media_downloader.tweet_url import parse_tweet_id, parse_tweet_ids

TWEET_ID = "1234567890123456789"
"""測試用的推文 ID。"""


@pytest.mark.parametrize(
    "value",
    [
        TWEET_ID,
        f" {TWEET_ID} ",
        f"https://x.com/someone/status/{TWEET_ID}",
        f"https://twitter.com/someone/status/{TWEET_ID}",
        f"https://www.x.com/someone/status/{TWEET_ID}",
        f"https://mobile.twitter.com/someone/status/{TWEET_ID}",
        f"http://x.com/someone/status/{TWEET_ID}",
        f"x.com/someone/status/{TWEET_ID}",
        f"https://x.com/someone/status/{TWEET_ID}?s=20&t=abc",
        f"https://x.com/someone/status/{TWEET_ID}/photo/2",
        f"https://x.com/someone/status/{TWEET_ID}/video/1",
        f"https://x.com/i/web/status/{TWEET_ID}",
        f"https://x.com/i/status/{TWEET_ID}",
        f"https://twitter.com/someone/statuses/{TWEET_ID}",
    ],
)
def test_parse_tweet_id_accepts_supported_forms(value: str) -> None:
    assert parse_tweet_id(value) == TWEET_ID


@pytest.mark.parametrize(
    "value",
    [
        "",
        "abc",
        "https://example.com/someone/status/123",
        "https://notx.com/someone/status/123",
        "https://x.com.evil.test/someone/status/123",
        "https://x.com/someone",
        "https://x.com/someone/status/",
        "https://x.com/someone/status/abc",
        "ftp://x.com/someone/status/123",
    ],
)
def test_parse_tweet_id_rejects_other_input(value: str) -> None:
    with pytest.raises(InvalidTweetReferenceError):
        parse_tweet_id(value)


def test_parse_tweet_ids_deduplicates_and_keeps_order() -> None:
    ids = parse_tweet_ids(
        [
            "https://x.com/a/status/2",
            "1",
            "https://twitter.com/a/status/2/photo/1",
        ]
    )

    assert ids == ["2", "1"]


def test_parse_tweet_ids_reports_every_invalid_value() -> None:
    with pytest.raises(InvalidTweetReferenceError) as info:
        parse_tweet_ids(["1", "bad", "https://example.com/a/status/2"])

    assert info.value.values == ("bad", "https://example.com/a/status/2")
