"""SAM 範本（template.yaml）的測試：cfn-lint 抓不到、部署時才出錯的設定。"""

from pathlib import Path
from typing import Any

import pytest
import yaml

TEMPLATE = Path(__file__).resolve().parents[1] / "template.yaml"
"""repository 中的 SAM 範本。"""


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


@pytest.fixture(scope="module")
def resources() -> dict[str, Any]:
    """範本中的所有資源。"""
    template = yaml.load(
        TEMPLATE.read_text("utf-8"), Loader=CloudFormationLoader
    )
    found: dict[str, Any] = template["Resources"]
    return found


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
