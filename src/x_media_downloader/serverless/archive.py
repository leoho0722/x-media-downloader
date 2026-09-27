"""把下載的媒體打包成 zip，並透過 S3 提供下載。

S3 上的物件：

- ``archives/<工作 ID>.zip``：工作的所有檔案（「全部下載」）。
- ``archives/<工作 ID>/<選取 ID>.zip``：從 Gallery 勾選後重新打包的檔案。
- ``media/<工作 ID>/<儲存鍵>``：個別檔案，重新打包時使用。

兩個前綴都由 lifecycle 規則依保留天數自動刪除。
"""

import mimetypes
import shutil
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ARCHIVE_PREFIX = "archives/"
"""zip 檔在 S3 的物件鍵前綴；lifecycle 規則依此前綴自動刪除。"""

MEDIA_PREFIX = "media/"
"""個別檔案在 S3 的物件鍵前綴；lifecycle 規則依此前綴自動刪除。"""

ARCHIVE_CONTENT_TYPE = "application/zip"
"""zip 檔的 MIME 類型。"""

DEFAULT_CONTENT_TYPE = "application/octet-stream"
"""無法從副檔名判斷時使用的 MIME 類型。"""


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


def selection_archive_key(job_id: str, selection_id: str) -> str:
    """回傳選取打包的 zip 檔在 S3 的物件鍵。"""
    return f"{ARCHIVE_PREFIX}{job_id}/{selection_id}.zip"


def media_object_key(job_id: str, key: str) -> str:
    """回傳個別檔案在 S3 的物件鍵。"""
    return f"{MEDIA_PREFIX}{job_id}/{key}"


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
        """上傳工作的 zip 檔（大檔案自動分段上傳），回傳物件鍵。"""
        return self._upload_zip(path, archive_key(job_id))

    def upload_selection(
        self, path: Path, job_id: str, selection_id: str
    ) -> str:
        """上傳選取打包的 zip 檔，回傳物件鍵。"""
        return self._upload_zip(
            path, selection_archive_key(job_id, selection_id)
        )

    def upload_media(self, path: Path, job_id: str, key: str) -> str:
        """上傳個別檔案，回傳物件鍵。"""
        object_key = media_object_key(job_id, key)
        content_type, _ = mimetypes.guess_type(key)
        self._s3.upload_file(
            str(path),
            self._bucket,
            object_key,
            ExtraArgs={"ContentType": content_type or DEFAULT_CONTENT_TYPE},
        )
        return object_key

    def build_selection(
        self, job_id: str, keys: Sequence[str], destination: Path
    ) -> int:
        """從 S3 串流讀取選取的檔案，依儲存鍵打包成 zip。

        檔案不先下載到本機，``/tmp`` 只需要容納 zip 本身。

        Returns:
            打包的檔案數量。
        """
        with zipfile.ZipFile(
            destination, "w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as archive:
            for key in keys:
                response = self._s3.get_object(
                    Bucket=self._bucket, Key=media_object_key(job_id, key)
                )
                body = response["Body"]
                try:
                    with archive.open(key, "w", force_zip64=True) as entry:
                        shutil.copyfileobj(body, entry)
                finally:
                    body.close()
        return len(keys)

    def _upload_zip(self, path: Path, key: str) -> str:
        """上傳 zip 檔，回傳物件鍵。"""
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
