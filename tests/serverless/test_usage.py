"""每日用量儲存庫的測試。"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.usage import (
    EMAIL_USAGE_ID,
    EmailBudget,
    Quota,
    QuotaExceededError,
    UsageRepository,
)

from .conftest import (
    ARCHIVE_BUCKET,
    INVITATIONS_TABLE,
    JOBS_TABLE,
    NOW,
    OTHER_USER,
    TAIPEI,
    TOKEN_PARAMETER,
    USAGE_TABLE,
    USER,
    FakeClock,
)

RESETS_AT = datetime(2026, 9, 28, tzinfo=TAIPEI)
"""NOW（台北時間 20:00）之後的下一次重置時間。"""


def test_consume_counts_jobs(usage: UsageRepository, usage_table: Any) -> None:
    first = usage.consume(USER)
    second = usage.consume(USER)

    assert first == Quota(limit=2, used=1, resets_at=RESETS_AT)
    assert second == Quota(limit=2, used=2, resets_at=RESETS_AT)
    assert second.remaining == 0
    item = usage_table.get_item(Key={"usage_key": f"{USER}#2026-09-27"})[
        "Item"
    ]
    assert item["job_count"] == 2
    assert item["user_id"] == USER
    assert item["day"] == "2026-09-27"
    # TTL 保留到重置後一天。
    assert item["expires_at"] == int(
        (RESETS_AT + timedelta(days=1)).timestamp()
    )


def test_consume_rejects_when_limit_reached(usage: UsageRepository) -> None:
    usage.consume(USER)
    usage.consume(USER)

    with pytest.raises(QuotaExceededError) as caught:
        usage.consume(USER)

    assert caught.value.quota == Quota(limit=2, used=2, resets_at=RESETS_AT)
    assert str(caught.value) == "今天已達每日 2 個下載工作的上限，請明天再試。"


def test_users_have_separate_quotas(usage: UsageRepository) -> None:
    usage.consume(USER)
    usage.consume(USER)

    assert usage.consume(OTHER_USER).used == 1


def test_quota_resets_at_midnight_in_quota_timezone(
    usage: UsageRepository, clock: FakeClock
) -> None:
    usage.consume(USER)
    usage.consume(USER)
    # 台北時間 23:59:59，仍是同一天。
    clock.now = RESETS_AT - timedelta(seconds=1)
    with pytest.raises(QuotaExceededError):
        usage.consume(USER)

    clock.now = RESETS_AT

    quota = usage.consume(USER)
    assert quota.used == 1
    assert quota.resets_at == RESETS_AT + timedelta(days=1)


def test_day_boundary_follows_quota_timezone(
    usage: UsageRepository, clock: FakeClock
) -> None:
    # UTC 16:30 已是台北隔天 00:30。
    clock.now = NOW.replace(hour=16, minute=30)

    quota = usage.consume(USER)

    assert quota.resets_at == datetime(2026, 9, 29, tzinfo=TAIPEI)


def test_current_does_not_consume(usage: UsageRepository) -> None:
    assert usage.current(USER) == Quota(limit=2, used=0, resets_at=RESETS_AT)

    usage.consume(USER)

    assert usage.current(USER).used == 1
    assert usage.current(USER).used == 1
    assert usage.consume(USER).used == 2


def test_refund_returns_one_job(usage: UsageRepository) -> None:
    usage.consume(USER)
    usage.consume(USER)

    usage.refund(USER)

    assert usage.consume(USER).used == 2


def test_refund_without_usage_is_ignored(
    usage: UsageRepository, usage_table: Any
) -> None:
    usage.refund(USER)

    assert usage_table.scan()["Items"] == []
    assert usage.consume(USER).used == 1


def test_quota_payload() -> None:
    quota = Quota(limit=20, used=3, resets_at=RESETS_AT)

    assert quota.to_payload() == {
        "limit": 20,
        "used": 3,
        "remaining": 17,
        "resets_at": "2026-09-28T00:00:00+08:00",
    }


def _settings(**overrides: Any) -> ServerlessSettings:
    """建立只帶必要欄位的 Lambda 設定。"""
    return ServerlessSettings(
        jobs_table=JOBS_TABLE,
        archive_bucket=ARCHIVE_BUCKET,
        usage_table=USAGE_TABLE,
        invitations_table=INVITATIONS_TABLE,
        x_api_bearer_token_parameter=TOKEN_PARAMETER,
        **overrides,
    )


def test_settings_quota_defaults() -> None:
    config = _settings()

    assert config.daily_job_limit == 20
    assert config.quota_timezone == "Asia/Taipei"
    assert config.email_daily_limit == 50
    assert config.user_pool_id is None
    assert config.web_url_parameter is None


@pytest.mark.parametrize("timezone", ["Mars/Olympus", "../etc", ""])
def test_settings_reject_invalid_timezone(timezone: str) -> None:
    with pytest.raises(ValidationError, match="不是有效的時區"):
        _settings(quota_timezone=timezone)


def test_settings_reject_non_positive_limit() -> None:
    with pytest.raises(ValidationError):
        _settings(daily_job_limit=0)


def test_email_budget_counts_sent_emails(
    budget: EmailBudget, usage_table: Any
) -> None:
    assert budget.status() == Quota(limit=2, used=0, resets_at=RESETS_AT)

    assert budget.record() == 1
    assert budget.record() == 2
    assert budget.record() == 3

    # 超過上限時（例如其他寄信）仍然記錄，但顯示時不超過上限。
    assert budget.status() == Quota(limit=2, used=2, resets_at=RESETS_AT)
    assert budget.status().remaining == 0
    item = usage_table.get_item(
        Key={"usage_key": f"{EMAIL_USAGE_ID}#2026-09-27"}
    )["Item"]
    assert item["email_count"] == 3
    assert item["expires_at"] == int(
        (RESETS_AT + timedelta(days=1)).timestamp()
    )


def test_email_budget_resets_next_day(
    budget: EmailBudget, clock: FakeClock
) -> None:
    budget.record()
    budget.record()

    clock.now = RESETS_AT

    assert budget.status() == Quota(
        limit=2, used=0, resets_at=RESETS_AT + timedelta(days=1)
    )


def test_email_budget_is_separate_from_job_quota(
    budget: EmailBudget, usage: UsageRepository
) -> None:
    budget.record()

    assert usage.current(USER).used == 0
    usage.consume(USER)
    assert budget.status().used == 1


def test_today_usage_lists_job_counts(
    usage: UsageRepository, budget: EmailBudget, clock: FakeClock
) -> None:
    usage.consume(USER)
    usage.consume(USER)
    usage.consume(OTHER_USER)
    usage.refund(OTHER_USER)
    budget.record()
    # 昨天的紀錄不算在今天。
    clock.now = NOW - timedelta(days=1)
    usage.consume("yesterday-user")
    clock.now = NOW

    today = usage.today()

    assert today.day == "2026-09-27"
    assert today.resets_at == RESETS_AT
    assert today.limit == usage.limit == 2
    # 退回後為 0 的人與寄信數量都不列出。
    assert today.counts == {USER: 2}
