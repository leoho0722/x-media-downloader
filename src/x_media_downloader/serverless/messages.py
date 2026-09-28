"""Cognito 自訂訊息 Lambda（Custom message trigger）。

Cognito 每寄一封信前都會呼叫這個 Lambda：

- 記錄寄信數量，讓邀請服務知道今天還能寄幾封。
- 把邀請信改成附上登入網址的中文信件。

這個 Lambda 失敗會讓 Cognito 的操作一併失敗（例如使用者收不到忘記密碼的
驗證碼），因此任何錯誤都只記錄 log，並保留 Cognito 預設的訊息。
"""

import html
from collections.abc import Callable, Mapping
from typing import Any

from x_media_downloader.logger import get_logger, log_context
from x_media_downloader.serverless import aws
from x_media_downloader.serverless.usage import EmailBudget

logger = get_logger("messages")
"""本模組的 logger。"""

INVITE_TRIGGER = "CustomMessage_AdminCreateUser"
"""管理員建立帳號（寄出邀請信）時的觸發來源。"""

INVITE_SUBJECT = "邀請你使用 X 媒體下載器"
"""邀請信的主旨。"""


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    """Lambda 進入點。"""
    try:
        aws.setup_logging()
        budget = aws.email_budget()
    except Exception:
        # 設定有誤時仍讓 Cognito 以預設內容寄信，不能讓寄信失敗。
        logger.exception("無法載入設定，改用預設內容")
        return event
    with log_context(
        aws_request_id=getattr(context, "aws_request_id", None),
        trigger=event.get("triggerSource"),
    ):
        return customize_message(event, budget=budget, web_url=aws.web_url)


def customize_message(
    event: dict[str, Any],
    *,
    budget: EmailBudget,
    web_url: Callable[[], str],
) -> dict[str, Any]:
    """記錄寄信數量，並在寄出邀請信時換成自訂內容。

    Args:
        event: Cognito 傳入的事件；會直接修改其中的 ``response``。
        budget: Cognito 的每日寄信額度。
        web_url: 回傳 Web 網址的函式。

    Returns:
        修改後的事件。
    """
    try:
        sent = budget.record()
        logger.info("記錄 Cognito 寄信", sent_today=sent)
    except Exception:
        logger.exception("無法記錄寄信數量")

    if event.get("triggerSource") != INVITE_TRIGGER:
        return event
    try:
        request: Mapping[str, Any] = event.get("request") or {}
        response = dict(event.get("response") or {})
        response["emailSubject"] = INVITE_SUBJECT
        response["emailMessage"] = invitation_email(
            username=request.get("usernameParameter") or "{username}",
            code=request.get("codeParameter") or "{####}",
            url=_safe_web_url(web_url),
        )
        event["response"] = response
    except Exception:
        logger.exception("無法產生邀請信，改用預設內容")
    return event


def invitation_email(*, username: str, code: str, url: str | None) -> str:
    """產生邀請信的 HTML 內容。

    Args:
        username: 帳號的佔位字串，由 Cognito 替換成實際帳號。
        code: 臨時密碼的佔位字串，由 Cognito 替換成實際密碼。
        url: Web 網址；無法取得時為 ``None``。
    """
    if url:
        escaped = html.escape(url, quote=True)
        link = (
            f'<p><a href="{escaped}">前往 X 媒體下載器登入</a><br>'
            f"{escaped}</p>"
        )
    else:
        link = "<p>請向邀請你的人索取網站網址。</p>"
    return (
        "<p>你好：</p>"
        "<p>你已受邀使用 X 媒體下載器，可以下載 X（原 Twitter）貼文中"
        "最高畫質的照片與影片。</p>"
        f"<p>帳號：{username}<br>臨時密碼：<strong>{code}</strong></p>"
        f"{link}"
        "<p>首次登入時需要設定新密碼；之後可以在網頁上新增 Passkey，"
        "改用 Face ID、Touch ID 或裝置螢幕鎖登入。</p>"
        "<p>臨時密碼 7 天內有效，過期請聯絡邀請你的人重新寄送。</p>"
    )


def _safe_web_url(web_url: Callable[[], str]) -> str | None:
    """取得 Web 網址；失敗時記錄 log 並回傳 ``None``。"""
    try:
        return web_url()
    except Exception:
        logger.exception("無法取得 Web 網址，邀請信將不附網址")
        return None
