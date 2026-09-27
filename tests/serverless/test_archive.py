"""個別檔案、zip 打包與 S3 儲存的測試。"""

import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from x_media_downloader.serverless.archive import ArchiveStore

from .conftest import ARCHIVE_BUCKET, REGION


def test_download_url_is_presigned_with_filename(
    archives: ArchiveStore,
) -> None:
    url = archives.download_url(
        "archives/abc.zip", filename="x-media.zip", expires_in=3600
    )

    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.hostname == f"{ARCHIVE_BUCKET}.s3.{REGION}.amazonaws.com"
    assert parts.path == "/archives/abc.zip"
    assert query["X-Amz-Expires"] == ["3600"]
    assert "X-Amz-Signature" in query
    assert query["response-content-disposition"] == [
        'attachment; filename="x-media.zip"'
    ]


def test_upload_media_then_build_and_upload_archive(
    archives: ArchiveStore, s3_client: Any, tmp_path: Path
) -> None:
    for key, content in [
        ("alice/1_1.jpg", b"photo"),
        ("alice/1_2.mp4", b"video"),
        ("bob/2_1.png", b"image"),
    ]:
        path = tmp_path / key.replace("/", "_")
        path.write_bytes(content)
        assert archives.upload_media(path, "job", key) == f"media/job/{key}"
    head = s3_client.head_object(
        Bucket=ARCHIVE_BUCKET, Key="media/job/alice/1_2.mp4"
    )
    assert head["ContentType"] == "video/mp4"

    destination = tmp_path / "media.zip"
    count = archives.build_archive(
        "job", ["bob/2_1.png", "alice/1_1.jpg"], destination
    )

    assert count == 2
    with zipfile.ZipFile(destination) as archive:
        # 依指定的順序打包，不壓縮。
        assert archive.namelist() == ["bob/2_1.png", "alice/1_1.jpg"]
        assert archive.read("alice/1_1.jpg") == b"photo"
        assert all(
            info.compress_type == zipfile.ZIP_STORED
            for info in archive.infolist()
        )
    key = archives.upload_archive(destination, "job", "abc")
    assert key == "archives/job/abc.zip"
    stored = s3_client.get_object(Bucket=ARCHIVE_BUCKET, Key=key)
    assert stored["ContentType"] == "application/zip"
    assert stored["Body"].read() == destination.read_bytes()


def test_upload_media_falls_back_to_binary_content_type(
    archives: ArchiveStore, s3_client: Any, tmp_path: Path
) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"data")

    archives.upload_media(path, "job", "alice/1_1.unknownext")

    head = s3_client.head_object(
        Bucket=ARCHIVE_BUCKET, Key="media/job/alice/1_1.unknownext"
    )
    assert head["ContentType"] == "application/octet-stream"
