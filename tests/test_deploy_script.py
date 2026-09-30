"""部署腳本 ``scripts/deploy.sh`` 的測試：以假的 sam、uv、aws 執行。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
"""repository 的根目錄。"""

OUTPUTS = {
    "WebBucketName": "xmd-web-bucket",
    "DistributionId": "E2EXAMPLE",
    "AuthDomain": "https://xmd-test.auth.ap-northeast-1.amazoncognito.com",
    "UserPoolClientId": "testclientid123",
    "WebUrl": "https://d111111abcdef8.cloudfront.net",
}
"""假的 CloudFormation stack 輸出值。"""

VERSION = "9.8.7"
"""假的 ``uv version --short --offline`` 回傳的版本。"""

FAKE_AWS = """\
#!{python}
import json, os, sys

args = sys.argv[1:]
with open(os.environ["FAKE_AWS_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["cloudformation", "describe-stacks"]:
    query = args[args.index("--query") + 1]
    print(json.loads(os.environ["FAKE_OUTPUTS"])[query.split("'")[1]])
"""
"""假的 aws：把每次的參數記錄成一行 JSON，並回傳 stack 輸出值。"""

FAKE_UV = """\
#!{python}
import sys

if sys.argv[1:] == ["version", "--short", "--offline"]:
    print("{version}")
else:
    sys.exit(f"未預期的 uv 參數：{{sys.argv[1:]}}")
"""
"""假的 uv：只支援讀取版本。"""


def _write_executable(path: Path, content: str) -> None:
    """建立可執行的檔案。"""
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _run_deploy(tmp_path: Path) -> list[list[str]]:
    """在暫存目錄執行部署腳本，回傳每次呼叫 aws 的參數。"""
    project = tmp_path / "project"
    (project / "scripts").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "deploy.sh", project / "scripts")
    web = project / "web"
    (web / "vendor").mkdir(parents=True)
    for name in ("index.html", "app.js", "config.example.json"):
        (web / name).write_text("", encoding="utf-8")
    (web / "vendor" / "leokit.css").write_text("", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_executable(bin_dir / "sam", "#!/bin/sh\nexit 0\n")
    _write_executable(
        bin_dir / "uv", FAKE_UV.format(python=sys.executable, version=VERSION)
    )
    _write_executable(bin_dir / "aws", FAKE_AWS.format(python=sys.executable))
    log = tmp_path / "aws.log"

    subprocess.run(
        ["bash", str(project / "scripts" / "deploy.sh")],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_AWS_LOG": str(log),
            "FAKE_OUTPUTS": json.dumps(OUTPUTS),
        },
    )
    return [
        json.loads(line)
        for line in log.read_text(encoding="utf-8").splitlines()
    ]


def _option(args: list[str], name: str) -> str:
    """回傳參數中 ``name`` 後面的值。"""
    return args[args.index(name) + 1]


@pytest.fixture
def aws_calls(tmp_path: Path) -> list[list[str]]:
    """執行部署腳本後，每次呼叫 aws 的參數。"""
    if shutil.which("bash") is None:
        pytest.skip("需要 bash")
    return _run_deploy(tmp_path)


def test_web_files_are_uploaded_with_no_cache(
    aws_calls: list[list[str]],
) -> None:
    uploads = [call for call in aws_calls if call[0] == "s3"]
    bucket = f"s3://{OUTPUTS['WebBucketName']}/"

    # 先上傳全部檔案（sync 會略過沒有變更的檔案），再刪除已經不存在的檔案。
    assert [call[:4] for call in uploads] == [
        ["s3", "cp", "web/", bucket],
        ["s3", "sync", "web/", bucket],
    ]
    copy, sync = uploads
    assert "--recursive" in copy
    assert "--delete" in sync
    for call in uploads:
        # 瀏覽器每次載入都確認有沒有新版，避免混用新舊檔案。
        assert _option(call, "--cache-control") == "no-cache"
        assert _option(call, "--exclude") == "config.example.json"


def test_cloudfront_cache_is_invalidated_after_upload(
    aws_calls: list[list[str]],
) -> None:
    commands = [call[:2] for call in aws_calls]
    invalidation = commands.index(["cloudfront", "create-invalidation"])

    assert commands.index(["s3", "sync"]) < invalidation
    call = aws_calls[invalidation]
    assert _option(call, "--distribution-id") == OUTPUTS["DistributionId"]
    assert _option(call, "--paths") == "/*"


def test_web_config_is_written_before_upload(tmp_path: Path) -> None:
    if shutil.which("bash") is None:
        pytest.skip("需要 bash")

    _run_deploy(tmp_path)

    config = json.loads(
        (tmp_path / "project" / "web" / "config.json").read_text("utf-8")
    )
    assert config == {
        "authDomain": OUTPUTS["AuthDomain"],
        "clientId": OUTPUTS["UserPoolClientId"],
        "version": VERSION,
    }
