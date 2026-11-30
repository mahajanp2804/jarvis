"""Shared fixtures: build a runtime on the in-memory fake platform."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from jarvis.bootstrap import Runtime, build_runtime
from jarvis.config import JarvisConfig
from tests.fakes import FakeLLM, FakePlatform, ScriptedConfirmer


@pytest.fixture(autouse=True)
def private_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Tests never read or write the real memory database."""
    path = tmp_path / "memory" / "memory.sqlite3"
    monkeypatch.setattr("jarvis.config.default_memory_path", lambda: path)
    return path


@pytest.fixture(autouse=True)
def private_timers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Tests never read or write the real timers database."""
    path = tmp_path / "timers" / "timers.sqlite3"
    monkeypatch.setattr("jarvis.config.default_timers_path", lambda: path)
    # ...and never message a real running service about them.
    monkeypatch.setattr("jarvis.timers.notify._service_socket", lambda: tmp_path / "no.sock")
    return path


@pytest.fixture
def fake_platform() -> FakePlatform:
    return FakePlatform()


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def make_runtime(
    tmp_path: Path, fake_platform: FakePlatform, fake_llm: FakeLLM
) -> Iterator[Callable[..., tuple[Runtime, ScriptedConfirmer]]]:
    """Factory: build a runtime on the fake platform with logs in tmp_path."""
    runtimes: list[Runtime] = []

    def factory(
        *,
        confirm: bool = True,
        dry_run: bool = False,
        policy: dict[str, object] | None = None,
        applications: dict[str, object] | None = None,
        ai: dict[str, object] | None = None,
        files: dict[str, object] | None = None,
        terminal: dict[str, object] | None = None,
        memory: dict[str, object] | None = None,
        shortcuts: dict[str, object] | None = None,
        weather: dict[str, object] | None = None,
        n8n: dict[str, object] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[Runtime, ScriptedConfirmer]:
        config = JarvisConfig.model_validate(
            {
                "general": {"dry_run": dry_run, "log_dir": str(tmp_path / "logs")},
                "applications": {
                    "launch_timeout_seconds": 0.3,
                    "quit_timeout_seconds": 0.3,
                    **(applications or {}),
                },
                "policy": policy or {},
                "ai": {"idle_unload_seconds": 0, **(ai or {})},
                "agent": {"retry_backoff_seconds": 0.0},
                "files": files or {},
                "terminal": terminal or {},
                "memory": memory or {},
                "shortcuts": shortcuts or {},
                "weather": weather or {},
                "n8n": n8n or {},
            }
        )
        confirmer = ScriptedConfirmer(confirm)
        runtime = build_runtime(
            config,
            fake_platform,
            confirmer,
            cancel_event=cancel_event,
            poll_interval=0.01,
            backend=fake_llm,
        )
        runtimes.append(runtime)
        return runtime, confirmer

    yield factory
    for runtime in runtimes:
        runtime.close()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway home folder (HOME is redirected) with the usual top-level folders."""
    path = tmp_path / "home"
    for name in ("Desktop", "Documents", "Downloads", "Library", "Pictures"):
        (path / name).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(path))
    return path.resolve()


STUB_PROGRAMS = [
    "git", "npm", "yarn", "npx", "node", "pytest", "make", "cargo", "go", "streamlit", "pip",
    "rm", "curl", "bash", "sudo", "ls", "osascript", "launchctl", "perl",
]  # fmt: skip


@pytest.fixture
def fake_bin(tmp_path: Path) -> Path:
    """A private PATH: stub executables, plus python3 linked to this interpreter."""
    import sys

    path = tmp_path / "bin"
    path.mkdir()
    for name in STUB_PROGRAMS:
        stub = path / name
        stub.write_text("#!/bin/sh\necho stub\n")
        stub.chmod(0o755)
    (path / "python3").symlink_to(sys.executable)
    return path
