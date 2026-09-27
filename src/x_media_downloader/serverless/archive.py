"""把下載的媒體打包成 zip，並透過 S3 提供下載。"""

import zipfile
from pathlib import Path
from typing import Any

ARCHIVE_PREFIX = "archives/"
"""zip 檔在 S3 的物件鍵前綴；lifecycle 規則依此前綴自動刪除。"""

ARCHIVE_CONTENT_TYPE = "application/zip"
"""zip 檔的 MIME 類型。"""


def build_archive(source: Path, destination: Path) -> int:
    """把 ``source`` 下的所有檔案依相對路徑打包成 zip。

    媒體檔本身已經壓縮過，因此以不壓縮（``ZIP_STORED``）方式存放；每個
    檔案加入 zip 後隨即刪除，讓 Lambda 的 ``/tmp`` 空間只需約一份資料量。

    Returns:
        打包的檔案數量。
    """
    files = sorted(p for p in source.rglob("*") if p.is_file())
    with zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_STORED, allowZip64=True
    ) as archive:
        for path in files:
            archive.write(path, path.relative_to(source).as_posix())
            path.unlink()
    return len(files)


def archive_key(job_id: str) -> str:
    """回傳工作的 zip 檔在 S3 的物件鍵。"""
    return f"{ARCHIVE_PREFIX}{job_id}.zip"


class ArchiveStore:
    """把 zip 檔上傳到 S3，並簽發限時下載連結。"""

    def __init__(self, s3_client: Any, bucket: str) -> None:
        """建立 zip 儲存空間。

        Args:
            s3_client: boto3 的 S3 client。
            bucket: 存放 zip 檔的 bucket 名稱。
        """
        self._s3 = s3_client
        self._bucket = bucket

    def upload(self, path: Path, job_id: str) -> str:
        """上傳 zip 檔（大檔案自動使用 multipart upload），回傳物件鍵。"""
        key = archive_key(job_id)
        self._s3.upload_file(
            str(path),
            self._bucket,
            key,
            ExtraArgs={"ContentType": ARCHIVE_CONTENT_TYPE},
        )
        return key

    def download_url(self, key: str, *, filename: str, expires_in: int) -> str:
        """回傳 ``key`` 的 presigned 下載連結。

        Args:
            key: zip 檔的物件鍵。
            filename: 瀏覽器下載時使用的檔名。
            expires_in: 連結的有效秒數。
        """
        url: str = self._s3.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentDisposition": (
                    f'attachment; filename="{filename}"'
                ),
            },
            ExpiresIn=expires_in,
        )
        return url
