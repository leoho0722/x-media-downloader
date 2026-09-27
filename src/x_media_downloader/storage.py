"""下載檔案的儲存位置。

CLI 寫入本機檔案系統；其他後端（例如 Serverless 版本的 S3）只需要實作
:class:`Storage`。
"""

from collections.abc import AsyncIterable
from pathlib import Path, PurePosixPath
from typing import Protocol

import anyio


class Storage(Protocol):
    """存放下載檔案的鍵值儲存空間。"""

    async def exists(self, key: str) -> bool:
        """回傳 ``key`` 是否已經存在。"""
        ...

    async def save(self, key: str, chunks: AsyncIterable[bytes]) -> str:
        """把串流資料存到 ``key`` 並回傳其位置。"""
        ...


class LocalStorage:
    """把檔案存放在本機檔案系統的指定根目錄下。"""

    def __init__(self, root: Path) -> None:
        """建立本機儲存空間。

        Args:
            root: 所有檔案的根目錄，不存在時會自動建立。
        """
        self.root = root
        """所有檔案的根目錄。"""

    def path_for(self, key: str) -> Path:
        """回傳 ``key`` 對應的檔案路徑。

        Raises:
            ValueError: ``key`` 會跳脫根目錄。
        """
        relative = PurePosixPath(key)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Storage key escapes the root: {key!r}")
        return self.root.joinpath(*relative.parts)

    async def exists(self, key: str) -> bool:
        """回傳 ``key`` 對應的檔案是否已經存在。"""
        return await anyio.Path(self.path_for(key)).is_file()

    async def save(self, key: str, chunks: AsyncIterable[bytes]) -> str:
        """把 ``chunks`` 串流寫入 ``key`` 對應的檔案。

        資料會先寫入 ``.part`` 暫存檔，完成後才改名，因此下載失敗時不會在
        正式檔名留下不完整的檔案。
        """
        path = anyio.Path(self.path_for(key))
        partial = path.with_name(f"{path.name}.part")
        await path.parent.mkdir(parents=True, exist_ok=True)
        try:
            async with await anyio.open_file(partial, "wb") as file:
                async for chunk in chunks:
                    await file.write(chunk)
            await partial.replace(path)
        except BaseException:
            # 即使任務被取消，也要清掉暫存檔。
            with anyio.CancelScope(shield=True):
                await partial.unlink(missing_ok=True)
            raise
        return str(path)
