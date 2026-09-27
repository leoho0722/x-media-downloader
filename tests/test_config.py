"""設定載入的測試。"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from x_media_downloader.config import Settings
from x_media_downloader.logger import LogFormat, LogLevel


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """清除 ``XMD_*`` 環境變數，並切換到沒有 ``.env`` 的目錄。"""
    for name in list(Settings.model_fields):
        monkeypatch.delenv(f"XMD_{name.upper()}", raising=False)
    monkeypatch.chdir(tmp_path)


def test_defaults() -> None:
    settings = Settings()

    assert settings.output_dir == Path("downloads")
    assert settings.concurrency == 4
    assert settings.timeout == 30.0
    assert settings.retries == 2
    assert settings.x_api_bearer_token is None


def test_reads_prefixed_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN", "secret")
    monkeypatch.setenv("XMD_OUTPUT_DIR", "media")
    monkeypatch.setenv("XMD_CONCURRENCY", "8")

    settings = Settings()

    assert settings.x_api_bearer_token is not None
    assert settings.x_api_bearer_token.get_secret_value() == "secret"
    assert settings.output_dir == Path("media")
    assert settings.concurrency == 8


def test_reads_dotenv_file(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "XMD_X_API_BEARER_TOKEN=from-dotenv\nUNRELATED=1\n", encoding="utf-8"
    )

    settings = Settings()

    assert settings.x_api_bearer_token is not None
    assert settings.x_api_bearer_token.get_secret_value() == "from-dotenv"


def test_explicit_values_override_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_CONCURRENCY", "8")

    assert Settings(concurrency=2).concurrency == 2


def test_bearer_token_is_hidden_in_repr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN", "secret")

    assert "secret" not in repr(Settings())


def test_log_settings_are_case_insensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_LOG_LEVEL", "debug")
    monkeypatch.setenv("XMD_LOG_FORMAT", "JSON")

    settings = Settings()

    assert settings.log_level is LogLevel.DEBUG
    assert settings.log_format is LogFormat.JSON


def test_log_settings_defaults() -> None:
    settings = Settings()

    assert settings.log_level is LogLevel.INFO
    assert settings.log_format is LogFormat.AUTO


def test_invalid_log_level_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_LOG_LEVEL", "loud")

    with pytest.raises(ValidationError):
        Settings()
