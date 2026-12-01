"""`jarvis remote`: tokens in the (fake) Keychain, instructions, and a self-test."""

from __future__ import annotations

import socket
import subprocess
from typing import Any

import pytest

from jarvis import remote_cli
from jarvis.config import JarvisConfig
from jarvis.runtime.remote import RemoteServer
from tests.fakes import FakePlatform

IFCONFIG = """\
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.1.20 netmask 0xffffff00 broadcast 192.168.1.255
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.101.102.103 --> 100.101.102.103 netmask 0xffffffff
en5: flags=8863<UP> mtu 1500
\tinet 169.254.10.10 netmask 0xffff0000
"""


def test_local_addresses() -> None:
    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, IFCONFIG, "")

    assert remote_cli.local_addresses(run) == [
        ("192.168.1.20", "home network"),
        ("100.101.102.103", "Tailscale/VPN"),
    ]


ADDRESSES = [("192.168.1.20", "home network"), ("100.101.102.103", "Tailscale/VPN")]


def test_setup_makes_a_token_once(capsys: pytest.CaptureFixture[str]) -> None:
    platform = FakePlatform()
    assert remote_cli.setup(JarvisConfig(), platform, new=False, addresses=lambda: ADDRESSES) == 0
    token = platform.keychain.values["remote-token"]
    out = capsys.readouterr().out
    assert len(token) >= 40 and token in out
    assert "http://192.168.1.20:8765/ask   (home network)" in out
    assert "http://100.101.102.103:8765/ask   (Tailscale/VPN)" in out
    assert "[remote] enabled = true" in out and "Approve / Cancel" in out
    assert "/approve instead of /ask" in out and '"answer" = "yes"' in out
    remote_cli.setup(JarvisConfig(), platform, new=False, addresses=lambda: ADDRESSES)
    assert platform.keychain.values["remote-token"] == token  # kept
    remote_cli.setup(JarvisConfig(), platform, new=True, addresses=lambda: ADDRESSES)
    assert platform.keychain.values["remote-token"] != token  # replaced


def test_a_fixed_host_is_the_only_address(capsys: pytest.CaptureFixture[str]) -> None:
    config = JarvisConfig.model_validate(
        {"remote": {"enabled": True, "host": "100.101.102.103", "port": 9000}}
    )
    remote_cli.setup(config, FakePlatform(), new=False, addresses=lambda: ADDRESSES)
    out = capsys.readouterr().out
    assert "http://100.101.102.103:9000/ask" in out and "192.168.1.20" not in out
    assert "[remote] enabled = true" not in out  # already on


def test_without_approvals_the_shortcut_is_simpler(capsys: pytest.CaptureFixture[str]) -> None:
    config = JarvisConfig.model_validate({"remote": {"approvals": False}})
    remote_cli.setup(config, FakePlatform(), new=False, addresses=lambda: ADDRESSES)
    out = capsys.readouterr().out
    assert "/approve" not in out and "never ask for confirmation" in out


def test_off_and_status(capsys: pytest.CaptureFixture[str]) -> None:
    platform = FakePlatform()
    platform.keychain.put("remote-token", "x" * 43)
    remote_cli.status(JarvisConfig(), platform, None)
    out = capsys.readouterr().out
    assert "Phone requests: off" in out and "saved in the Keychain" in out
    assert "Service:        not running" in out
    assert remote_cli.off(platform) == 0 and platform.keychain.values == {}
    assert "can't reach Jarvis any more" in capsys.readouterr().out


def test_self_test_talks_to_the_endpoint(capsys: pytest.CaptureFixture[str]) -> None:
    platform = FakePlatform()
    assert remote_cli.self_test(JarvisConfig(), platform) == 1  # no token yet
    platform.keychain.put("remote-token", "tok-" + "y" * 40)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    server = RemoteServer(
        "127.0.0.1", port, lambda: platform.keychain.get("remote-token"),
        lambda text, client: (200, {"text": f"Jarvis can help with: {text}"}),
    )  # fmt: skip
    server.start()
    try:
        config = JarvisConfig.model_validate({"remote": {"host": "127.0.0.1", "port": port}})
        assert remote_cli.self_test(config, platform) == 0
        assert "answered.\nJarvis can help with: help" in capsys.readouterr().out
    finally:
        server.stop()
    assert remote_cli.self_test(config, platform) == 1  # nothing listening now
