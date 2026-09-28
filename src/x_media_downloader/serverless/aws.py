"""建立 Lambda 共用的 AWS 資源（每個執行環境只建立一次）。"""

from datetime import timedelta
from functools import cache
from typing import Any
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config

from x_media_downloader.logger import configure_logging
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.credentials import BearerTokenStore
from x_media_downloader.serverless.invitation_requests import (
    CognitoAccounts,
    InvitationRequestService,
    RequestLimiter,
    RequestLimits,
)
from x_media_downloader.serverless.invitations import (
    CognitoInviter,
    InvitationRepository,
    InvitationService,
)
from x_media_downloader.serverless.jobs import JobRepository
from x_media_downloader.serverless.origin import (
    OriginVerifier,
    load_origin_verifier,
)
from x_media_downloader.serverless.passkeys import PasskeyDirectory
from x_media_downloader.serverless.usage import EmailBudget, UsageRepository
from x_media_downloader.serverless.users import UserDirectory

S3_CONFIG = Config(
    signature_version="s3v4", s3={"addressing_style": "virtual"}
)
"""S3 client 設定：presigned URL 使用 SigV4 與區域性的 virtual-hosted 網址。"""


@cache
def settings() -> ServerlessSettings:
    """回傳從環境變數載入的設定。"""
    return ServerlessSettings()  # type: ignore[call-arg]


@cache
def setup_logging() -> None:
    """設定 XMDLogger：在 Lambda 上輸出 JSON 給 CloudWatch。"""
    config = settings()
    configure_logging(config.log_level, config.log_format)


@cache
def job_repository() -> JobRepository:
    """回傳下載工作的 DynamoDB 儲存庫。"""
    config = settings()
    table = boto3.resource("dynamodb").Table(config.jobs_table)
    return JobRepository(
        table, retention=timedelta(days=config.job_retention_days)
    )


@cache
def usage_repository() -> UsageRepository:
    """回傳每人每日用量的 DynamoDB 儲存庫。"""
    config = settings()
    table = boto3.resource("dynamodb").Table(config.usage_table)
    return UsageRepository(
        table,
        limit=config.daily_job_limit,
        timezone=ZoneInfo(config.quota_timezone),
    )


@cache
def email_budget() -> EmailBudget:
    """回傳 Cognito 的每日寄信額度。"""
    config = settings()
    table = boto3.resource("dynamodb").Table(config.usage_table)
    return EmailBudget(
        table,
        limit=config.email_daily_limit,
        timezone=ZoneInfo(config.quota_timezone),
    )


@cache
def invitation_service() -> InvitationService:
    """回傳邀請使用者的服務。"""
    config = settings()
    if not config.user_pool_id:
        raise RuntimeError("未設定 XMD_USER_POOL_ID")
    table = boto3.resource("dynamodb").Table(config.invitations_table)
    return InvitationService(
        InvitationRepository(table),
        CognitoInviter(cognito_client(), config.user_pool_id),
        email_budget(),
    )


@cache
def invitation_request_service() -> InvitationRequestService:
    """回傳接受使用者申請邀請的服務（不需要登入的 API）。"""
    config = settings()
    if not config.user_pool_id:
        raise RuntimeError("未設定 XMD_USER_POOL_ID")
    dynamodb = boto3.resource("dynamodb")
    return InvitationRequestService(
        InvitationRepository(dynamodb.Table(config.invitations_table)),
        CognitoAccounts(cognito_client(), config.user_pool_id),
        RequestLimiter(
            dynamodb.Table(config.usage_table),
            RequestLimits(
                per_ip_per_hour=config.invitation_requests_per_ip_per_hour,
                daily=config.invitation_request_daily_limit,
            ),
            timezone=ZoneInfo(config.quota_timezone),
        ),
    )


@cache
def user_directory() -> UserDirectory:
    """回傳 Cognito 使用者目錄（管理後台）。"""
    config = settings()
    if not config.user_pool_id:
        raise RuntimeError("未設定 XMD_USER_POOL_ID")
    return UserDirectory(
        cognito_client(), config.user_pool_id, budget=email_budget()
    )


@cache
def bearer_token_store() -> BearerTokenStore:
    """回傳 X API Bearer Token 的存放區（管理後台）。"""
    return BearerTokenStore(
        ssm_client(), settings().x_api_bearer_token_parameter
    )


@cache
def ssm_client() -> Any:
    """回傳 SSM client。"""
    return boto3.client("ssm")


@cache
def cognito_client() -> Any:
    """回傳 Cognito User Pool 的 client。"""
    return boto3.client("cognito-idp")


@cache
def passkey_directory() -> PasskeyDirectory:
    """回傳以使用者 access token 查詢 Passkey 的元件。"""
    return PasskeyDirectory(cognito_client())


@cache
def secrets_client() -> Any:
    """回傳 Secrets Manager client。"""
    return boto3.client("secretsmanager")


@cache
def origin_verifier() -> OriginVerifier:
    """回傳確認請求經由 CloudFront 轉送的元件。

    驗證值從 Secrets Manager 讀取一次，之後由同一個執行環境沿用。
    """
    secret_id = settings().origin_verify_secret_id
    if not secret_id:
        raise RuntimeError("未設定 XMD_ORIGIN_VERIFY_SECRET_ID")
    return load_origin_verifier(secrets_client(), secret_id)


@cache
def web_url() -> str:
    """從 SSM Parameter Store 讀取 Web 網址（寫在邀請信中）。"""
    name = settings().web_url_parameter
    if not name:
        raise RuntimeError("未設定 XMD_WEB_URL_PARAMETER")
    response = ssm_client().get_parameter(Name=name)
    url: str = response["Parameter"]["Value"]
    return url


@cache
def archive_store() -> ArchiveStore:
    """回傳個別檔案與 zip 檔的 S3 儲存空間。"""
    return ArchiveStore(
        boto3.client("s3", config=S3_CONFIG), settings().archive_bucket
    )


@cache
def lambda_client() -> Any:
    """回傳 Lambda client。"""
    return boto3.client("lambda")


def bearer_token() -> str:
    """從 SSM Parameter Store 讀取 X API Bearer Token（SecureString）。

    不快取：每個下載工作都重新讀取，管理員在後台更換 token 後立即生效。
    """
    response = ssm_client().get_parameter(
        Name=settings().x_api_bearer_token_parameter, WithDecryption=True
    )
    token: str = response["Parameter"]["Value"]
    return token


def reset() -> None:
    """清除快取的設定與 client（供測試使用）。"""
    for factory in (
        settings,
        setup_logging,
        job_repository,
        usage_repository,
        email_budget,
        invitation_service,
        invitation_request_service,
        user_directory,
        bearer_token_store,
        ssm_client,
        cognito_client,
        passkey_directory,
        secrets_client,
        origin_verifier,
        web_url,
        archive_store,
        lambda_client,
    ):
        factory.cache_clear()
