"""API Gateway（Lambda proxy integration）請求與回應的共用工具。"""

import base64
import json
from collections.abc import Mapping
from typing import Any

RESPONSE_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
}
"""所有 API 回應共用的 HTTP 標頭。"""

type Response = dict[str, Any]
"""API Gateway Lambda proxy integration 的回應格式。"""


class ApiError(Exception):
    """要以指定 HTTP 狀態碼回應給使用者的錯誤。"""

    def __init__(self, status_code: int, message: str, **details: Any) -> None:
        """建立錯誤。

        Args:
            status_code: HTTP 狀態碼。
            message: 顯示給使用者的錯誤訊息。
            details: 附加在回應中的其他欄位。
        """
        super().__init__(message)
        self.status_code = status_code
        """HTTP 狀態碼。"""

        self.details = details
        """附加在回應中的其他欄位。"""


class BadRequestError(ApiError):
    """請求內容不正確，回應 HTTP 400。"""

    def __init__(self, message: str, **details: Any) -> None:
        """建立錯誤。

        Args:
            message: 顯示給使用者的錯誤訊息。
            details: 附加在回應中的其他欄位。
        """
        super().__init__(400, message, **details)


def json_response(status_code: int, body: Mapping[str, Any]) -> Response:
    """建立 Lambda proxy integration 的 JSON 回應。"""
    return {
        "statusCode": status_code,
        "headers": RESPONSE_HEADERS,
        "body": json.dumps(body, ensure_ascii=False),
    }


def json_body(event: Mapping[str, Any]) -> dict[str, Any]:
    """解析請求的 JSON body。

    Raises:
        BadRequestError: body 不是 JSON 物件。
    """
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise BadRequestError("請求內容必須是 JSON") from exc
    if not isinstance(body, dict):
        raise BadRequestError("請求內容必須是 JSON 物件")
    return body


def claims(event: Mapping[str, Any]) -> Mapping[str, Any]:
    """取出 Cognito authorizer 驗證過的 ID token claims。"""
    context = event.get("requestContext") or {}
    values = (context.get("authorizer") or {}).get("claims")
    return values if isinstance(values, Mapping) else {}


def user_id(claims: Mapping[str, Any]) -> str | None:
    """從 claims 取出使用者 ID（``sub``）。"""
    sub = claims.get("sub")
    return sub if isinstance(sub, str) and sub else None


def header(event: Mapping[str, Any], name: str) -> str:
    """回傳請求標頭（名稱不分大小寫）；不存在時回傳空字串。"""
    wanted = name.lower()
    for key, value in (event.get("headers") or {}).items():
        if isinstance(key, str) and key.lower() == wanted:
            return value if isinstance(value, str) else ""
    return ""


def path_parameter(event: Mapping[str, Any], name: str) -> str:
    """回傳路徑參數；不存在時回傳空字串。"""
    value = (event.get("pathParameters") or {}).get(name)
    return value if isinstance(value, str) else ""
