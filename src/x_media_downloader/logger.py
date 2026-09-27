"""XMDLogger：以正體中文輸出、同時適合 terminal 與 CloudWatch 的 logger。

- terminal：易讀的單行文字，等級以中文顯示，支援色彩，輸出到 stderr，
  不會混進 CLI 的下載結果。
- CloudWatch（AWS Lambda）：每行一個 JSON 物件，中文不跳脫，欄位可直接
  在 CloudWatch Logs Insights 查詢。

用法::

    logger = get_logger("downloader")
    logger.info("已儲存檔案", key="alice/100/image_1.jpg")

    with log_context(job_id="3f0c…"):
        logger.info("開始處理下載工作")  # 自動帶上 job_id
"""

import json
import logging
import os
import sys
import traceback
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any, TextIO


class LogLevel(StrEnum):
    """可設定的 log 等級。"""

    DEBUG = "DEBUG"
    """除錯：每個請求與檔案的細節。"""

    INFO = "INFO"
    """資訊：主要流程的進度。"""

    WARNING = "WARNING"
    """警告：可自動處理或不影響整體的問題。"""

    ERROR = "ERROR"
    """錯誤：導致操作失敗的問題。"""


class LogFormat(StrEnum):
    """log 的輸出格式。"""

    AUTO = "auto"
    """在 AWS Lambda 上用 JSON，其餘用文字。"""

    TEXT = "text"
    """易讀的單行文字，適合 terminal。"""

    JSON = "json"
    """每行一個 JSON 物件，適合 CloudWatch Logs Insights。"""


ROOT_LOGGER_NAME = "xmd"
"""本專案所有 logger 的共同上層名稱。"""

LAMBDA_ENV_VAR = "AWS_LAMBDA_FUNCTION_NAME"
"""AWS Lambda 執行環境一定會設定的環境變數，用來判斷是否在 Lambda 上。"""

FIELDS_ATTR = "xmd_fields"
"""附加欄位存放在 ``LogRecord`` 上的屬性名稱。"""

LEVEL_LABELS: Mapping[int, str] = MappingProxyType(
    {
        logging.DEBUG: "除錯",
        logging.INFO: "資訊",
        logging.WARNING: "警告",
        logging.ERROR: "錯誤",
        logging.CRITICAL: "嚴重",
    }
)
"""各 log 等級的正體中文名稱。"""

LEVEL_COLORS: Mapping[int, str] = MappingProxyType(
    {
        logging.DEBUG: "\033[2m",
        logging.INFO: "\033[36m",
        logging.WARNING: "\033[33m",
        logging.ERROR: "\033[31m",
        logging.CRITICAL: "\033[1;31m",
    }
)
"""terminal 顯示各等級時使用的 ANSI 色碼。"""

RESET_COLOR = "\033[0m"
"""結束 ANSI 色彩的控制碼。"""

JSON_BASE_KEYS = frozenset(
    {"time", "level", "level_label", "logger", "message", "exception"}
)
"""JSON log 的固定欄位；附加欄位不會覆蓋它們。"""

_context: ContextVar[Mapping[str, object]] = ContextVar(
    "xmd_log_context", default=MappingProxyType({})
)
"""目前執行脈絡綁定的欄位，會附加到每一筆 log。"""


def level_label(levelno: int) -> str:
    """回傳 log 等級的正體中文名稱。"""
    return LEVEL_LABELS.get(levelno, logging.getLevelName(levelno))


def short_name(name: str) -> str:
    """去掉共同上層名稱，例如 ``xmd.downloader`` → ``downloader``。"""
    return name.removeprefix(f"{ROOT_LOGGER_NAME}.")


def record_fields(record: logging.LogRecord) -> Mapping[str, object]:
    """回傳一筆 log 的附加欄位。"""
    fields: Mapping[str, object] = getattr(record, FIELDS_ATTR, {})
    return fields


class XMDLogger:
    """本專案的 logger：訊息以正體中文撰寫，並可附加結構化欄位。

    附加欄位以關鍵字參數傳入，會與 :func:`log_context` 綁定的欄位合併；
    訊息是 positional-only 參數，因此欄位也可以取名為 ``message``。
    輸出格式由 :func:`configure_logging` 決定。
    """

    def __init__(self, name: str) -> None:
        """建立 logger。

        Args:
            name: 模組名稱，例如 ``downloader``；實際名稱為 ``xmd.<name>``。
        """
        self._logger = logging.getLogger(f"{ROOT_LOGGER_NAME}.{name}")

    @property
    def name(self) -> str:
        """底層 ``logging.Logger`` 的完整名稱。"""
        return self._logger.name

    def debug(self, message: str, /, **fields: object) -> None:
        """記錄除錯訊息。"""
        self._log(logging.DEBUG, message, fields)

    def info(self, message: str, /, **fields: object) -> None:
        """記錄一般資訊。"""
        self._log(logging.INFO, message, fields)

    def warning(self, message: str, /, **fields: object) -> None:
        """記錄警告。"""
        self._log(logging.WARNING, message, fields)

    def error(self, message: str, /, **fields: object) -> None:
        """記錄錯誤。"""
        self._log(logging.ERROR, message, fields)

    def exception(self, message: str, /, **fields: object) -> None:
        """記錄錯誤並附上目前正在處理的例外 traceback。"""
        self._log(logging.ERROR, message, fields, exc_info=True)

    def _log(
        self,
        level: int,
        message: str,
        fields: Mapping[str, object],
        *,
        exc_info: bool = False,
    ) -> None:
        """合併脈絡欄位後交給 ``logging`` 輸出。"""
        if not self._logger.isEnabledFor(level):
            return
        self._logger.log(
            level,
            message,
            exc_info=exc_info,
            extra={FIELDS_ATTR: {**_context.get(), **fields}},
            # 讓 LogRecord 的檔名與行號指向呼叫 XMDLogger 的地方。
            stacklevel=3,
        )


def get_logger(name: str) -> XMDLogger:
    """回傳名為 ``xmd.<name>`` 的 :class:`XMDLogger`。"""
    return XMDLogger(name)


@contextmanager
def log_context(**fields: object) -> Iterator[None]:
    """在區塊內的每一筆 log 附加 ``fields``（例如 ``job_id``）。

    可巢狀使用；內層的同名欄位會覆蓋外層，離開區塊後恢復原狀。
    """
    token = _context.set(MappingProxyType({**_context.get(), **fields}))
    try:
        yield
    finally:
        _context.reset(token)


class TextFormatter(logging.Formatter):
    """terminal 用的單行文字格式。

    例如：
    ``2026-09-27 12:00:00 資訊 downloader｜已儲存檔案（key=a/1/image_1.jpg）``
    """

    def __init__(self, *, color: bool = False) -> None:
        """建立格式器。

        Args:
            color: 是否以 ANSI 色碼標示等級。
        """
        super().__init__()
        self.color = color
        """是否以 ANSI 色碼標示等級。"""

    def format(self, record: logging.LogRecord) -> str:
        """把一筆 log 轉成單行文字，例外的 traceback 接在下一行。"""
        time = datetime.fromtimestamp(record.created).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        label = level_label(record.levelno)
        if self.color:
            color = LEVEL_COLORS.get(record.levelno, "")
            label = f"{color}{label}{RESET_COLOR}"
        line = (
            f"{time} {label} {short_name(record.name)}｜{record.getMessage()}"
        )
        if fields := record_fields(record):
            details = "，".join(f"{k}={v}" for k, v in fields.items())
            line = f"{line}（{details}）"
        if record.exc_info:
            line = f"{line}\n{self.formatException(record.exc_info)}"
        return line


class JsonFormatter(logging.Formatter):
    """CloudWatch 用的 JSON 格式：每行一個物件，中文不跳脫。"""

    def format(self, record: logging.LogRecord) -> str:
        """把一筆 log 轉成單行 JSON。"""
        created = datetime.fromtimestamp(record.created, tz=UTC)
        payload: dict[str, Any] = {
            "time": created.isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"
            ),
            "level": record.levelname,
            "level_label": level_label(record.levelno),
            "logger": short_name(record.name),
            "message": record.getMessage(),
        }
        for key, value in record_fields(record).items():
            if key not in JSON_BASE_KEYS:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = "".join(
                traceback.format_exception(*record.exc_info)
            ).rstrip()
        return json.dumps(payload, ensure_ascii=False, default=str)


class XMDHandler(logging.StreamHandler[TextIO]):
    """:func:`configure_logging` 安裝的 handler，重新設定時據此移除舊的。"""


def running_on_lambda() -> bool:
    """回傳目前是否在 AWS Lambda 上執行。"""
    return bool(os.environ.get(LAMBDA_ENV_VAR))


def resolve_format(output: LogFormat) -> LogFormat:
    """把 :attr:`LogFormat.AUTO` 換成實際使用的格式。"""
    if output is not LogFormat.AUTO:
        return output
    return LogFormat.JSON if running_on_lambda() else LogFormat.TEXT


def _supports_color(stream: TextIO) -> bool:
    """判斷輸出目標是否適合使用色彩（遵循 ``NO_COLOR`` 慣例）。"""
    if os.environ.get("NO_COLOR"):
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


def configure_logging(
    level: LogLevel = LogLevel.INFO,
    output: LogFormat = LogFormat.AUTO,
    *,
    stream: TextIO | None = None,
) -> XMDHandler:
    """設定所有 ``xmd.*`` logger 的等級與輸出格式。

    重複呼叫會取代先前的設定，不會重複輸出。log 不再往上傳給 root
    logger，避免 Lambda runtime 內建的 handler 再輸出一次。

    Args:
        level: 最低輸出等級。
        output: 輸出格式；``AUTO`` 在 Lambda 上用 JSON，其餘用文字。
        stream: 輸出目標；預設在 Lambda 上為 stdout，其餘為 stderr，
            不會混進 CLI 輸出到 stdout 的下載結果。

    Returns:
        安裝的 handler。
    """
    resolved = resolve_format(output)
    if stream is None:
        stream = sys.stdout if running_on_lambda() else sys.stderr

    handler = XMDHandler(stream)
    if resolved is LogFormat.JSON:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(TextFormatter(color=_supports_color(stream)))

    root = logging.getLogger(ROOT_LOGGER_NAME)
    for existing in list(root.handlers):
        if isinstance(existing, XMDHandler):
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level.value)
    root.propagate = False
    return handler
