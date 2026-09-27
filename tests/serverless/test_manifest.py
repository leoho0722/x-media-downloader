"""媒體清單（JSON）的測試。"""

import json

import pytest

from x_media_downloader.downloader import DownloadTask
from x_media_downloader.models import MediaType
from x_media_downloader.serverless.manifest import (
    Manifest,
    ManifestError,
    ManifestItem,
    split_tweet_key,
    tweet_key,
)

PHOTO_URL = "https://pbs.twimg.com/media/A?format=jpg&name=orig"
"""照片的原始畫質網址。"""

VIDEO_URL = "https://video.twimg.com/v/1280x720/hi.mp4"
"""影片的最高位元率網址。"""

TASKS = [
    DownloadTask(
        tweet_id="100",
        author="alice",
        media_type=MediaType.PHOTO,
        url=PHOTO_URL,
        key="alice/100/image_1.jpg",
        thumbnail_url="https://pbs.twimg.com/media/A?format=jpg&name=small",
    ),
    DownloadTask(
        tweet_id="100",
        author="alice",
        media_type=MediaType.VIDEO,
        url=VIDEO_URL,
        key="alice/100/video_2.mp4",
        thumbnail_url="https://pbs.twimg.com/thumb/V.jpg",
        duration_ms=15250,
    ),
    DownloadTask(
        tweet_id="200",
        author="bob_x",
        media_type=MediaType.ANIMATED_GIF,
        url="https://video.twimg.com/tweet_video/G.mp4",
        key="bob_x/200/gif_1.mp4",
    ),
]
"""兩則推文的下載任務。"""


def test_from_tasks_groups_media_by_author_and_tweet() -> None:
    manifest = Manifest.from_tasks(TASKS)

    assert manifest.to_payload() == {
        "alice_100": [
            {
                "file": "alice/100/image_1.jpg",
                "type": "photo",
                "url": PHOTO_URL,
                "thumbnail_url": (
                    "https://pbs.twimg.com/media/A?format=jpg&name=small"
                ),
                "duration_ms": None,
            },
            {
                "file": "alice/100/video_2.mp4",
                "type": "video",
                "url": VIDEO_URL,
                "thumbnail_url": "https://pbs.twimg.com/thumb/V.jpg",
                "duration_ms": 15250,
            },
        ],
        "bob_x_200": [
            {
                "file": "bob_x/200/gif_1.mp4",
                "type": "animated_gif",
                "url": "https://video.twimg.com/tweet_video/G.mp4",
                "thumbnail_url": None,
                "duration_ms": None,
            }
        ],
    }
    assert len(manifest) == 3
    assert manifest.files == [
        "alice/100/image_1.jpg",
        "alice/100/video_2.mp4",
        "bob_x/200/gif_1.mp4",
    ]


def test_json_round_trip_keeps_order_and_chinese() -> None:
    manifest = Manifest.from_tasks(TASKS)

    text = manifest.to_json()

    assert list(json.loads(text)) == ["alice_100", "bob_x_200"]
    assert Manifest.from_json(text) == manifest
    assert Manifest.from_json(text.encode()) == manifest


def test_tasks_rebuilds_selected_downloads_in_manifest_order() -> None:
    manifest = Manifest.from_json(Manifest.from_tasks(TASKS).to_json())

    tasks = manifest.tasks(
        ["bob_x/200/gif_1.mp4", "alice/100/image_1.jpg", "nope"]
    )

    # 依清單順序，並還原作者（可能含底線）與推文 ID。
    assert tasks == [TASKS[0], TASKS[2]]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("alice_100", ("alice", "100")),
        ("bob_x_200", ("bob_x", "200")),
    ],
)
def test_tweet_key_round_trip(key: str, expected: tuple[str, str]) -> None:
    assert split_tweet_key(key) == expected
    assert tweet_key(*expected) == key


@pytest.mark.parametrize("key", ["alice", "_100", "alice_x", "alice_"])
def test_split_tweet_key_rejects_invalid_key(key: str) -> None:
    with pytest.raises(ManifestError):
        split_tweet_key(key)


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"alice": []}',
        '{"alice_100": {}}',
        '{"alice_100": ["x"]}',
        '{"alice_100": [{"file": "a.jpg", "type": "photo"}]}',
        '{"alice_100": [{"file": "a.jpg", "type": "audio", "url": "u"}]}',
        '{"alice_100": [{"file": 1, "type": "photo", "url": "u"}]}',
        (
            '{"alice_100": [{"file": "a.jpg", "type": "photo", "url": "u",'
            ' "duration_ms": "1"}]}'
        ),
    ],
)
def test_from_json_rejects_invalid_manifest(text: str) -> None:
    with pytest.raises(ManifestError):
        Manifest.from_json(text)


def test_item_optional_fields_default_to_none() -> None:
    item = ManifestItem.from_payload(
        {"file": "a.jpg", "type": "photo", "url": "u"}
    )

    assert item == ManifestItem("a.jpg", MediaType.PHOTO, "u")
