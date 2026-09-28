"""下載 X 貼文中最高畫質的照片與影片。"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("x-media-downloader")
    """已安裝套件的版本。"""
except PackageNotFoundError:  # pragma: no cover - 僅在未安裝時發生
    __version__ = "0.0.0"
