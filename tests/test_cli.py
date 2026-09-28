"""命令列介面的端對端測試。"""

import json
import re
from pathlib import Path

import httpx
import pytest
import respx
from rich.console import Console
from typer.testing import CliRunner

from x_media_downloader import __version__, cli
from x_media_downloader.cli import app
from x_media_downloader.config import Settings
from x_media_downloader.progress import DownloadProgressBar
from x_media_downloader.providers.x_api_auth import TOKEN_URL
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

_PANEL_NOISE = re.compile(r"\x1b\[[0-9;]*m|[\s│╭╮╰╯─]")
"""ANSI 色碼、Rich 錯誤框線與空白。"""


def _plain(output: str) -> str:
    """去除色碼、框線與空白，讓斷行位置不影響比對。

    Typer 的錯誤訊息放在 Rich 的框線中，在 GitHub Actions 上會加上色碼並
    依 80 欄斷行。
    """
    return _PANEL_NOISE.sub("", output)


def _has_error(output: str, message: str) -> bool:
    """``output`` 是否包含錯誤訊息 ``message``（忽略色碼、框線與斷行）。"""
    return _plain(message) in _plain(output)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """清除 ``XMD_*`` 環境變數，並切換到沒有 ``.env`` 的目錄。

    也清除會讓 Rich 把輸出當成 terminal 的變數，預設不顯示進度條。
    """
    for name in list(Settings.model_fields):
        monkeypatch.delenv(f"XMD_{name.upper()}", raising=False)
    for name in ("FORCE_COLOR", "TTY_COMPATIBLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    """設定 X API Bearer Token 環境變數。"""
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN", "token")
    return "token"


@pytest.fixture
def progress_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> list[DownloadProgressBar]:
    """記錄 CLI 建立的進度條。"""
    created: list[DownloadProgressBar] = []

    class RecordingProgressBar(DownloadProgressBar):
        """建立時記錄自己的進度條。"""

        def __init__(self, console: Console) -> None:
            """建立進度條並記錄。"""
            super().__init__(console)
            created.append(self)

    monkeypatch.setattr(cli, "DownloadProgressBar", RecordingProgressBar)
    return created


def test_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert __version__ in result.output


@pytest.mark.usefixtures("token")
def test_progress_bar_is_shown_on_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    progress_bars: list[DownloadProgressBar],
) -> None:
    monkeypatch.setenv("TTY_COMPATIBLE", "1")
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    output = tmp_path / "out"

    result = runner.invoke(app, ["download", TWEET_URL, "-o", str(output)])

    assert result.exit_code == 0, result.output
    # 下載器把進度交給進度條：兩個檔案都已完成。
    [bar] = progress_bars
    [overall] = bar._progress.tasks
    assert (overall.completed, overall.total) == (2, 2)
    # 下載結果與 log 仍然會輸出（印在進度條上方）。
    assert _has_error(result.output, "已儲存 alice/100/video_2.mp4")
    assert _has_error(result.output, "資訊 service｜下載完成")
    assert _has_error(result.output, "完成：已儲存 2、已略過 0、失敗 0。")
    assert (output / "alice" / "100" / "video_2.mp4").read_bytes() == b"video"


@pytest.mark.usefixtures("token")
def test_no_progress_hides_progress_bar_on_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    progress_bars: list[DownloadProgressBar],
) -> None:
    monkeypatch.setenv("TTY_COMPATIBLE", "1")
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(content=b"video")

    result = runner.invoke(
        app, ["download", TWEET_URL, "-o", str(tmp_path), "--no-progress"]
    )

    assert result.exit_code == 0, result.output
    assert progress_bars == []
    assert _has_error(result.output, "完成：已儲存 2、已略過 0、失敗 0。")


@pytest.mark.usefixtures("token")
def test_download_saves_highest_quality_media(
    tmp_path: Path,
    respx_mock: respx.MockRouter,
    progress_bars: list[DownloadProgressBar],
) -> None:
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(PHOTO_URL).respond(content=b"photo")
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    output = tmp_path / "out"

    result = runner.invoke(app, ["download", TWEET_URL, "-o", str(output)])

    assert result.exit_code == 0, result.output
    assert (output / "alice" / "100" / "image_1.jpg").read_bytes() == b"photo"
    assert (output / "alice" / "100" / "video_2.mp4").read_bytes() == b"video"
    assert "已儲存 alice/100/image_1.jpg" in result.output
    assert "完成：已儲存 2、已略過 0、失敗 0。" in result.output
    # 輸出不是 terminal 時不顯示進度條。
    assert progress_bars == []


@pytest.mark.usefixtures("token")
def test_download_skips_existing_files(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(TWEETS_URL).respond(json=LOOKUP_RESPONSE)
    respx_mock.get(VIDEO_URL).respond(content=b"video")
    (tmp_path / "downloads" / "alice" / "100").mkdir(parents=True)
    (tmp_path / "downloads" / "alice" / "100" / "image_1.jpg").write_bytes(
        b"old"
    )

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 0, result.output
    assert "已略過 alice/100/image_1.jpg（檔案已存在）" in result.output
    assert "完成：已儲存 1、已略過 1、失敗 0。" in result.output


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
    assert "失敗   推文 404：Could not find tweet" in result.output
    assert "完成：已儲存 0、已略過 0、失敗 1。" in result.output


@pytest.mark.usefixtures("token")
def test_download_reports_tweets_without_media(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={"data": [{"id": "100", "author_id": "1"}]}
    )

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 0
    assert "無媒體 推文 100" in result.output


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
    assert "無法連線到 X API：ConnectError" in result.output
    assert "Traceback" not in result.output


def test_download_requires_credentials() -> None:
    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 2
    assert "缺少 X API 憑證（XMD_ENV=dev）" in result.output
    assert "XMD_DEV_X_API_BEARER_TOKEN" in result.output


@pytest.mark.parametrize(
    ("args", "env_value", "expected"),
    [
        ([], None, "dev-token"),
        (["--env", "prod"], None, "prod-token"),
        (["-e", "PROD"], None, "prod-token"),
        ([], "prod", "prod-token"),
        (["--env", "dev"], "prod", "dev-token"),
    ],
)
def test_download_uses_credentials_of_selected_env(
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    args: list[str],
    env_value: str | None,
    expected: str,
) -> None:
    monkeypatch.setenv("XMD_DEV_X_API_BEARER_TOKEN", "dev-token")
    monkeypatch.setenv("XMD_PROD_X_API_BEARER_TOKEN", "prod-token")
    if env_value is not None:
        monkeypatch.setenv("XMD_ENV", env_value)
    route = respx_mock.get(TWEETS_URL).respond(json={"data": []})

    runner.invoke(app, ["download", "100", *args])

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {expected}"


def test_download_exchanges_consumer_keys_for_bearer_token(
    monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    monkeypatch.setenv("XMD_DEV_X_API_CONSUMER_KEY", "key")
    monkeypatch.setenv("XMD_DEV_X_API_CONSUMER_SECRET", "secret")
    respx_mock.post(TOKEN_URL).respond(
        json={"token_type": "bearer", "access_token": "exchanged"}
    )
    route = respx_mock.get(TWEETS_URL).respond(json={"data": []})

    runner.invoke(app, ["download", "100"])

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer exchanged"


def test_download_reports_rejected_consumer_keys(
    monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    monkeypatch.setenv("XMD_ENV", "prod")
    monkeypatch.setenv("XMD_PROD_X_API_CONSUMER_KEY", "key")
    monkeypatch.setenv("XMD_PROD_X_API_CONSUMER_SECRET", "wrong")
    respx_mock.post(TOKEN_URL).respond(403, json={"errors": []})

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 1
    assert "X 拒絕了 Consumer Key 與 Secret（HTTP 403）" in result.output
    assert "XMD_PROD_X_API_CONSUMER_KEY" in result.output


def test_download_reads_env_file(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(TWEETS_URL).respond(json={"data": []})
    env_file = tmp_path / "custom.env"
    env_file.write_text("XMD_X_API_BEARER_TOKEN=from-file\n", "utf-8")

    runner.invoke(app, ["download", "100", "--env-file", str(env_file)])

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer from-file"


def _write_urls_file(path: Path, *urls: str) -> Path:
    """寫出只包含 ``urls`` 陣列的 urls.json。"""
    path.write_text(json.dumps({"urls": list(urls)}), "utf-8")
    return path


@pytest.mark.usefixtures("token")
def test_download_reads_urls_from_input_file(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(TWEETS_URL).respond(json={"data": []})
    urls_file = _write_urls_file(
        tmp_path / "urls.json", "https://x.com/a/status/100", "200"
    )

    result = runner.invoke(
        app, ["download", "-i", str(urls_file), "300", "100"]
    )

    # 檔案中的網址在前，命令列的在後；重複的推文只查一次。
    assert "正在下載 3 則推文" in result.output
    assert route.calls.last.request.url.params["ids"] == "100,200,300"


@pytest.mark.usefixtures("token")
@pytest.mark.parametrize("flag", [False, True])
def test_include_quoted_with_input_file_follows_flag(
    tmp_path: Path, respx_mock: respx.MockRouter, flag: bool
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
            "includes": {
                "users": [
                    {"id": "1", "username": "alice"},
                    {"id": "2", "username": "bob"},
                ],
                "tweets": [
                    {
                        "id": "200",
                        "author_id": "2",
                        "attachments": {"media_keys": ["3_1"]},
                    }
                ],
                "media": [
                    {
                        "media_key": "3_1",
                        "type": "photo",
                        "url": "https://pbs.twimg.com/media/Q.jpg",
                    }
                ],
            },
        }
    )
    photo = respx_mock.get(
        "https://pbs.twimg.com/media/Q?format=jpg&name=orig"
    ).respond(content=b"quoted")
    urls_file = _write_urls_file(tmp_path / "urls.json", "100")
    args = ["download", "-i", str(urls_file), "-o", str(tmp_path / "out")]
    if flag:
        args.append("--include-quoted")

    runner.invoke(app, args)

    # urls.json 只有網址；是否下載被引用推文只看 --include-quoted。
    assert photo.called is flag


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "的內容不正確：必須是 JSON"),
        ('["1"]', "的內容不正確：必須是 JSON 物件"),
        ('{"urls": []}', "請提供至少一個推文網址（urls）"),
        (
            '{"urls": ["1"], "include_quoted": true}',
            "不支援的欄位：include_quoted（要下載被引用推文請改用"
            " --include-quoted）",
        ),
    ],
)
def test_download_rejects_invalid_input_file(
    tmp_path: Path, content: str, message: str
) -> None:
    urls_file = tmp_path / "urls.json"
    urls_file.write_text(content, "utf-8")

    result = runner.invoke(app, ["download", "--input", str(urls_file)])

    assert result.exit_code == 2
    assert _has_error(result.output, message)


def test_download_requires_urls_or_input_file() -> None:
    result = runner.invoke(app, ["download"])

    assert result.exit_code == 2
    assert _has_error(
        result.output, "請提供推文網址，或以 --input 指定 urls.json"
    )


def test_download_rejects_missing_input_file(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["download", "-i", str(tmp_path / "missing.json")]
    )

    assert result.exit_code == 2


def test_download_rejects_invalid_urls() -> None:
    result = runner.invoke(
        app, ["download", "100", "https://example.com/a/status/1"]
    )

    assert result.exit_code == 2
    assert _has_error(result.output, "不是推文網址或 ID")


def test_download_rejects_invalid_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_TIMEOUT", "-1")

    result = runner.invoke(app, ["download", "100"])

    assert result.exit_code == 2
    assert "設定值不正確" in result.output


@pytest.mark.usefixtures("token")
def test_progress_logs_are_shown_by_default(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(TWEETS_URL).respond(
        json={"data": [{"id": "100", "author_id": "1"}]}
    )

    result = runner.invoke(app, ["download", "100"])

    assert (
        "資訊 service｜開始取得推文媒體（tweets=1，include_quoted=False）"
        in result.output
    )
    assert "資訊 service｜推文沒有媒體（tweet_id=100）" in result.output
    assert "除錯 x_api｜查詢 X API" not in result.output


@pytest.mark.usefixtures("token")
def test_verbose_shows_debug_logs(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(TWEETS_URL).respond(json={"data": []})

    result = runner.invoke(app, ["download", "100", "-v"])

    assert "除錯 x_api｜查詢 X API（tweets=1）" in result.output


@pytest.mark.usefixtures("token")
def test_log_level_setting_hides_progress_logs(
    monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    monkeypatch.setenv("XMD_LOG_LEVEL", "warning")
    respx_mock.get(TWEETS_URL).respond(json={"data": []})

    result = runner.invoke(app, ["download", "100"])

    assert "資訊 x_api｜X API 回傳推文" not in result.output
    assert "警告 service｜無法取得推文（tweet_id=100" in result.output
