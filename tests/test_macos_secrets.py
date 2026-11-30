"""The Keychain adapter with a fake `security` (the real Keychain is only read)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from jarvis.errors import ToolExecutionError
from jarvis.platforms.macos_secrets import NOT_FOUND, SECURITY, MacKeychain


class FakeSecurity:
    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs.get("timeout") and "shell" not in kwargs
        stdin = kwargs.get("input")
        self.calls.append((argv, stdin))
        args = argv[1:]
        if args == ["-i"]:  # interactive mode: the command (and the secret) arrive on stdin
            words = stdin.split('"')
            self.items[words[1]] = words[5]
            return subprocess.CompletedProcess(argv, 0, "", "")
        command, svc = args[0], args[2]
        if svc not in self.items:
            return subprocess.CompletedProcess(argv, NOT_FOUND, "", "not found")
        if command == "find-generic-password":
            return subprocess.CompletedProcess(argv, 0, self.items[svc] + "\n", "")
        del self.items[svc]
        return subprocess.CompletedProcess(argv, 0, "", "")


def test_put_get_delete_keeps_the_secret_off_the_command_line() -> None:
    security = FakeSecurity()
    keychain = MacKeychain(security)
    assert keychain.get("remote-token") is None
    keychain.put("remote-token", "abc_DEF-123")
    argv, stdin = security.calls[-1]
    assert argv == [SECURITY, "-i"] and "abc_DEF-123" not in " ".join(argv)
    assert (
        stdin == 'add-generic-password -U -s "jarvis.remote-token" -a "jarvis" -w "abc_DEF-123"\n'
    )
    assert keychain.get("remote-token") == "abc_DEF-123"
    assert keychain.delete("remote-token") is True
    assert keychain.delete("remote-token") is False


def test_names_and_values_are_checked() -> None:
    keychain = MacKeychain(FakeSecurity())
    with pytest.raises(ValueError, match="not a secret name"):
        keychain.get("../evil")
    with pytest.raises(ValueError, match="may only contain"):
        keychain.put("token", 'x" -w "y')


def test_a_locked_keychain_is_explained() -> None:
    def locked(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 36, "", "User interaction is not allowed.")

    with pytest.raises(ToolExecutionError, match=r"Couldn't read “jarvis\.token”") as info:
        MacKeychain(locked).get("token")
    assert info.value.hint and "Unlock" in info.value.hint


@pytest.mark.skipif(
    sys.platform != "darwin" or not Path(SECURITY).exists(), reason="needs macOS Keychain"
)
def test_reading_a_missing_secret_from_the_real_keychain() -> None:
    """Read-only: looks for a name that's never written."""
    assert MacKeychain().get("test-never-set") is None
