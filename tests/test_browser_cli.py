"""`jarvis browser login` with a fake launcher (no browser opens)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from jarvis import browser_cli
from jarvis.config import JarvisConfig


class Launcher:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> None:
        assert kwargs.get("start_new_session") is True  # not tied to this terminal
        self.commands.append(command)


def config_with(executable: Path) -> JarvisConfig:
    return JarvisConfig.model_validate({"browser": {"executable": str(executable)}})


def test_opens_jarvis_profile_in_a_separate_plain_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    launch = Launcher()
    profile = tmp_path / "browser-profile"
    app = tmp_path / "Google Chrome.app"
    assert browser_cli.login(config_with(app), None, profile=profile, launch=launch) == 0
    assert launch.commands == [[
        "/usr/bin/open", "-n", "-a", str(app), "--args", f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check", "https://accounts.google.com/",
    ]]  # fmt: skip
    assert "--remote-debugging" not in " ".join(launch.commands[0])  # no automation attached
    out = capsys.readouterr().out
    assert "Sign in to the sites you want Jarvis to use" in out and "isn't touched" in out
    assert profile.is_dir()


def test_a_site_and_a_plain_executable(tmp_path: Path) -> None:
    launch = Launcher()
    brave = tmp_path / "Brave Browser"
    browser_cli.login(config_with(brave), "github.com", profile=tmp_path / "p", launch=launch)
    assert launch.commands[0][0] == str(brave)
    assert launch.commands[0][-1] == "https://github.com"


def test_refuses_while_jarvis_browser_is_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = tmp_path / "browser-profile"
    profile.mkdir()
    (profile / "SingletonLock").symlink_to("host-123")  # how Chrome marks a profile in use
    launch = Launcher()
    assert (
        browser_cli.login(
            config_with(tmp_path / "Chrome.app"), None, profile=profile, launch=launch
        )
        == 1
    )
    assert launch.commands == [] and "close that window" in capsys.readouterr().err.lower()


@pytest.mark.parametrize(
    "site", ["file:///etc/passwd", "javascript:alert(1)", "mailto:a@b.co", "https://"]
)
def test_only_websites(tmp_path: Path, site: str) -> None:
    launch = Launcher()
    assert (
        browser_cli.login(
            config_with(tmp_path / "C.app"), site, profile=tmp_path / "p", launch=launch
        )
        == 1
    )
    assert launch.commands == []


def test_host_and_port_are_fine() -> None:
    assert browser_cli.sign_in_url("localhost:3000") == "https://localhost:3000"
