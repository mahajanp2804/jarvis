"""Secrets in the macOS login Keychain, through ``/usr/bin/security``.

Each secret is a generic password with service ``jarvis.<name>`` and account
``jarvis``, so it shows up in Keychain Access under that name and can be
removed there too. The value is sent to ``security`` on stdin (its
interactive mode), never as a command-line argument that other processes
could see. Secrets are never logged.
"""

from __future__ import annotations

import re
import subprocess

from jarvis.errors import ToolExecutionError
from jarvis.platforms.applescript import Runner
from jarvis.platforms.base import SecretStore

SECURITY = "/usr/bin/security"
ACCOUNT = "jarvis"
NOT_FOUND = 44  # errSecItemNotFound
_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,40}$")
_VALUE = re.compile(r"^[A-Za-z0-9_\-.~+/=:]{1,512}$")  # tokens; nothing that needs quoting


def service(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"not a secret name: {name!r}")
    return f"jarvis.{name}"


class MacKeychain(SecretStore):
    def __init__(self, runner: Runner = subprocess.run, binary: str = SECURITY) -> None:
        self._run = runner
        self._binary = binary

    def _call(
        self, args: list[str], what: str, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(
                [self._binary, *args], input=stdin, capture_output=True, text=True, timeout=15
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ToolExecutionError(f"Couldn't {what} in the Keychain: {exc}") from exc

    def get(self, name: str) -> str | None:
        proc = self._call(
            ["find-generic-password", "-s", service(name), "-a", ACCOUNT, "-w"], "read a secret"
        )
        if proc.returncode == NOT_FOUND:
            return None
        if proc.returncode != 0:
            raise ToolExecutionError(
                f"Couldn't read “{service(name)}” from the Keychain.",
                hint="Unlock the login keychain, or allow access when macOS asks.",
            )
        return proc.stdout.rstrip("\n") or None

    def put(self, name: str, value: str) -> None:
        if not _VALUE.match(value):
            raise ValueError("secrets may only contain letters, digits and - _ . ~ + / = :")
        command = f'add-generic-password -U -s "{service(name)}" -a "{ACCOUNT}" -w "{value}"\n'
        proc = self._call(["-i"], "save a secret", stdin=command)
        if proc.returncode != 0 or "error" in (proc.stderr or "").lower():
            raise ToolExecutionError(
                f"Couldn't save “{service(name)}” in the Keychain.",
                hint="Unlock the login keychain and try again.",
            )

    def delete(self, name: str) -> bool:
        proc = self._call(
            ["delete-generic-password", "-s", service(name), "-a", ACCOUNT], "delete a secret"
        )
        if proc.returncode == NOT_FOUND:
            return False
        if proc.returncode != 0:
            raise ToolExecutionError(f"Couldn't delete “{service(name)}” from the Keychain.")
        return True
