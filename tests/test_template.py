"""CloudFormation 範本的測試：cfn-lint 抓不到、部署時才出錯的設定。"""

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
"""repository 的根目錄。"""

TEMPLATE = ROOT / "template.yaml"
"""repository 中的 SAM 範本。"""

BOOTSTRAP_TEMPLATE = ROOT / "deploy" / "cd-bootstrap.yaml"
"""GitHub Actions CD 的 AWS 資源範本。"""

PSEUDO_PARAMETERS = {
    "AWS::AccountId": "232756931323",
    "AWS::Partition": "aws",
    "AWS::Region": "ap-northeast-1",
}
"""計算 ``Sub`` 時使用的 CloudFormation 虛擬參數。"""

DEPLOY_SUBJECT = (
    "repo:leoho0722@73574800/x-media-downloader@1390037948"
    ":environment:production"
)
"""
這個 repository 在 production Environment 執行的 job，其 OIDC token 的 sub。

repository 在 2026-07-15 之後建立，GitHub 使用 immutable 格式：owner 與
repository 名稱後面以「@」接上數字 ID。
"""


class CloudFormationLoader(yaml.SafeLoader):
    """可以讀取 CloudFormation 簡寫函式（``!Sub``、``!If`` 等）的 loader。"""


def _intrinsic(
    loader: yaml.SafeLoader, suffix: str, node: yaml.Node
) -> dict[str, Any]:
    """把 ``!Func 值`` 轉成 ``{"Func": 值}``。"""
    value: Any
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    elif isinstance(node, yaml.MappingNode):
        value = loader.construct_mapping(node, deep=True)
    else:
        raise TypeError(f"不支援的 YAML 節點：{node!r}")
    return {suffix: value}


CloudFormationLoader.add_multi_constructor("!", _intrinsic)


def _load(path: Path) -> dict[str, Any]:
    """讀取 CloudFormation 範本。"""
    template: dict[str, Any] = yaml.load(
        path.read_text("utf-8"), Loader=CloudFormationLoader
    )
    return template


def _render(value: Any, parameters: dict[str, str]) -> Any:
    """以參數值計算 ``Ref``、``Sub``、``Select`` 與 ``Split``。"""
    if not isinstance(value, dict):
        return value
    [(function, argument)] = value.items()
    match function:
        case "Ref":
            return parameters[argument]
        case "Select":
            index, items = argument
            return _render(items, parameters)[index]
        case "Split":
            delimiter, text = argument
            return _render(text, parameters).split(delimiter)
        case "Sub":
            text, variables = (
                argument if isinstance(argument, list) else (argument, {})
            )
            names = parameters | {
                name: _render(item, parameters)
                for name, item in variables.items()
            }
            for name, item in names.items():
                text = text.replace(f"${{{name}}}", item)
            return text
    raise ValueError(f"不支援的函式：{function}")


@pytest.fixture(scope="module")
def resources() -> dict[str, Any]:
    """SAM 範本中的所有資源。"""
    found: dict[str, Any] = _load(TEMPLATE)["Resources"]
    return found


@pytest.fixture(scope="module")
def bootstrap() -> dict[str, Any]:
    """GitHub Actions CD 的 AWS 資源範本。"""
    return _load(BOOTSTRAP_TEMPLATE)


def test_user_pool_leaves_passkey_relying_party_to_prefix_domain(
    resources: dict[str, Any],
) -> None:
    properties = resources["UserPool"]["Properties"]

    # 前綴網域要等 UserPoolDomain 建立後才存在，建立 User Pool 時指定會被
    # Cognito 拒絕；不指定時預設就是前綴網域。
    assert "WebAuthnRelyingPartyID" not in properties
    assert properties["UserPoolTier"] == "ESSENTIALS"
    assert properties["Policies"]["SignInPolicy"][
        "AllowedFirstAuthFactors"
    ] == ["PASSWORD", "WEB_AUTHN"]


def test_passkey_sign_in_uses_managed_login(
    resources: dict[str, Any],
) -> None:
    domain = resources["UserPoolDomain"]["Properties"]
    client = resources["UserPoolClient"]["Properties"]

    assert domain["ManagedLoginVersion"] == 2
    assert "ALLOW_USER_AUTH" in client["ExplicitAuthFlows"]


def test_deploy_role_trusts_immutable_subject(
    bootstrap: dict[str, Any],
) -> None:
    parameters = {
        name: spec["Default"] for name, spec in bootstrap["Parameters"].items()
    }
    role = bootstrap["Resources"]["GitHubDeployRole"]["Properties"]
    [statement] = role["AssumeRolePolicyDocument"]["Statement"]
    condition = statement["Condition"]["StringEquals"]

    # GitHub 以 immutable 格式簽發 sub；只有名稱的舊格式會被 STS 拒絕
    # （Not authorized to perform sts:AssumeRoleWithWebIdentity）。
    subject = _render(
        condition["token.actions.githubusercontent.com:sub"], parameters
    )
    assert subject == DEPLOY_SUBJECT
    assert condition["token.actions.githubusercontent.com:aud"] == (
        "sts.amazonaws.com"
    )
    output = bootstrap["Outputs"]["DeployRoleSubject"]["Value"]
    assert _render(output, parameters) == subject


def test_both_cd_roles_can_expand_sam_transform(
    bootstrap: dict[str, Any],
) -> None:
    transform = _load(TEMPLATE)["Transform"]
    parameters = PSEUDO_PARAMETERS | {
        name: spec["Default"] for name, spec in bootstrap["Parameters"].items()
    }

    # 以 CloudFormation 執行角色部署時，SAM transform 也以該角色展開；
    # 缺少這個權限時建立 change set 會失敗。
    for role in ("GitHubDeployRole", "CloudFormationExecutionRole"):
        properties = bootstrap["Resources"][role]["Properties"]
        allowed = {
            _render(statement["Resource"], parameters)
            for policy in properties["Policies"]
            for statement in policy["PolicyDocument"]["Statement"]
            if statement["Action"] == "cloudformation:CreateChangeSet"
        }
        assert (
            "arn:aws:cloudformation:ap-northeast-1:aws:transform/"
            f"{transform.removeprefix('AWS::')}"
        ) in allowed, role


def test_passkey_route_requires_login(resources: dict[str, Any]) -> None:
    events = resources["ApiFunction"]["Properties"]["Events"]
    [event] = [
        event["Properties"]
        for event in events.values()
        if event["Properties"]["Path"] == "/api/passkeys"
    ]
    auth = resources["DownloaderApi"]["Properties"]["Auth"]

    assert event["Method"] == "get"
    # 沒有自己的 Auth 設定，套用 API 預設的 Cognito authorizer。
    assert "Auth" not in event
    assert auth["DefaultAuthorizer"] == "CognitoAuthorizer"


def test_only_invitation_requests_skip_login(
    resources: dict[str, Any],
) -> None:
    events = resources["ApiFunction"]["Properties"]["Events"]
    public = {
        (event["Properties"]["Path"], event["Properties"]["Method"])
        for event in events.values()
        if "Auth" in event["Properties"]
    }

    assert public == {("/api/invitation-requests", "post")}
    [event] = [
        event["Properties"]
        for event in events.values()
        if event["Properties"]["Path"] == "/api/invitation-requests"
    ]
    assert event["Auth"] == {"Authorizer": "NONE"}


def test_invitation_request_limits_reach_api_function(
    resources: dict[str, Any],
) -> None:
    variables = resources["ApiFunction"]["Properties"]["Environment"][
        "Variables"
    ]

    assert variables["XMD_INVITATION_REQUESTS_PER_IP_PER_HOUR"] == {
        "Ref": "InvitationRequestsPerIpPerHour"
    }
    assert variables["XMD_INVITATION_REQUEST_DAILY_LIMIT"] == {
        "Ref": "InvitationRequestDailyLimit"
    }
