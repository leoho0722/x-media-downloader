"""所有測試共用的 fixture。"""

import logging
from collections.abc import Iterator

import pytest

from x_media_downloader.logger import ROOT_LOGGER_NAME


@pytest.fixture(autouse=True)
def restore_xmd_logging() -> Iterator[None]:
    """每個測試後還原 ``xmd`` logger。

    避免 ``configure_logging`` 的設定影響其他測試。
    """
    root = logging.getLogger(ROOT_LOGGER_NAME)
    handlers, level, propagate = (
        list(root.handlers),
        root.level,
        root.propagate,
    )
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    root.propagate = propagate
