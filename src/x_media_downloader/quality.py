"""為媒體項目挑選最高畫質的下載網址。"""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from x_media_downloader.errors import MediaResolutionError
from x_media_downloader.models import Media, MediaType, VideoVariant

MP4_CONTENT_TYPE = "video/mp4"
"""MP4 影片的 MIME 類型；只有這種版本能以單一檔案下載。"""

VIDEO_EXTENSION = "mp4"
"""影片與 GIF 動畫存檔時使用的副檔名。"""

ORIGINAL_PHOTO_SIZE = "orig"
"""``name`` 查詢參數中代表原始尺寸照片的值。"""

THUMBNAIL_PHOTO_SIZE = "small"
"""``name`` 查詢參數中代表縮圖（最長邊約 680 像素）的值。"""

_RESOLUTION = re.compile(r"/(\d+)x(\d+)/")
"""影片網址內嵌的解析度，例如 ``/vid/avc1/1280x720/abc.mp4``。"""


@dataclass(frozen=True, slots=True)
class ResolvedMedia:
    """要下載的網址，以及存檔時使用的副檔名。"""

    url: str
    """最高畫質的下載網址。"""

    extension: str
    """存檔副檔名（不含 ``.``）。"""


def best_photo_url(url: str) -> ResolvedMedia:
    """把照片網址改寫成指向原始尺寸的圖片。

    支援 X 使用的兩種網址格式::

        https://pbs.twimg.com/media/ABC.jpg
        https://pbs.twimg.com/media/ABC?format=jpg&name=small

    兩者都會改寫成 ``https://pbs.twimg.com/media/ABC?format=jpg&name=orig``。

    Raises:
        MediaResolutionError: 無法從網址判斷圖片格式。
    """
    return _photo_url(url, ORIGINAL_PHOTO_SIZE)


def _photo_url(url: str, size: str) -> ResolvedMedia:
    """把照片網址改寫成指定尺寸（``name`` 查詢參數）的圖片。

    Raises:
        MediaResolutionError: 無法從網址判斷圖片格式。
    """
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    path = PurePosixPath(parts.path)

    image_format = query.get("format")
    if path.suffix:
        # 副檔名格式的網址：把副檔名移到 format 參數。
        image_format = image_format or path.suffix.removeprefix(".")
        path = path.with_suffix("")
    if not image_format:
        raise MediaResolutionError(f"無法判斷照片格式：{url}")

    query["format"] = image_format
    query["name"] = size
    rewritten = urlunsplit(
        (parts.scheme, parts.netloc, str(path), urlencode(query), "")
    )
    return ResolvedMedia(url=rewritten, extension=image_format.lower())


def _resolution(url: str) -> int:
    """回傳網址內嵌解析度的像素數；沒有時回傳 0。"""
    match = _RESOLUTION.search(urlsplit(url).path)
    return int(match[1]) * int(match[2]) if match else 0


def best_video_variant(variants: tuple[VideoVariant, ...]) -> VideoVariant:
    """回傳位元率最高的 MP4 版本。

    HLS 播放清單（``application/x-mpegURL``）不是單一可下載的檔案，因此
    略過。位元率相同或缺漏時，以網址內嵌的解析度決定。

    Raises:
        MediaResolutionError: 沒有任何 MP4 版本。
    """
    mp4_variants = [
        v for v in variants if v.content_type.lower() == MP4_CONTENT_TYPE
    ]
    if not mp4_variants:
        raise MediaResolutionError("沒有可下載的 MP4 版本")
    return max(
        mp4_variants, key=lambda v: (v.bitrate or 0, _resolution(v.url))
    )


def resolve_media(media: Media) -> ResolvedMedia:
    """回傳 ``media`` 最高畫質的下載目標。

    Raises:
        MediaResolutionError: 無法推導出可下載的網址。
    """
    match media.type:
        case MediaType.PHOTO:
            if not media.url:
                raise MediaResolutionError(f"照片 {media.key} 沒有網址")
            return best_photo_url(media.url)
        case MediaType.VIDEO | MediaType.ANIMATED_GIF:
            variant = best_video_variant(media.variants)
            return ResolvedMedia(url=variant.url, extension=VIDEO_EXTENSION)


def thumbnail_url(media: Media) -> str | None:
    """回傳媒體的縮圖網址，供網頁預覽；沒有縮圖時回傳 ``None``。

    照片使用 X 的縮圖尺寸（``name=small``），影片與 GIF 動畫使用 X 提供的
    預覽圖。
    """
    if media.type is MediaType.PHOTO:
        if not media.url:
            return None
        try:
            return _photo_url(media.url, THUMBNAIL_PHOTO_SIZE).url
        except MediaResolutionError:
            return None
    return media.preview_url
