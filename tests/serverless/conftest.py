"""以 moto 模擬 AWS 服務的共用 fixture。"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import boto3
import pytest
from moto import mock_aws

from x_media_downloader.serverless import aws
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.aws import S3_CONFIG
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.jobs import JobRepository
from x_media_downloader.serverless.usage import UsageRepository

REGION = "ap-northeast-1"
"""測試使用的 AWS 區域。"""

JOBS_TABLE = "xmd-jobs"
"""測試用的 DynamoDB 資料表名稱。"""

ARCHIVE_BUCKET = "xmd-archives"
"""測試用的 S3 bucket 名稱。"""

USAGE_TABLE = "xmd-usage"
"""測試用的每日用量 DynamoDB 資料表名稱。"""

USER = "user-1"
"""測試用的使用者 ID（Cognito 的 sub）。"""

OTHER_USER = "user-2"
"""另一位測試用的使用者 ID。"""

TAIPEI = ZoneInfo("Asia/Taipei")
"""每日配額使用的時區。"""

TOKEN_PARAMETER = "/x-media-downloader/x-api-bearer-token"
"""測試用的 SSM 參數名稱。"""

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
"""測試使用的固定時間。"""


class FakeClock:
    """可手動調整的時鐘。"""

    def __init__(self, now: datetime = NOW) -> None:
        """設定起始時間。"""
        self.now = now
        """目前時間。"""

    def __call__(self) -> datetime:
        """回傳目前時間。"""
        return self.now

    def advance(self, seconds: float) -> None:
        """讓時間前進 ``seconds`` 秒。"""
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def aws_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """設定假的 AWS 認證並啟用 moto，確保不會連到真實 AWS。"""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    aws.reset()
    with mock_aws():
        yield
    aws.reset()


@pytest.fixture
def jobs_table(aws_environment: None) -> Any:
    """建立與 SAM template 相同結構的 DynamoDB 資料表。"""
    dynamodb = boto3.resource("dynamodb", region_name=REGION)
    table = dynamodb.create_table(
        TableName=JOBS_TABLE,
        KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
        AttributeDefinitions=[
            {"AttributeName": "job_id", "AttributeType": "S"}
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    dynamodb.meta.client.update_time_to_live(
        TableName=JOBS_TABLE,
        TimeToLiveSpecification={
            "Enabled": True,
            "AttributeName": "expires_at",
        },
    )
    return table


@pytest.fixture
def usage_table(aws_environment: None) -> Any:
    """建立與 SAM template 相同結構的每日用量資料表。"""
    dynamodb = boto3.resource("dynamodb", region_name=REGION)
    return dynamodb.create_table(
        TableName=USAGE_TABLE,
        KeySchema=[{"AttributeName": "usage_key", "KeyType": "HASH"}],
        AttributeDefinitions=[
            {"AttributeName": "usage_key", "AttributeType": "S"}
        ],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture
def s3_client(aws_environment: None) -> Any:
    """建立測試用的 bucket，並回傳 S3 client。"""
    client = boto3.client("s3", region_name=REGION, config=S3_CONFIG)
    client.create_bucket(
        Bucket=ARCHIVE_BUCKET,
        CreateBucketConfiguration={"LocationConstraint": REGION},
    )
    return client


@pytest.fixture
def clock() -> FakeClock:
    """回傳固定在 :data:`NOW` 的時鐘。"""
    return FakeClock()


@pytest.fixture
def repository(jobs_table: Any, clock: FakeClock) -> JobRepository:
    """回傳使用 moto 資料表的工作儲存庫。"""
    return JobRepository(jobs_table, retention=timedelta(days=1), clock=clock)


@pytest.fixture
def usage(usage_table: Any, clock: FakeClock) -> UsageRepository:
    """回傳每日上限為 2 的用量儲存庫，方便測試達到上限。"""
    return UsageRepository(usage_table, limit=2, timezone=TAIPEI, clock=clock)


@pytest.fixture
def archives(s3_client: Any) -> ArchiveStore:
    """回傳使用 moto bucket 的 zip 儲存空間。"""
    return ArchiveStore(s3_client, ARCHIVE_BUCKET)


@pytest.fixture
def settings() -> ServerlessSettings:
    """回傳測試用的 Lambda 設定。"""
    return ServerlessSettings(
        jobs_table=JOBS_TABLE,
        archive_bucket=ARCHIVE_BUCKET,
        usage_table=USAGE_TABLE,
        x_api_bearer_token_parameter=TOKEN_PARAMETER,
        worker_function="xmd-worker",
        retries=0,
    )
