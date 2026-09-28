"""媒體清單、zip 打包與 S3 儲存的測試。"""

import json
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from x_media_downloader.downloader import DownloadTask
from x_media_downloader.models import MediaType
from x_media_downloader.serverless.archive import ArchiveStore, build_archive
from x_media_downloader.serverless.manifest import Manifest, ManifestError

from .conftest import ARCHIVE_BUCKET, REGION

MANIFEST = Manifest.from_tasks(
    [
        DownloadTask(
            tweet_id="100",
            author="alice",
            media_type=MediaType.PHOTO,
            url="https://pbs.twimg.com/media/A?format=jpg&name=orig",
            key="alice/100/image_1.jpg",
        )
    ]
)
"""測試用的媒體清單。"""


def test_build_archive_uses_given_names_and_order(tmp_path: Path) -> None:
    first = tmp_path / "1"
    second = tmp_path / "2"
    first.write_bytes(b"video")
    second.write_bytes(b"photo")
    destination = tmp_path / "media.zip"

    count = build_archive(
        [(first, "bob/2/video_1.mp4"), (second, "alice/1/image_1.jpg")],
        destination,
    )

    assert count == 2
    with zipfile.ZipFile(destination) as archive:
        assert archive.namelist() == [
            "bob/2/video_1.mp4",
            "alice/1/image_1.jpg",
        ]
        assert archive.read("alice/1/image_1.jpg") == b"photo"
        assert all(
            info.compress_type == zipfile.ZIP_STORED
            for info in archive.infolist()
        )
    # 加入 zip 後隨即刪除，節省 /tmp 空間。
    assert not first.exists()
    assert not second.exists()


def test_manifest_round_trip(archives: ArchiveStore, s3_client: Any) -> None:
    key = archives.put_manifest("job", MANIFEST)

    assert key == "manifests/job.json"
    stored = s3_client.get_object(Bucket=ARCHIVE_BUCKET, Key=key)
    assert stored["ContentType"] == "application/json; charset=utf-8"
    assert json.loads(stored["Body"].read()) == MANIFEST.to_payload()
    assert archives.get_manifest("job") == MANIFEST


def test_get_missing_manifest_returns_none(archives: ArchiveStore) -> None:
    assert archives.get_manifest("missing") is None


def test_get_corrupted_manifest_raises(
    archives: ArchiveStore, s3_client: Any
) -> None:
    s3_client.put_object(
        Bucket=ARCHIVE_BUCKET, Key="manifests/bad.json", Body=b"{"
    )

    with pytest.raises(ManifestError):
        archives.get_manifest("bad")


def test_upload_archive(
    archives: ArchiveStore, s3_client: Any, tmp_path: Path
) -> None:
    path = tmp_path / "media.zip"
    path.write_bytes(b"PK")

    key = archives.upload_archive(path, "job", "abc")

    assert key == "archives/job/abc.zip"
    stored = s3_client.get_object(Bucket=ARCHIVE_BUCKET, Key=key)
    assert stored["ContentType"] == "application/zip"
    assert stored["Body"].read() == b"PK"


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
