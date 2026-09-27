"""最高畫質選擇的測試。"""

import pytest

from x_media_downloader.errors import MediaResolutionError
from x_media_downloader.models import Media, MediaType, VideoVariant
from x_media_downloader.quality import (
    best_photo_url,
    best_video_variant,
    resolve_media,
    thumbnail_url,
)

HLS = "application/x-mpegURL"
"""HLS 播放清單的 MIME 類型。"""

MP4 = "video/mp4"
"""MP4 影片的 MIME 類型。"""


@pytest.mark.parametrize(
    ("url", "expected", "extension"),
    [
        (
            "https://pbs.twimg.com/media/ABC?format=jpg&name=small",
            "https://pbs.twimg.com/media/ABC?format=jpg&name=orig",
            "jpg",
        ),
        (
            "https://pbs.twimg.com/media/ABC?format=png&name=900x900",
            "https://pbs.twimg.com/media/ABC?format=png&name=orig",
            "png",
        ),
        (
            "https://pbs.twimg.com/media/ABC?name=large&format=webp",
            "https://pbs.twimg.com/media/ABC?name=orig&format=webp",
            "webp",
        ),
        (
            "https://pbs.twimg.com/media/ABC.jpg",
            "https://pbs.twimg.com/media/ABC?format=jpg&name=orig",
            "jpg",
        ),
        (
            "https://pbs.twimg.com/media/ABC.png",
            "https://pbs.twimg.com/media/ABC?format=png&name=orig",
            "png",
        ),
        (
            "https://pbs.twimg.com/media/ABC.jpg?name=small",
            "https://pbs.twimg.com/media/ABC?name=orig&format=jpg",
            "jpg",
        ),
    ],
)
def test_best_photo_url_requests_original_size(
    url: str, expected: str, extension: str
) -> None:
    resolved = best_photo_url(url)

    assert resolved.url == expected
    assert resolved.extension == extension


def test_best_photo_url_requires_a_format() -> None:
    with pytest.raises(MediaResolutionError):
        best_photo_url("https://pbs.twimg.com/media/ABC?name=small")


def test_best_video_variant_picks_highest_bitrate_mp4() -> None:
    variants = (
        VideoVariant("https://video.twimg.com/v/480x270/a.mp4", MP4, 256_000),
        VideoVariant("https://video.twimg.com/pl/a.m3u8", HLS),
        VideoVariant(
            "https://video.twimg.com/v/1280x720/c.mp4", MP4, 2_176_000
        ),
        VideoVariant("https://video.twimg.com/v/640x360/b.mp4", MP4, 832_000),
    )

    best = best_video_variant(variants)

    assert best.url == "https://video.twimg.com/v/1280x720/c.mp4"


def test_best_video_variant_uses_resolution_when_bitrate_is_missing() -> None:
    variants = (
        VideoVariant("https://video.twimg.com/v/640x360/a.mp4", MP4),
        VideoVariant("https://video.twimg.com/v/1920x1080/b.mp4", MP4),
        VideoVariant("https://video.twimg.com/v/1280x720/c.mp4", MP4),
    )

    best = best_video_variant(variants)

    assert best.url == "https://video.twimg.com/v/1920x1080/b.mp4"


def test_best_video_variant_accepts_zero_bitrate_gif() -> None:
    # GIF 動畫只有一個 bit_rate 為 0 的 MP4 版本。
    gif = VideoVariant("https://video.twimg.com/tweet_video/A.mp4", MP4, 0)

    assert best_video_variant((gif,)) == gif


def test_best_video_variant_ignores_content_type_case() -> None:
    variant = VideoVariant("https://video.twimg.com/a.mp4", "VIDEO/MP4", 1)

    assert best_video_variant((variant,)) == variant


def test_best_video_variant_rejects_playlist_only_media() -> None:
    with pytest.raises(MediaResolutionError):
        best_video_variant((VideoVariant("https://v/a.m3u8", HLS),))


def test_resolve_media_for_photo() -> None:
    media = Media(
        key="3_1",
        type=MediaType.PHOTO,
        url="https://pbs.twimg.com/media/ABC.jpg",
    )

    resolved = resolve_media(media)

    assert resolved.url.endswith("ABC?format=jpg&name=orig")
    assert resolved.extension == "jpg"


def test_resolve_media_rejects_photo_without_url() -> None:
    with pytest.raises(MediaResolutionError):
        resolve_media(Media(key="3_1", type=MediaType.PHOTO))


@pytest.mark.parametrize(
    "media_type", [MediaType.VIDEO, MediaType.ANIMATED_GIF]
)
def test_resolve_media_saves_videos_and_gifs_as_mp4(
    media_type: MediaType,
) -> None:
    media = Media(
        key="7_1",
        type=media_type,
        variants=(VideoVariant("https://video.twimg.com/a.mp4?tag=12", MP4),),
    )

    resolved = resolve_media(media)

    assert resolved.url == "https://video.twimg.com/a.mp4?tag=12"
    assert resolved.extension == "mp4"


@pytest.mark.parametrize(
    ("media", "expected"),
    [
        (
            Media(
                "1", MediaType.PHOTO, url="https://pbs.twimg.com/media/A.jpg"
            ),
            "https://pbs.twimg.com/media/A?format=jpg&name=small",
        ),
        (
            Media(
                "2",
                MediaType.PHOTO,
                url="https://pbs.twimg.com/media/B?format=png&name=orig",
            ),
            "https://pbs.twimg.com/media/B?format=png&name=small",
        ),
        (
            Media(
                "3",
                MediaType.VIDEO,
                preview_url="https://pbs.twimg.com/thumb/V.jpg",
            ),
            "https://pbs.twimg.com/thumb/V.jpg",
        ),
        (Media("4", MediaType.ANIMATED_GIF), None),
        (Media("5", MediaType.PHOTO), None),
        # 無法判斷格式的照片沒有縮圖，但不影響下載流程。
        (
            Media("6", MediaType.PHOTO, url="https://pbs.twimg.com/media/C"),
            None,
        ),
    ],
)
def test_thumbnail_url(media: Media, expected: str | None) -> None:
    assert thumbnail_url(media) == expected
