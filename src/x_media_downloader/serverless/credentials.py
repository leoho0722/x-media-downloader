"""服務憑證：存放在 SSM Parameter Store 的 X API Bearer Token。

後台只顯示 token 是否已設定、末 4 碼與最後更新時間，不會回傳完整的值。
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError

from x_media_downloader.logger import get_logger
from x_media_downloader.serverless.apigw import ApiError, BadRequestError

logger = get_logger("credentials")
"""本模組的 logger。"""

MIN_TOKEN_LENGTH = 20
"""Bearer Token 的最短長度；太短的值通常是貼錯。"""

MAX_TOKEN_LENGTH = 2048
"""Bearer Token 的最長長度。"""

VISIBLE_SUFFIX = 4
"""後台顯示的 token 末碼數。"""


@dataclass(frozen=True, slots=True)
class CredentialStatus:
    """服務憑證的狀態（不含完整的值）。"""

    configured: bool
    """是否已設定。"""

    last4: str | None = None
    """token 的末 4 碼，方便辨認目前使用的是哪一個。"""

    updated_at: datetime | None = None
    """最後更新時間。"""

    version: int | None = None
    """SSM 參數的版本。"""

    def to_payload(self) -> dict[str, Any]:
        """轉換成 API 回應的 JSON 內容。"""
        return {
            "configured": self.configured,
            "last4": self.last4,
            "updated_at": self.updated_at.isoformat()
            if self.updated_at
            else None,
            "version": self.version,
        }


class BearerTokenStore:
    """讀寫 SSM SecureString 參數中的 X API Bearer Token。"""

    def __init__(self, ssm_client: Any, parameter_name: str) -> None:
        """建立憑證存放區。

        Args:
            ssm_client: boto3 的 SSM client。
            parameter_name: SSM 參數名稱（含開頭的 ``/``）。
        """
        self._client = ssm_client
        self._name = parameter_name

    def status(self) -> CredentialStatus:
        """回傳 token 的狀態。

        Raises:
            ApiError: SSM 無法處理。
        """
        try:
            response = self._client.get_parameter(
                Name=self._name, WithDecryption=True
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ParameterNotFound"
            ):
                return CredentialStatus(configured=False)
            logger.exception("無法讀取 Bearer Token 參數")
            raise ApiError(502, "無法讀取 Bearer Token，請稍後再試") from exc
        parameter = response["Parameter"]
        value = str(parameter.get("Value", ""))
        return CredentialStatus(
            configured=bool(value),
            last4=value[-VISIBLE_SUFFIX:]
            if len(value) >= MIN_TOKEN_LENGTH
            else None,
            updated_at=parameter.get("LastModifiedDate"),
            version=parameter.get("Version"),
        )

    def update(self, token: str) -> CredentialStatus:
        """更換 token，並回傳更新後的狀態。

        Raises:
            BadRequestError: token 格式不正確。
            ApiError: SSM 無法處理。
        """
        token = token.strip()
        if not MIN_TOKEN_LENGTH <= len(token) <= MAX_TOKEN_LENGTH or any(
            char.isspace() for char in token
        ):
            raise BadRequestError(
                "Bearer Token 格式不正確，請確認貼上的是完整的 token"
            )
        try:
            response = self._client.put_parameter(
                Name=self._name,
                Value=token,
                Type="SecureString",
                Overwrite=True,
            )
        except ClientError as exc:
            logger.exception("無法更新 Bearer Token 參數")
            raise ApiError(502, "無法更新 Bearer Token，請稍後再試") from exc
        # 只記錄版本，不能把 token 寫進 log。
        logger.info(
            "已更新 X API Bearer Token", version=response.get("Version")
        )
        return self.status()
