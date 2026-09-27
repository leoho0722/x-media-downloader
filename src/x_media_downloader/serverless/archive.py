"""把下載的媒體存到 S3，並在使用者按下下載時打包成 zip。

S3 上的物件：

- ``media/<工作 ID>/<儲存鍵>``：Worker 下載完成後上傳的個別檔案。
- ``archives/<工作 ID>/<選取 ID>.zip``：使用者在 Gallery 按下「全部下載」
  或「下載選取的檔案」後，由 Worker 打包的 zip。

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


def archive_key(job_id: str, selection_id: str) -> str:
    """回傳一組檔案打包成的 zip 在 S3 的物件鍵。"""
    return f"{ARCHIVE_PREFIX}{job_id}/{selection_id}.zip"


def media_object_key(job_id: str, key: str) -> str:
    """回傳個別檔案在 S3 的物件鍵。"""
    return f"{MEDIA_PREFIX}{job_id}/{key}"


class ArchiveStore:
    """把個別檔案存到 S3、打包成 zip，並簽發限時下載連結。"""

    def __init__(self, s3_client: Any, bucket: str) -> None:
        """建立檔案儲存空間。

        Args:
            s3_client: boto3 的 S3 client。
            bucket: 存放個別檔案與 zip 檔的 bucket 名稱。
        """
        self._s3 = s3_client
        self._bucket = bucket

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

    def build_archive(
        self, job_id: str, keys: Sequence[str], destination: Path
    ) -> int:
        """從 S3 串流讀取指定的檔案，依儲存鍵打包成 zip。

        媒體檔本身已經壓縮過，因此以不壓縮（``ZIP_STORED``）方式存放；檔案
        不先下載到本機，``/tmp`` 只需要容納 zip 本身。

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

    def upload_archive(
        self, path: Path, job_id: str, selection_id: str
    ) -> str:
        """上傳打包好的 zip 檔（大檔案自動分段上傳），回傳物件鍵。"""
        key = archive_key(job_id, selection_id)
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
