"""確認 API 請求經由 CloudFront 轉送，而不是直接呼叫 API Gateway。

CloudFront 轉送 ``/api/*`` 時以 ``X-Origin-Verify`` 標頭附加一個驗證值，
這個值在部署時由 Secrets Manager 產生（``template.yaml`` 的
``OriginVerifySecret``）。API Lambda 拒絕沒有帶上正確值的請求，因此：

- 知道 API Gateway 的網址也無法繞過 CloudFront 直接呼叫。
- ``X-Forwarded-For`` 中的使用者 IP 一定是 CloudFront 附加的，可以用來
  限制申請邀請的次數（見 :func:`apigw.client_ip`）。

驗證值不寫進 log 或錯誤訊息。
"""

import hmac
from collections.abc import Mapping
from typing import Any

from x_media_downloader.serverless.apigw import header

ORIGIN_VERIFY_HEADER = "X-Origin-Verify"
"""CloudFront 附加驗證值的請求標頭。"""


class OriginVerifier:
    """比對請求標頭中的驗證值。"""

    def __init__(self, secret: str) -> None:
        """建立驗證元件。

        Args:
            secret: CloudFront 附加的驗證值。

        Raises:
            ValueError: 驗證值是空的（設定有誤時一律拒絕，不會全部放行）。
        """
        if not secret:
            raise ValueError("來源驗證值不能是空的")
        self._secret = secret.encode()

    def __repr__(self) -> str:
        """不顯示驗證值。"""
        return "OriginVerifier(secret=***)"

    def verify(self, event: Mapping[str, Any]) -> bool:
        """請求帶有正確的驗證值時回傳 ``True``。

        以固定時間比對，避免從回應時間推測驗證值。
        """
        # 標頭可能含有無法以 UTF-8 編碼的字元（JSON 的單獨 surrogate）。
        value = header(event, ORIGIN_VERIFY_HEADER).encode(
            "utf-8", "surrogatepass"
        )
        return hmac.compare_digest(value, self._secret)


def load_origin_verifier(client: Any, secret_id: str) -> OriginVerifier:
    """從 Secrets Manager 讀取驗證值，建立驗證元件。

    Args:
        client: boto3 的 Secrets Manager client。
        secret_id: secret 的 ARN 或名稱。
    """
    response = client.get_secret_value(SecretId=secret_id)
    return OriginVerifier(response["SecretString"])
