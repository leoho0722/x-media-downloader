"""儲存鍵命名規則的測試。"""

import pytest

from x_media_downloader.models import MediaType
from x_media_downloader.naming import media_key, safe_author


@pytest.mark.parametrize(
    ("media_type", "index", "extension", "expected"),
    [
        (MediaType.PHOTO, 1, "jpg", "jack/20/image_1.jpg"),
        (MediaType.PHOTO, 2, "png", "jack/20/image_2.png"),
        (MediaType.VIDEO, 3, "mp4", "jack/20/video_3.mp4"),
        (MediaType.ANIMATED_GIF, 1, "mp4", "jack/20/gif_1.mp4"),
    ],
)
def test_media_key_layout(
    media_type: MediaType, index: int, extension: str, expected: str
) -> None:
    assert (
        media_key("jack", "20", index, extension, media_type=media_type)
        == expected
    )


def test_media_key_uses_safe_author() -> None:
    assert (
        media_key("../etc", "20", 1, "jpg", media_type=MediaType.PHOTO)
        == "___etc/20/image_1.jpg"
    )


@pytest.mark.parametrize(
    ("author", "expected"),
    [
        ("Some_User1", "Some_User1"),
        ("@someone", "someone"),
        ("../etc", "___etc"),
        ("a/b\\c", "a_b_c"),
        ("", "unknown"),
        ("  ", "unknown"),
    ],
)
def test_safe_author(author: str, expected: str) -> None:
    assert safe_author(author) == expected
