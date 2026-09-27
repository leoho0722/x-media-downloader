"""儲存鍵命名規則的測試。"""

import pytest

from x_media_downloader.naming import media_key, safe_author


def test_media_key_layout() -> None:
    assert media_key("jack", "20", 1, "jpg") == "jack/20_1.jpg"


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
