"""S3 上的媒體清單與 zip 檔。

S3 上的物件：

- ``manifests/<工作 ID>.json``：下載工作完成時存的媒體清單（見
  :mod:`manifest`）；這時還沒有下載任何媒體。
- ``archives/<工作 ID>/<選取 ID>.zip``：使用者在 Gallery 按下「全部下載」
  或「下載選取的檔案」後，由 Worker 依清單下載並打包的 zip。

兩個前綴都由 lifecycle 規則依保留天數自動刪除。
"""

import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from x_media_downloader.serverless.manifest import Manifest

ARCHIVE_PREFIX = "archives/"
"""zip 檔在 S3 的物件鍵前綴；lifecycle 規則依此前綴自動刪除。"""

MANIFEST_PREFIX = "manifests/"
"""媒體清單在 S3 的物件鍵前綴；lifecycle 規則依此前綴自動刪除。"""

ARCHIVE_CONTENT_TYPE = "application/zip"
"""zip 檔的 MIME 類型。"""

MANIFEST_CONTENT_TYPE = "application/json; charset=utf-8"
"""媒體清單的 MIME 類型。"""


def archive_key(job_id: str, selection_id: str) -> str:
    """回傳一組檔案打包成的 zip 在 S3 的物件鍵。"""
    return f"{ARCHIVE_PREFIX}{job_id}/{selection_id}.zip"


def manifest_key(job_id: str) -> str:
    """回傳工作的媒體清單在 S3 的物件鍵。"""
    return f"{MANIFEST_PREFIX}{job_id}.json"


def build_archive(
    entries: Iterable[tuple[Path, str]], destination: Path
) -> int:
    """把下載好的檔案依指定的路徑與順序打包成 zip。

    媒體檔本身已經壓縮過，因此以不壓縮（``ZIP_STORED``）方式存放；每個
    檔案加入 zip 後隨即刪除，讓 Lambda 的 ``/tmp`` 空間只需約一份資料量。

    Args:
        entries: 本機檔案與它在 zip 內的路徑。
        destination: zip 檔的位置。

    Returns:
        打包的檔案數量。
    """
    count = 0
    with zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_STORED, allowZip64=True
    ) as archive:
        for path, name in entries:
            archive.write(path, name)
            path.unlink()
            count += 1
    return count


class ArchiveStore:
    """在 S3 存取媒體清單、上傳 zip，並簽發限時下載連結。"""

    def __init__(self, s3_client: Any, bucket: str) -> None:
        """建立儲存空間。

        Args:
            s3_client: boto3 的 S3 client。
            bucket: 存放媒體清單與 zip 檔的 bucket 名稱。
        """
        self._s3 = s3_client
        self._bucket = bucket

    def put_manifest(self, job_id: str, manifest: Manifest) -> str:
        """儲存工作的媒體清單，回傳物件鍵。"""
        key = manifest_key(job_id)
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=manifest.to_json().encode(),
            ContentType=MANIFEST_CONTENT_TYPE,
        )
        return key

    def get_manifest(self, job_id: str) -> Manifest | None:
        """讀取工作的媒體清單；不存在（例如已過期刪除）時回傳 ``None``。

        Raises:
            ManifestError: 清單的格式不正確。
        """
        try:
            response = self._s3.get_object(
                Bucket=self._bucket, Key=manifest_key(job_id)
            )
        except self._s3.exceptions.NoSuchKey:
            return None
        with response["Body"] as body:
            return Manifest.from_json(body.read())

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
