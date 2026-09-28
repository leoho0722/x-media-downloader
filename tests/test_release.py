"""發布版本時各處版本號一致的測試。"""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
"""repository 的根目錄。"""


def _project_version() -> str:
    """回傳 ``pyproject.toml`` 的版本號。"""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    version: str = project["project"]["version"]
    return version


def test_lockfile_matches_project_version() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    [package] = [
        package
        for package in lock["package"]
        if package["name"] == "x-media-downloader"
    ]

    assert package["version"] == _project_version()


def test_web_config_example_matches_project_version() -> None:
    config = json.loads(
        (ROOT / "web" / "config.example.json").read_text("utf-8")
    )

    assert config["version"] == _project_version()


def test_changelog_starts_with_project_version() -> None:
    changelog = (ROOT / "docs" / "change-logs" / "CHANGELOG.md").read_text(
        "utf-8"
    )
    versions = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)

    assert versions[0] == _project_version()
    # 每個版本都有對應的 Release 頁面連結。
    for version in versions:
        assert (
            f"[{version}]: https://github.com/leoho0722/x-media-downloader"
            f"/releases/tag/release-v{version}"
        ) in changelog


def test_release_notes_exist_for_each_version() -> None:
    changelog = (ROOT / "docs" / "change-logs" / "CHANGELOG.md").read_text(
        "utf-8"
    )
    versions = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)
    notes = ROOT / "docs" / "release-notes"

    assert {path.name for path in notes.glob("release-v*.md")} == {
        f"release-v{version}.md" for version in versions
    }
