"""XMDLogger 的測試。"""

import io
import json
import logging

import pytest

from x_media_downloader.logger import (
    LAMBDA_ENV_VAR,
    ROOT_LOGGER_NAME,
    JsonFormatter,
    LogFormat,
    LogLevel,
    TextFormatter,
    XMDHandler,
    configure_logging,
    get_logger,
    log_context,
    resolve_format,
)


def _capture(
    output: LogFormat, level: LogLevel = LogLevel.DEBUG
) -> io.StringIO:
    """設定 logging 輸出到記憶體並回傳該串流。"""
    stream = io.StringIO()
    configure_logging(level, output, stream=stream)
    return stream


def test_get_logger_uses_xmd_namespace() -> None:
    assert get_logger("downloader").name == "xmd.downloader"


def test_text_output_is_readable_traditional_chinese() -> None:
    stream = _capture(LogFormat.TEXT)

    get_logger("downloader").info(
        "已儲存檔案", key="alice_1_image_1.jpg", bytes=1024
    )

    line = stream.getvalue().rstrip("\n")
    date, time, rest = line.split(" ", 2)
    assert len(date) == 10
    assert len(time) == 8
    assert (
        rest
        == "資訊 downloader｜已儲存檔案（key=alice_1_image_1.jpg，bytes=1024）"
    )


@pytest.mark.parametrize(
    ("method", "label"),
    [
        ("debug", "除錯"),
        ("info", "資訊"),
        ("warning", "警告"),
        ("error", "錯誤"),
    ],
)
def test_text_output_uses_chinese_level_names(method: str, label: str) -> None:
    stream = _capture(LogFormat.TEXT)

    getattr(get_logger("x"), method)("訊息")

    assert f" {label} x｜訊息" in stream.getvalue()


def test_text_output_can_be_colored() -> None:
    record = logging.LogRecord(
        "xmd.x", logging.ERROR, __file__, 1, "失敗", None, None
    )

    colored = TextFormatter(color=True).format(record)
    plain = TextFormatter(color=False).format(record)

    assert "\033[31m錯誤\033[0m" in colored
    assert "\033[" not in plain


def test_json_output_keeps_chinese_and_fields() -> None:
    stream = _capture(LogFormat.JSON)

    get_logger("worker").warning("下載失敗，稍後重試", attempt=1, key="a.jpg")

    raw = stream.getvalue()
    # 中文不跳脫，CloudWatch 主控台可以直接閱讀。
    assert "下載失敗，稍後重試" in raw
    payload = json.loads(raw)
    assert payload["level"] == "WARNING"
    assert payload["level_label"] == "警告"
    assert payload["logger"] == "worker"
    assert payload["message"] == "下載失敗，稍後重試"
    assert payload["attempt"] == 1
    assert payload["key"] == "a.jpg"
    assert payload["time"].endswith("Z")


def test_json_output_does_not_let_fields_override_base_keys() -> None:
    stream = _capture(LogFormat.JSON)

    get_logger("x").info("原本的訊息", message="覆蓋", level="X")

    payload = json.loads(stream.getvalue())
    assert payload["message"] == "原本的訊息"
    assert payload["level"] == "INFO"


def test_json_output_serializes_unknown_types() -> None:
    stream = _capture(LogFormat.JSON)

    get_logger("x").info("物件", value={1, 2} - {2})

    assert json.loads(stream.getvalue())["value"] == "{1}"


def test_exception_includes_traceback() -> None:
    stream = _capture(LogFormat.JSON)

    try:
        raise ValueError("壞掉了")
    except ValueError:
        get_logger("x").exception("發生未預期的錯誤")

    payload = json.loads(stream.getvalue())
    assert payload["level"] == "ERROR"
    assert payload["exception"].startswith("Traceback")
    assert "ValueError: 壞掉了" in payload["exception"]


def test_text_exception_is_appended_after_message() -> None:
    stream = _capture(LogFormat.TEXT)

    try:
        raise RuntimeError("爆炸")
    except RuntimeError:
        get_logger("x").exception("失敗")

    first, *rest = stream.getvalue().splitlines()
    assert first.endswith("錯誤 x｜失敗")
    assert rest[-1] == "RuntimeError: 爆炸"


def test_log_context_adds_fields_and_nests() -> None:
    stream = _capture(LogFormat.JSON)
    logger = get_logger("x")

    with log_context(job_id="job-1", aws_request_id="req-1"):
        logger.info("外層")
        with log_context(job_id="job-2"):
            logger.info("內層", extra_field=True)
    logger.info("區塊外")

    outer, inner, after = map(json.loads, stream.getvalue().splitlines())
    assert outer["job_id"] == "job-1"
    assert outer["aws_request_id"] == "req-1"
    assert inner["job_id"] == "job-2"
    assert inner["aws_request_id"] == "req-1"
    assert inner["extra_field"] is True
    assert "job_id" not in after


def test_level_filters_lower_messages() -> None:
    stream = _capture(LogFormat.TEXT, LogLevel.WARNING)
    logger = get_logger("x")

    logger.info("不會出現")
    logger.warning("會出現")

    assert "不會出現" not in stream.getvalue()
    assert "會出現" in stream.getvalue()


def test_configure_logging_replaces_previous_handler() -> None:
    first = _capture(LogFormat.TEXT)
    second = _capture(LogFormat.TEXT)

    get_logger("x").info("只輸出一次")

    root = logging.getLogger(ROOT_LOGGER_NAME)
    assert sum(isinstance(h, XMDHandler) for h in root.handlers) == 1
    assert first.getvalue() == ""
    assert second.getvalue().count("只輸出一次") == 1
    assert root.propagate is False


def test_logs_go_to_stderr_outside_lambda(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(LAMBDA_ENV_VAR, raising=False)

    for output in (LogFormat.TEXT, LogFormat.JSON):
        configure_logging(LogLevel.INFO, output)
        get_logger("x").info(f"{output} 輸出")

    captured = capsys.readouterr()
    # CLI 的下載結果寫在 stdout，log 一律寫到 stderr。
    assert captured.out == ""
    assert "text 輸出" in captured.err
    assert "json 輸出" in captured.err


def test_logs_go_to_stdout_on_lambda(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(LAMBDA_ENV_VAR, "xmd-worker")

    configure_logging(LogLevel.INFO)
    get_logger("x").info("寫到 CloudWatch")

    captured = capsys.readouterr()
    assert json.loads(captured.out)["message"] == "寫到 CloudWatch"
    assert captured.err == ""


@pytest.mark.parametrize(
    ("lambda_env", "expected"),
    [("xmd-worker", LogFormat.JSON), (None, LogFormat.TEXT)],
)
def test_auto_format_detects_lambda(
    monkeypatch: pytest.MonkeyPatch,
    lambda_env: str | None,
    expected: LogFormat,
) -> None:
    if lambda_env is None:
        monkeypatch.delenv(LAMBDA_ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(LAMBDA_ENV_VAR, lambda_env)

    assert resolve_format(LogFormat.AUTO) is expected
    assert resolve_format(LogFormat.TEXT) is LogFormat.TEXT


def test_formatters_handle_plain_records() -> None:
    record = logging.LogRecord(
        "other.module", logging.INFO, __file__, 1, "純文字", None, None
    )

    assert TextFormatter().format(record).endswith("資訊 other.module｜純文字")
    assert json.loads(JsonFormatter().format(record))["logger"] == (
        "other.module"
    )
