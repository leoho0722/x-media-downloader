"""命令列介面的端對端測試。"""

from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from x_media_downloader import __version__
from x_media_downloader.cli import app
from x_media_downloader.config import Settings
from x_media_downloader.providers.x_api_provider import DEFAULT_BASE_URL

TWEETS_URL = f"{DEFAULT_BASE_URL}/tweets"
"""``GET /2/tweets`` 的完整網址。"""

TWEET_URL = "https://x.com/alice/status/100"
"""測試用的推文網址。"""

PHOTO_URL = "https://pbs.twimg.com/media/P?format=jpg&name=orig"
"""測試推文中照片的原始尺寸網址。"""

VIDEO_URL = "https://video.twimg.com/v/1280x720/hi.mp4"
"""測試推文中影片的最高畫質網址。"""

LOOKUP_RESPONSE = {
    "data": [
        {
            "id": "100",
            "author_id": "1",
            "attachments": {"media_keys": ["3_1", "7_2"]},
        }
    ],
    "includes": {
        "users": [{"id": "1", "username": "alice"}],
        "media": [
            {
                "media_key": "3_1",
                "type": "photo",
                "url": "https://pbs.twimg.com/media/P.jpg",
            },
            {
                "media_key": "7_2",
                "type": "video",
                "variants": [
                    {
                        "bit_rate": 256000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/v/480x270/lo.mp4",
                    },
                    {
                        "bit_rate": 2176000,
                        "content_type": "video/mp4",
                        "url": VIDEO_URL,
                    },
                ],
            },
        ],
    },
}
"""包含一張照片與一部影片的推文查詢回應。"""

runner = CliRunner()
"""執行 CLI 的測試工具。"""


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """清除 ``XMD_*`` 環境變數，並切換到沒有 ``.env`` 的目錄。"""
    for name in list(Settings.model_fields):
        monkeypatch.delenv(f"XMD_{name.upper()}", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    """設定 X API Bearer Token 環境變數。"""
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN", "token")
    return "token"


def test_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert __version__ in result.output


@pytest.mark.usefixtures("token")
def test_download_saves_highest_quality_media(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    output = tmp_path / "out"

    result = runner.invoke(app, ["download", TWEET_URL, "-o", str(output)])

    assert result.exit_code == 0, result.output
    assert (output / "alice" / "100_1.jpg").read_bytes() == b"photo"
    assert (output / "alice" / "100_2.mp4").read_bytes() == b"video"
    assert "saved   alice/100_1.jpg" in result.output
    assert "Done: 2 saved, 0 skipped, 0 failed." in result.output


@pytest.mark.usefixtures("token")
def test_download_skips_existing_files(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    (tmp_path / "downloads" / "alice").mkdir(parents=True)
    (tmp_path / "downloads" / "alice" / "100_1.jpg").write_bytes(b"old")

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 0, result.output
    assert "skipped alice/100_1.jpg (already exists)" in result.output
    assert "Done: 1 saved, 1 skipped, 0 failed." in result.output


@pytest.mark.usefixtures("token")
def test_download_exits_with_failure_when_tweet_is_missing(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={
            "errors": [
                {"resource_id": "404", "detail": "Could not find tweet"}
            ]
        }
    )

    result = runner.invoke(app, ["download", "404"])

    assert result.exit_code == 1
    assert "failed  tweet 404: Could not find tweet" in result.output
    assert "Done: 0 saved, 0 skipped, 1 failed." in result.output


@pytest.mark.usefixtures("token")
def test_download_reports_tweets_without_media(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={"data": [{"id": "100", "author_id": "1"}]}
    )

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 0
    assert "no media tweet 100" in result.output


@pytest.mark.usefixtures("token")
def test_download_reports_authentication_error(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(401, json={"title": "Unauthorized"})

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 1
    assert "HTTP 401" in result.output
    assert "XMD_X_API_BEARER_TOKEN" in result.output


@pytest.mark.usefixtures("token")
def test_download_reports_network_error_without_traceback(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 1
    assert "Cannot reach the X API: ConnectError" in result.output
    assert "Traceback" not in result.output


def test_download_requires_bearer_token() -> None:
    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 2
    assert "XMD_X_API_BEARER_TOKEN is required" in result.output


def test_download_reads_env_file(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(TWEETS_URL).respond(json={"data": []})
    env_file = tmp_path / "custom.env"
    env_file.write_text("XMD_X_API_BEARER_TOKEN=from-file\n", "utf-8")

    runner.invoke(app, ["download", "100", "--env-file", str(env_file)])

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer from-file"


def test_download_rejects_invalid_urls() -> None:
    result = runner.invoke(
        app, ["download", "100", "https://example.com/a/status/1"]
    )

    assert result.exit_code == 2
    assert "Not a tweet URL or ID" in result.output


def test_download_rejects_invalid_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_TIMEOUT", "-1")

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 2
    assert "Invalid settings" in result.output
