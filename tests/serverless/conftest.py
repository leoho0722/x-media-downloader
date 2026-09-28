"""以 moto 模擬 AWS 服務的共用 fixture。"""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from x_media_downloader.serverless import aws
from x_media_downloader.serverless.admin_api import AdminDependencies
from x_media_downloader.serverless.api import ApiDependencies
from x_media_downloader.serverless.archive import ArchiveStore
from x_media_downloader.serverless.aws import S3_CONFIG
from x_media_downloader.serverless.config import ServerlessSettings
from x_media_downloader.serverless.credentials import BearerTokenStore
from x_media_downloader.serverless.invitation_requests import (
    CognitoAccounts,
    InvitationRequestService,
    RequestLimiter,
    RequestLimits,
)
from x_media_downloader.serverless.invitations import (
    InvitationRepository,
    InvitationService,
    InviteOutcome,
    InviteResult,
)
from x_media_downloader.serverless.jobs import JobRepository
from x_media_downloader.serverless.origin import (
    ORIGIN_VERIFY_HEADER,
    OriginVerifier,
)
from x_media_downloader.serverless.passkeys import PasskeyDirectory
from x_media_downloader.serverless.usage import EmailBudget, UsageRepository
from x_media_downloader.serverless.users import UserDirectory

REGION = "ap-northeast-1"
"""測試使用的 AWS 區域。"""

JOBS_TABLE = "xmd-jobs"
"""測試用的 DynamoDB 資料表名稱。"""

ARCHIVE_BUCKET = "xmd-archives"
"""測試用的 S3 bucket 名稱。"""

USAGE_TABLE = "xmd-usage"
"""測試用的每日用量 DynamoDB 資料表名稱。"""

INVITATIONS_TABLE = "xmd-invitations"
"""測試用的邀請 DynamoDB 資料表名稱。"""

USER_POOL_ID = "ap-northeast-1_TEST"
"""測試用的 Cognito User Pool ID。"""

USER = "user-1"
"""測試用的使用者 ID（Cognito 的 sub）。"""

OTHER_USER = "user-2"
"""另一位測試用的使用者 ID。"""

TAIPEI = ZoneInfo("Asia/Taipei")
"""每日配額使用的時區。"""

TOKEN_PARAMETER = "/x-media-downloader/x-api-bearer-token"
"""測試用的 SSM 參數名稱。"""

ACCESS_TOKEN = "access-token-of-user-1"
"""``USER`` 的 access token（假值）。"""

REQUEST_LIMITS = RequestLimits(per_ip_per_hour=3, daily=5)
"""測試用的邀請申請上限。"""

ORIGIN_SECRET = "OriginVerifyValueForTests0123456789"
"""測試用的來源驗證值（CloudFront 附加在請求中）。"""

ORIGIN_SECRET_NAME = "x-media-downloader/origin-verify"
"""測試用的來源驗證值 secret 名稱。"""

ORIGIN_HEADERS = {ORIGIN_VERIFY_HEADER: ORIGIN_SECRET}
"""經由 CloudFront 轉送的請求帶有的標頭。"""

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
"""測試使用的固定時間。"""


def set_lambda_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """設定 Lambda 共用的必要環境變數（SAM template 的 Globals）。"""
    monkeypatch.setenv("XMD_JOBS_TABLE", JOBS_TABLE)
    monkeypatch.setenv("XMD_ARCHIVE_BUCKET", ARCHIVE_BUCKET)
    monkeypatch.setenv("XMD_USAGE_TABLE", USAGE_TABLE)
    monkeypatch.setenv("XMD_INVITATIONS_TABLE", INVITATIONS_TABLE)
    monkeypatch.setenv("XMD_X_API_BEARER_TOKEN_PARAMETER", TOKEN_PARAMETER)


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
def invitations_table(aws_environment: None) -> Any:
    """建立與 SAM template 相同結構的邀請資料表。"""
    dynamodb = boto3.resource("dynamodb", region_name=REGION)
    return dynamodb.create_table(
        TableName=INVITATIONS_TABLE,
        KeySchema=[{"AttributeName": "email", "KeyType": "HASH"}],
        AttributeDefinitions=[
            {"AttributeName": "email", "AttributeType": "S"}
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
def budget(usage_table: Any, clock: FakeClock) -> EmailBudget:
    """回傳每天只能寄 2 封信的寄信額度，方便測試額度用完。"""
    return EmailBudget(usage_table, limit=2, timezone=TAIPEI, clock=clock)


class FakeInviter:
    """記錄邀請、不呼叫 Cognito 的邀請元件。

    寄出時會記錄寄信數量，模擬 Cognito 呼叫自訂訊息 Lambda 的行為。
    """

    def __init__(self, budget: EmailBudget) -> None:
        """設定要記錄寄信數量的額度。"""
        self.budget = budget
        """寄出時記錄寄信數量的額度。"""

        self.invited: list[str] = []
        """被呼叫邀請的電子郵件（依呼叫順序）。"""

        self.results: dict[str, InviteResult] = {}
        """指定電子郵件的邀請結果；未指定的一律寄出成功。"""

        self.on_invite: Callable[[str], None] | None = None
        """每次邀請時額外執行的動作。"""

    def invite(self, email: str) -> InviteResult:
        """記錄邀請並回傳預設的結果。"""
        self.invited.append(email)
        if self.on_invite is not None:
            self.on_invite(email)
        result = self.results.get(email, InviteResult(InviteOutcome.SENT))
        if result.outcome is InviteOutcome.SENT:
            self.budget.record()
        return result


@pytest.fixture
def inviter(budget: EmailBudget) -> FakeInviter:
    """回傳不呼叫 Cognito 的邀請元件。"""
    return FakeInviter(budget)


@pytest.fixture
def invitation_repository(invitations_table: Any) -> InvitationRepository:
    """回傳使用 moto 資料表的邀請儲存庫。"""
    return InvitationRepository(invitations_table)


@pytest.fixture
def invitation_service(
    invitation_repository: InvitationRepository,
    inviter: FakeInviter,
    budget: EmailBudget,
    clock: FakeClock,
) -> InvitationService:
    """回傳以假邀請元件組成的邀請服務。"""
    return InvitationService(
        invitation_repository, inviter, budget, clock=clock
    )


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
        invitations_table=INVITATIONS_TABLE,
        x_api_bearer_token_parameter=TOKEN_PARAMETER,
        worker_function="xmd-worker",
        retries=0,
    )


class FakeLauncher:
    """記錄啟動請求、不呼叫 Lambda 的 Worker 啟動器。"""

    def __init__(self, error: Exception | None = None) -> None:
        """設定啟動時是否拋出例外。"""
        self.error = error
        """啟動時要拋出的例外；``None`` 表示成功。"""

        self.launched: list[str] = []
        """已啟動的工作 ID。"""

        self.selections: list[tuple[str, str]] = []
        """已啟動的打包請求（工作 ID、選取 ID）。"""

    def launch(self, job_id: str, selection_id: str | None = None) -> None:
        """記錄啟動請求，或拋出預設的例外。"""
        if self.error is not None:
            raise self.error
        if selection_id:
            self.selections.append((job_id, selection_id))
        else:
            self.launched.append(job_id)


class FakeCognitoIdp:
    """在記憶體中模擬 Cognito 管理 API 的 client。

    參數沿用 boto3 的大寫命名，因此以關鍵字參數接收。列表一頁只回傳 2 筆，
    用來測試分頁。
    """

    PAGE_SIZE = 2
    """列表 API 每頁回傳的筆數。"""

    def __init__(self) -> None:
        """建立沒有任何使用者的 User Pool。"""
        self.users: dict[str, dict[str, Any]] = {}
        """使用者名稱對應的使用者資料。"""

        self.admins: set[str] = set()
        """管理員群組中的使用者名稱。"""

        self.calls: list[tuple[str, str]] = []
        """會修改狀態的呼叫（方法名稱、使用者名稱）。"""

        self.errors: dict[str, tuple[str, str]] = {}
        """指定方法要拋出的錯誤（錯誤代碼、訊息）。"""

        self.passkeys: dict[str, int] = {}
        """access token 對應的 Passkey 數量；不在其中的 token 視為無效。"""

    def add_user(
        self,
        username: str,
        email: str,
        *,
        status: str = "CONFIRMED",
        enabled: bool = True,
        admin: bool = False,
    ) -> None:
        """新增使用者。"""
        self.users[username] = {
            "Username": username,
            "UserStatus": status,
            "Enabled": enabled,
            "UserCreateDate": NOW,
            "UserLastModifiedDate": NOW,
            "Attributes": [
                {"Name": "sub", "Value": username},
                {"Name": "email", "Value": email},
            ],
        }
        if admin:
            self.admins.add(username)

    def list_users(self, **kwargs: Any) -> dict[str, Any]:
        """模擬 ``ListUsers``：列出使用者。"""
        self._check("list_users")
        return self._page(
            list(self.users.values()), kwargs, "PaginationToken", "Users"
        )

    def list_users_in_group(self, **kwargs: Any) -> dict[str, Any]:
        """模擬 ``ListUsersInGroup``：列出群組中的使用者。"""
        self._check("list_users_in_group")
        members = [self.users[name] for name in sorted(self.admins)]
        return self._page(members, kwargs, "NextToken", "Users")

    def admin_get_user(self, **kwargs: Any) -> dict[str, Any]:
        """模擬 ``AdminGetUser``：查詢使用者。"""
        self._check("admin_get_user")
        user = self._user(kwargs["Username"])
        return {
            key: value for key, value in user.items() if key != "Attributes"
        } | {"UserAttributes": user["Attributes"]}

    def admin_list_groups_for_user(self, **kwargs: Any) -> dict[str, Any]:
        """模擬 ``AdminListGroupsForUser``：列出使用者所屬的群組。"""
        username = self._user(kwargs["Username"])["Username"]
        groups = [{"GroupName": "admins"}] if username in self.admins else []
        return {"Groups": groups}

    def admin_disable_user(self, **kwargs: Any) -> None:
        """模擬 ``AdminDisableUser``：停用使用者。"""
        self._record("admin_disable_user", kwargs)["Enabled"] = False

    def admin_enable_user(self, **kwargs: Any) -> None:
        """模擬 ``AdminEnableUser``：啟用使用者。"""
        self._record("admin_enable_user", kwargs)["Enabled"] = True

    def admin_add_user_to_group(self, **kwargs: Any) -> None:
        """模擬 ``AdminAddUserToGroup``：把使用者加入群組。"""
        assert kwargs["GroupName"] == "admins"
        self.admins.add(
            self._record("admin_add_user_to_group", kwargs)["Username"]
        )

    def admin_remove_user_from_group(self, **kwargs: Any) -> None:
        """模擬 ``AdminRemoveUserFromGroup``：把使用者移出群組。"""
        assert kwargs["GroupName"] == "admins"
        user = self._record("admin_remove_user_from_group", kwargs)
        self.admins.discard(user["Username"])

    def admin_reset_user_password(self, **kwargs: Any) -> None:
        """模擬 ``AdminResetUserPassword``：寄出重設密碼的驗證碼。"""
        self._record("admin_reset_user_password", kwargs)["UserStatus"] = (
            "RESET_REQUIRED"
        )

    def admin_user_global_sign_out(self, **kwargs: Any) -> None:
        """模擬 ``AdminUserGlobalSignOut``：讓使用者在所有裝置登出。"""
        self._record("admin_user_global_sign_out", kwargs)

    def list_web_authn_credentials(self, **kwargs: Any) -> dict[str, Any]:
        """模擬 ``ListWebAuthnCredentials``：列出 token 擁有者的 Passkey。"""
        self._check("list_web_authn_credentials")
        token = kwargs["AccessToken"]
        if token not in self.passkeys:
            raise ClientError(
                {
                    "Error": {
                        "Code": "NotAuthorizedException",
                        "Message": "Invalid Access Token",
                    }
                },
                "list_web_authn_credentials",
            )
        count = min(self.passkeys[token], kwargs.get("MaxResults", 20))
        return {
            "Credentials": [
                {
                    "CredentialId": f"credential-{n}",
                    "FriendlyCredentialName": f"裝置 {n}",
                    "RelyingPartyId": "xmd.auth.example.test",
                    "AuthenticatorTransports": ["internal"],
                    "CreatedAt": NOW,
                }
                for n in range(count)
            ]
        }

    def _record(self, method: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        """記錄會修改狀態的呼叫，並回傳對應的使用者。"""
        self._check(method)
        assert kwargs["UserPoolId"] == USER_POOL_ID
        user = self._user(kwargs["Username"])
        self.calls.append((method, user["Username"]))
        return user

    def _check(self, method: str) -> None:
        """拋出預先指定的錯誤。"""
        if method in self.errors:
            code, message = self.errors[method]
            raise ClientError(
                {"Error": {"Code": code, "Message": message}}, method
            )

    def _user(self, username: str) -> dict[str, Any]:
        """回傳使用者；不存在時拋出 ``UserNotFoundException``。"""
        if username not in self.users:
            raise ClientError(
                {
                    "Error": {
                        "Code": "UserNotFoundException",
                        "Message": "User does not exist.",
                    }
                },
                "AdminGetUser",
            )
        return self.users[username]

    def _page(
        self,
        items: list[dict[str, Any]],
        kwargs: dict[str, Any],
        token_name: str,
        key: str,
    ) -> dict[str, Any]:
        """依分頁 token 回傳一頁。"""
        assert kwargs["UserPoolId"] == USER_POOL_ID
        start = int(kwargs.get(token_name, 0))
        response: dict[str, Any] = {key: items[start : start + self.PAGE_SIZE]}
        if start + self.PAGE_SIZE < len(items):
            response[token_name] = str(start + self.PAGE_SIZE)
        return response


@pytest.fixture
def launcher() -> FakeLauncher:
    """回傳記錄啟動請求的 Worker 啟動器。"""
    return FakeLauncher()


@pytest.fixture
def cognito_idp() -> FakeCognitoIdp:
    """回傳有三位使用者的 User Pool：管理員、一般使用者、還沒首次登入的人。"""
    fake = FakeCognitoIdp()
    fake.add_user(USER, "admin@example.com", admin=True)
    fake.add_user(OTHER_USER, "bob@example.com")
    fake.add_user(
        "user-3", "carol@example.com", status="FORCE_CHANGE_PASSWORD"
    )
    return fake


@pytest.fixture
def user_directory(
    cognito_idp: FakeCognitoIdp, budget: EmailBudget
) -> UserDirectory:
    """回傳使用假 Cognito client 的使用者目錄。"""
    return UserDirectory(cognito_idp, USER_POOL_ID, budget=budget)


@pytest.fixture
def request_limiter(usage_table: Any, clock: FakeClock) -> RequestLimiter:
    """回傳使用 moto 資料表的邀請申請計數（上限見 ``REQUEST_LIMITS``）。"""
    return RequestLimiter(
        usage_table, REQUEST_LIMITS, timezone=TAIPEI, clock=clock
    )


@pytest.fixture
def invitation_request_service(
    invitation_repository: InvitationRepository,
    cognito_idp: FakeCognitoIdp,
    request_limiter: RequestLimiter,
    clock: FakeClock,
) -> InvitationRequestService:
    """回傳以假 Cognito client 查詢帳號的邀請申請服務。"""
    return InvitationRequestService(
        invitation_repository,
        CognitoAccounts(cognito_idp, USER_POOL_ID),
        request_limiter,
        clock=clock,
    )


@pytest.fixture
def passkey_directory(cognito_idp: FakeCognitoIdp) -> PasskeyDirectory:
    """回傳使用假 Cognito client 的 Passkey 查詢元件。

    ``USER`` 的 access token 有效，但還沒有註冊 Passkey。
    """
    cognito_idp.passkeys[ACCESS_TOKEN] = 0
    return PasskeyDirectory(cognito_idp)


@pytest.fixture
def origin_verifier() -> OriginVerifier:
    """回傳以 ``ORIGIN_SECRET`` 比對的來源驗證元件。"""
    return OriginVerifier(ORIGIN_SECRET)


@pytest.fixture
def origin_secret(aws_environment: None) -> str:
    """在 moto 的 Secrets Manager 建立來源驗證值，回傳 secret 的 ARN。"""
    client = boto3.client("secretsmanager", region_name=REGION)
    response = client.create_secret(
        Name=ORIGIN_SECRET_NAME, SecretString=ORIGIN_SECRET
    )
    arn: str = response["ARN"]
    return arn


@pytest.fixture
def ssm_client(aws_environment: None) -> Any:
    """回傳 moto 的 SSM client。"""
    return boto3.client("ssm", region_name=REGION)


@pytest.fixture
def bearer_token_store(ssm_client: Any) -> BearerTokenStore:
    """回傳使用 moto SSM 的 Bearer Token 存放區。"""
    return BearerTokenStore(ssm_client, TOKEN_PARAMETER)


@pytest.fixture
def admin_dependencies(
    invitation_service: InvitationService,
    user_directory: UserDirectory,
    usage: UsageRepository,
    bearer_token_store: BearerTokenStore,
) -> AdminDependencies:
    """回傳管理後台的相依元件。"""
    return AdminDependencies(
        invitations=invitation_service,
        users=user_directory,
        usage=usage,
        credentials=bearer_token_store,
    )


@pytest.fixture
def dependencies(
    settings: ServerlessSettings,
    repository: JobRepository,
    usage: UsageRepository,
    admin_dependencies: AdminDependencies,
    archives: ArchiveStore,
    launcher: FakeLauncher,
    passkey_directory: PasskeyDirectory,
    invitation_request_service: InvitationRequestService,
    origin_verifier: OriginVerifier,
    clock: FakeClock,
) -> ApiDependencies:
    """回傳以 moto 與假元件組成的 API 相依元件。"""
    return ApiDependencies(
        settings=settings,
        repository=repository,
        usage=usage,
        admin=admin_dependencies,
        archives=archives,
        launcher=launcher,
        passkeys=passkey_directory,
        invitation_requests=invitation_request_service,
        origin=origin_verifier,
        clock=clock,
    )
