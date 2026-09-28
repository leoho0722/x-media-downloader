"""設定載入的測試。"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from x_media_downloader.config import AppEnv, Settings
from x_media_downloader.errors import ConfigurationError
from x_media_downloader.logger import LogFormat, LogLevel

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"
"""repository 中的 .env 範本。"""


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


def test_credentials_are_hidden_in_repr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN", "value-1")
    monkeypatch.setenv("XMD_DEV_X_API_CONSUMER_KEY", "value-2")
    monkeypatch.setenv("XMD_DEV_X_API_CONSUMER_SECRET", "value-3")
    monkeypatch.setenv("XMD_PROD_X_API_BEARER_TOKEN", "value-4")

    text = repr(Settings())

    assert not any(f"value-{n}" in text for n in range(1, 5))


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


def test_env_defaults_to_dev_and_is_case_insensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().env is AppEnv.DEV

    monkeypatch.setenv("XMD_ENV", "PROD")

    assert Settings().env is AppEnv.PROD


def test_invalid_env_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XMD_ENV", "staging")

    with pytest.raises(ValidationError):
        Settings()


def _set_all_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """設定 Dev 與 Prod 兩組完整的憑證。"""
    for env in ("DEV", "PROD"):
        prefix = f"XMD_{env}_X_API_"
        monkeypatch.setenv(f"{prefix}CONSUMER_KEY", f"{env.lower()}-key")
        monkeypatch.setenv(f"{prefix}CONSUMER_SECRET", f"{env.lower()}-secret")
        monkeypatch.setenv(f"{prefix}BEARER_TOKEN", f"{env.lower()}-token")


@pytest.mark.parametrize(
    ("env", "token", "source"),
    [
        (None, "dev-token", "XMD_DEV_X_API_BEARER_TOKEN"),
        ("dev", "dev-token", "XMD_DEV_X_API_BEARER_TOKEN"),
        ("prod", "prod-token", "XMD_PROD_X_API_BEARER_TOKEN"),
    ],
)
def test_credentials_use_bearer_token_of_selected_env(
    monkeypatch: pytest.MonkeyPatch, env: str | None, token: str, source: str
) -> None:
    _set_all_credentials(monkeypatch)
    if env is not None:
        monkeypatch.setenv("XMD_ENV", env)

    credentials = Settings().x_api_credentials()

    assert credentials.bearer_token is not None
    assert credentials.bearer_token.get_secret_value() == token
    assert credentials.source == source


def test_explicit_bearer_token_takes_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_all_credentials(monkeypatch)
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN", "explicit")

    credentials = Settings(env=AppEnv.PROD).x_api_credentials()

    assert credentials.bearer_token is not None
    assert credentials.bearer_token.get_secret_value() == "explicit"
    assert credentials.source == "XMD_X_API_BEARER_TOKEN"


def test_credentials_fall_back_to_consumer_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_ENV", "prod")
    monkeypatch.setenv("XMD_PROD_X_API_CONSUMER_KEY", "key")
    monkeypatch.setenv("XMD_PROD_X_API_CONSUMER_SECRET", "secret")
    # 另一個環境的 Bearer Token 不會被拿來用。
    monkeypatch.setenv("XMD_DEV_X_API_BEARER_TOKEN", "dev-token")

    credentials = Settings().x_api_credentials()

    assert credentials.bearer_token is None
    assert credentials.consumer_key is not None
    assert credentials.consumer_key.get_secret_value() == "key"
    assert credentials.consumer_secret is not None
    assert credentials.consumer_secret.get_secret_value() == "secret"
    assert credentials.source == (
        "XMD_PROD_X_API_CONSUMER_KEY 與 XMD_PROD_X_API_CONSUMER_SECRET"
    )


@pytest.mark.parametrize(
    ("name", "missing"),
    [
        ("XMD_DEV_X_API_CONSUMER_KEY", "XMD_DEV_X_API_CONSUMER_SECRET"),
        ("XMD_DEV_X_API_CONSUMER_SECRET", "XMD_DEV_X_API_CONSUMER_KEY"),
    ],
)
def test_credentials_require_both_consumer_values(
    monkeypatch: pytest.MonkeyPatch, name: str, missing: str
) -> None:
    monkeypatch.setenv(name, "value")

    with pytest.raises(ConfigurationError, match=f"缺少 {missing} 設定"):
        Settings().x_api_credentials()


def test_missing_credentials_name_the_selected_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XMD_ENV", "prod")
    # Dev 的憑證不會在 prod 時使用。
    monkeypatch.setenv("XMD_DEV_X_API_BEARER_TOKEN", "dev-token")

    with pytest.raises(ConfigurationError) as info:
        Settings().x_api_credentials()

    message = str(info.value)
    assert "XMD_ENV=prod" in message
    assert "XMD_PROD_X_API_BEARER_TOKEN" in message
    assert "XMD_PROD_X_API_CONSUMER_KEY" in message


def test_empty_values_in_dotenv_are_ignored(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "XMD_ENV=\nXMD_DEV_X_API_BEARER_TOKEN=\nXMD_CONCURRENCY=\n"
        "XMD_DEV_X_API_CONSUMER_KEY=key\nXMD_DEV_X_API_CONSUMER_SECRET=s\n",
        encoding="utf-8",
    )

    settings = Settings()

    assert settings.env is AppEnv.DEV
    assert settings.concurrency == 4
    # 空白的 Bearer Token 視為未設定，改用 Consumer Key 與 Secret。
    assert settings.x_api_credentials().bearer_token is None


def test_env_example_template_is_valid() -> None:
    settings = Settings(_env_file=ENV_EXAMPLE)  # type: ignore[call-arg]

    assert settings.env is AppEnv.DEV
    with pytest.raises(ConfigurationError, match="XMD_ENV=dev"):
        settings.x_api_credentials()
    # 範本列出兩個環境的三個值。
    template = ENV_EXAMPLE.read_text(encoding="utf-8")
    for env in ("DEV", "PROD"):
        for name in ("CONSUMER_KEY", "CONSUMER_SECRET", "BEARER_TOKEN"):
            assert f"XMD_{env}_X_API_{name}=" in template
