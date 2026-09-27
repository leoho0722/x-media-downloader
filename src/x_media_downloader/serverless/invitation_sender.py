"""排程 Lambda：每小時寄出已到寄送時間的邀請。

今天的寄信額度用完時，邀請會排到隔天寄送；這個 Lambda 由 EventBridge
排程觸發，依邀請的先後順序寄出，額度再次用完時其餘的繼續排程。
"""

from collections import Counter
from collections.abc import Mapping
from typing import Any

from x_media_downloader.logger import get_logger, log_context
from x_media_downloader.serverless import aws

logger = get_logger("invitation_sender")
"""本模組的 logger。"""


def handler(event: Mapping[str, Any], context: object) -> dict[str, int]:
    """Lambda 進入點。

    Returns:
        各狀態的邀請數量，例如 ``{"sent": 3, "queued": 2}``。
    """
    aws.setup_logging()
    with log_context(aws_request_id=getattr(context, "aws_request_id", None)):
        invitations = aws.invitation_service().send_due()
        counts = Counter(invitation.status.value for invitation in invitations)
        if invitations:
            logger.info("已處理排程邀請", due=len(invitations), **counts)
        else:
            logger.debug("沒有到期的排程邀請")
        return dict(counts)
