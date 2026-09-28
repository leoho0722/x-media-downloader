"""查詢使用者是否已經註冊 passkey。

Cognito 沒有管理員查詢 passkey 的 API，只能以使用者本人的 access token
（需要 ``aws.cognito.signin.user.admin`` scope）呼叫
``ListWebAuthnCredentials``。這個操作不經過 IAM，Lambda 角色不需要額外權限。
"""

from typing import Any

from botocore.exceptions import ClientError

from x_media_downloader.logger import get_logger

logger = get_logger("passkeys")
"""本模組的 logger。"""

INVALID_TOKEN_ERRORS = frozenset({"NotAuthorizedException"})
"""代表 access token 無效、過期或已撤銷的 Cognito 錯誤代碼。"""


class PasskeyLookupError(Exception):
    """無法向 Cognito 查詢 passkey。"""


class InvalidAccessTokenError(PasskeyLookupError):
    """Cognito 不接受這個 access token（無效、過期或已撤銷）。"""


class PasskeyDirectory:
    """以使用者的 access token 向 Cognito 查詢 passkey。"""

    def __init__(self, client: Any) -> None:
        """建立查詢元件。

        Args:
            client: boto3 的 Cognito User Pool（``cognito-idp``）client。
        """
        self._client = client

    def has_passkey(self, access_token: str) -> bool:
        """回傳 access token 的擁有者是否已經註冊至少一個 passkey。

        Raises:
            InvalidAccessTokenError: Cognito 不接受這個 access token。
            PasskeyLookupError: 其他 Cognito 錯誤。
        """
        try:
            response = self._client.list_web_authn_credentials(
                AccessToken=access_token, MaxResults=1
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in INVALID_TOKEN_ERRORS:
                raise InvalidAccessTokenError(code) from exc
            logger.warning("無法向 Cognito 查詢 passkey", code=code)
            raise PasskeyLookupError(code) from exc
        return bool(response.get("Credentials"))
