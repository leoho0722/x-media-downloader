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


def client_ip(event: Mapping[str, Any]) -> str:
    """回傳使用者的 IP。

    請求經 CloudFront 轉送到 API Gateway 時，``sourceIp`` 是 CloudFront 的 IP；
    CloudFront 把使用者的 IP 附加在 ``X-Forwarded-For`` 的最後，API Gateway
    再附加 CloudFront 的 IP。因此去掉最後一個與 ``sourceIp`` 相同的項目後，
    取最後一個。使用者自己送的 ``X-Forwarded-For`` 只會出現在前面。

    直接呼叫 API Gateway（不經 CloudFront）時，前面的項目可由呼叫者任意
    指定；這類請求在確認來源時就會被拒絕（見 :mod:`origin`）。
    """
    identity = (event.get("requestContext") or {}).get("identity") or {}
    source = identity.get("sourceIp")
    source = source if isinstance(source, str) else ""
    forwarded = [
        part.strip()
        for part in header(event, "X-Forwarded-For").split(",")
        if part.strip()
    ]
    if forwarded and forwarded[-1] == source:
        forwarded.pop()
    return forwarded[-1] if forwarded else source


def path_parameter(event: Mapping[str, Any], name: str) -> str:
    """回傳路徑參數；不存在時回傳空字串。"""
    value = (event.get("pathParameters") or {}).get(name)
    return value if isinstance(value, str) else ""
