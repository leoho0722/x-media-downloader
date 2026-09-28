"""管理員管理 Cognito 使用者：列出帳號、停用與啟用、管理員身分與登入憑證。"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from botocore.exceptions import ClientError

from x_media_downloader.logger import get_logger
from x_media_downloader.serverless.apigw import ApiError
from x_media_downloader.serverless.usage import EmailBudget

logger = get_logger("users")
"""本模組的 logger。"""

ADMIN_GROUP = "admins"
"""管理員所屬的 Cognito 群組；需與 SAM template 的 AdminGroup 一致。"""

FIRST_SIGN_IN_STATUS = "FORCE_CHANGE_PASSWORD"
"""還沒完成首次登入（仍在使用臨時密碼）的 Cognito 使用者狀態。"""


class UserAction(StrEnum):
    """管理員可以對使用者執行的操作。"""

    DISABLE = "disable"
    """停用帳號：無法登入，refresh token 失效。"""

    ENABLE = "enable"
    """啟用帳號。"""

    GRANT_ADMIN = "grant_admin"
    """設為管理員。"""

    REVOKE_ADMIN = "revoke_admin"
    """取消管理員身分。"""

    RESET_PASSWORD = "reset_password"
    """寄出重設密碼的驗證碼（會用掉一封寄信額度）。"""

    SIGN_OUT = "sign_out"
    """讓使用者在所有裝置登出（撤銷所有 refresh token）。"""


@dataclass(frozen=True, slots=True)
class UserSummary:
    """後台顯示的使用者資訊。"""

    id: str
    """Cognito 的使用者名稱，呼叫管理 API 時使用。"""

    sub: str
    """使用者 ID（ID token 的 ``sub``）。"""

    email: str
    """電子郵件。"""

    status: str
    """Cognito 的帳號狀態，例如 ``CONFIRMED``、``FORCE_CHANGE_PASSWORD``。"""

    enabled: bool
    """帳號是否啟用。"""

    is_admin: bool
    """是否為管理員。"""

    created_at: datetime
    """建立時間。"""

    updated_at: datetime
    """最後修改時間。"""

    def to_payload(self) -> dict[str, Any]:
        """轉換成 API 回應的 JSON 內容。"""
        return {
            "id": self.id,
            "sub": self.sub,
            "email": self.email,
            "status": self.status,
            "enabled": self.enabled,
            "is_admin": self.is_admin,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class UserDirectory:
    """以 Cognito 管理 API 管理 User Pool 的使用者。"""

    def __init__(
        self, client: Any, user_pool_id: str, *, budget: EmailBudget
    ) -> None:
        """建立使用者目錄。

        Args:
            client: boto3 的 ``cognito-idp`` client。
            user_pool_id: Cognito User Pool ID。
            budget: Cognito 的每日寄信額度；重設密碼會寄信。
        """
        self._client = client
        self._user_pool_id = user_pool_id
        self._budget = budget

    def list_users(self) -> list[UserSummary]:
        """回傳所有使用者，依電子郵件排序。

        Raises:
            ApiError: Cognito 無法處理。
        """
        try:
            admins = set(self._admin_usernames())
            users = [
                _summary(user, user.get("Attributes", []), admins)
                for user in self._paginate(
                    "list_users", "Users", "PaginationToken"
                )
            ]
        except ClientError as exc:
            raise _cognito_error(exc) from exc
        users.sort(key=lambda user: user.email)
        return users

    def get(self, user_id: str) -> UserSummary:
        """回傳指定的使用者。

        Raises:
            ApiError: 找不到使用者（404）或 Cognito 無法處理。
        """
        try:
            user = self._client.admin_get_user(
                UserPoolId=self._user_pool_id, Username=user_id
            )
            groups = self._client.admin_list_groups_for_user(
                UserPoolId=self._user_pool_id, Username=user_id
            )
        except ClientError as exc:
            raise _cognito_error(exc) from exc
        admins = (
            {user["Username"]}
            if any(
                group.get("GroupName") == ADMIN_GROUP
                for group in groups.get("Groups", [])
            )
            else set()
        )
        return _summary(user, user.get("UserAttributes", []), admins)

    def perform(self, user_id: str, action: UserAction, *, actor: str) -> str:
        """對使用者執行操作。

        Args:
            user_id: 使用者的 Cognito 使用者名稱。
            action: 要執行的操作。
            actor: 執行操作的管理員（``sub``）；不能停用自己或取消自己的
                管理員身分，避免後台沒有人能管理。

        Returns:
            顯示給管理員的結果訊息。

        Raises:
            ApiError: 不允許的操作，或 Cognito 無法處理。
        """
        user = self.get(user_id)
        if user.sub == actor and action is UserAction.DISABLE:
            raise ApiError(400, "不能停用自己的帳號")
        if user.sub == actor and action is UserAction.REVOKE_ADMIN:
            raise ApiError(400, "不能取消自己的管理員身分")
        if action is UserAction.RESET_PASSWORD:
            self._check_can_reset_password(user)

        params = {"UserPoolId": self._user_pool_id, "Username": user.id}
        try:
            match action:
                case UserAction.DISABLE:
                    self._client.admin_disable_user(**params)
                    message = f"已停用 {user.email}"
                case UserAction.ENABLE:
                    self._client.admin_enable_user(**params)
                    message = f"已啟用 {user.email}"
                case UserAction.GRANT_ADMIN:
                    self._client.admin_add_user_to_group(
                        **params, GroupName=ADMIN_GROUP
                    )
                    message = f"已把 {user.email} 設為管理員"
                case UserAction.REVOKE_ADMIN:
                    self._client.admin_remove_user_from_group(
                        **params, GroupName=ADMIN_GROUP
                    )
                    message = f"已取消 {user.email} 的管理員身分"
                case UserAction.RESET_PASSWORD:
                    self._client.admin_reset_user_password(**params)
                    message = f"已寄出重設密碼的驗證碼給 {user.email}"
                case UserAction.SIGN_OUT:
                    self._client.admin_user_global_sign_out(**params)
                    message = (
                        f"已讓 {user.email} 在所有裝置登出，最長 1 小時內生效"
                    )
        except ClientError as exc:
            raise _cognito_error(exc) from exc
        logger.info(
            "已執行使用者操作",
            action=action.value,
            target=user.email,
        )
        return message

    def _check_can_reset_password(self, user: UserSummary) -> None:
        """確認可以寄出重設密碼的驗證碼。"""
        if user.status == FIRST_SIGN_IN_STATUS:
            raise ApiError(
                400,
                "這個帳號還沒完成首次登入，請到「邀請管理」重新寄送邀請",
            )
        if not user.enabled:
            raise ApiError(400, "帳號已停用，請先啟用再重設密碼")
        if self._budget.status().remaining <= 0:
            raise ApiError(429, "今天的寄信額度已用完，請明天再試")

    def _admin_usernames(self) -> Iterator[str]:
        """逐一回傳管理員群組中的使用者名稱。"""
        for user in self._paginate(
            "list_users_in_group", "Users", "NextToken", GroupName=ADMIN_GROUP
        ):
            yield user["Username"]

    def _paginate(
        self, method: str, key: str, token_name: str, **kwargs: Any
    ) -> Iterator[Mapping[str, Any]]:
        """逐頁呼叫 Cognito 的列表 API。"""
        call = getattr(self._client, method)
        params: dict[str, Any] = {"UserPoolId": self._user_pool_id, **kwargs}
        while True:
            response = call(**params)
            yield from response.get(key, [])
            token = response.get(token_name)
            if not token:
                return
            params[token_name] = token


def _summary(
    user: Mapping[str, Any],
    attributes: list[Mapping[str, str]],
    admins: set[str],
) -> UserSummary:
    """把 Cognito 的使用者資料轉換成後台顯示的資訊。"""
    values = {item["Name"]: item["Value"] for item in attributes}
    return UserSummary(
        id=user["Username"],
        sub=values.get("sub", user["Username"]),
        email=values.get("email", ""),
        status=user.get("UserStatus", "UNKNOWN"),
        enabled=bool(user.get("Enabled", True)),
        is_admin=user["Username"] in admins,
        created_at=user["UserCreateDate"],
        updated_at=user["UserLastModifiedDate"],
    )


def _cognito_error(exc: ClientError) -> ApiError:
    """把 Cognito 的錯誤轉換成回應給管理員的錯誤。"""
    error = exc.response.get("Error", {})
    code = str(error.get("Code", ""))
    message = str(error.get("Message", ""))
    logger.warning("Cognito 操作失敗", code=code, reason=message)
    if code == "UserNotFoundException":
        return ApiError(404, "找不到這個使用者")
    if code == "LimitExceededException" or "email limit" in message.lower():
        return ApiError(429, "今天的寄信額度已用完，請明天再試")
    if code == "TooManyRequestsException":
        return ApiError(429, "操作太頻繁，請稍後再試")
    if code in {"NotAuthorizedException", "InvalidParameterException"}:
        return ApiError(400, f"Cognito 拒絕這個操作（{code}）")
    return ApiError(502, "Cognito 暫時無法處理，請稍後再試")
