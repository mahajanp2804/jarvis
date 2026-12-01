"""HTTPS for phone requests, with a real certificate from openssl (all on 127.0.0.1)."""

from __future__ import annotations

import json
import shutil
import ssl
import stat
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from jarvis.runtime.remote import RemoteServer
from jarvis.runtime.remote_tls import (
    CertificateError,
    CertificateFiles,
    fingerprint,
    make_certificate,
    server_context,
)

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")


def test_fingerprint_format() -> None:
    assert fingerprint(b"jarvis").count(":") == 31 and fingerprint(b"jarvis").isupper()


def test_https_with_a_certificate_for_this_address(tmp_path: Path) -> None:
    files = CertificateFiles(tmp_path / "remote")
    printed = make_certificate(files, ["127.0.0.1", "192.168.1.20"])
    assert printed == fingerprint(files.der.read_bytes())
    assert stat.S_IMODE(files.key.stat().st_mode) == 0o600
    assert stat.S_IMODE(files.ca_key.stat().st_mode) == 0o600
    assert stat.S_IMODE(files.directory.stat().st_mode) == 0o700

    server = RemoteServer(
        "127.0.0.1", 0, lambda: "tok-1", lambda text, client: (200, {"text": f"Did: {text}"}),
        tls=server_context(files),
    )  # fmt: skip
    server.start()
    try:
        port = server.address[1]
        request = urllib.request.Request(
            f"https://127.0.0.1:{port}/ask",
            data=json.dumps({"text": "help"}).encode(),
            headers={"Authorization": "Bearer tok-1", "Content-Type": "application/json"},
        )
        trusting = ssl.create_default_context(cafile=str(files.ca_cert))
        trusting.verify_flags |= ssl.VERIFY_X509_STRICT  # as strict as newer Pythons
        with urllib.request.urlopen(request, timeout=10, context=trusting) as response:  # noqa: S310
            assert json.load(response) == {"text": "Did: help"}
        with pytest.raises(urllib.error.URLError, match="CERTIFICATE_VERIFY_FAILED"):
            urllib.request.urlopen(request, timeout=10, context=ssl.create_default_context())  # noqa: S310
    finally:
        server.stop()


def test_missing_or_broken_certificates_are_explained(tmp_path: Path) -> None:
    files = CertificateFiles(tmp_path / "remote")
    with pytest.raises(CertificateError, match="no certificate") as info:
        server_context(files)
    assert info.value.hint and "jarvis remote cert" in info.value.hint
    files.directory.mkdir()
    files.ca_cert.write_text("not a certificate")
    files.cert.write_text("not a certificate")
    files.key.write_text("not a key")
    with pytest.raises(CertificateError, match="can't be used"):
        server_context(files)
    with pytest.raises(CertificateError, match="No addresses"):
        make_certificate(files, [])


def test_cert_command_keeps_the_authority_the_phone_trusts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from jarvis import remote_cli
    from jarvis.config import JarvisConfig

    files = CertificateFiles(tmp_path / "remote")
    addresses = [("192.168.1.20", "home network")]
    assert remote_cli.cert(JarvisConfig(), new=False, files=files, addresses=lambda: addresses) == 0
    out = capsys.readouterr().out
    first = fingerprint(files.der.read_bytes())
    assert "Signed a server certificate for 127.0.0.1, 192.168.1.20" in out and first in out
    assert "Certificate Trust Settings" in out and "[remote] https = true" in out
    server_cert = files.cert.read_text()
    moved = [("10.0.0.7", "home network")]  # another Wi-Fi network
    remote_cli.cert(JarvisConfig(), new=False, files=files, addresses=lambda: moved)
    out = capsys.readouterr().out
    assert fingerprint(files.der.read_bytes()) == first  # same authority: nothing to redo
    assert files.cert.read_text() != server_cert and "nothing to do on the phone" in out
    remote_cli.cert(JarvisConfig(), new=True, files=files, addresses=lambda: moved)
    assert fingerprint(files.der.read_bytes()) != first  # a new authority


def test_self_test_over_https(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import socket

    from jarvis import remote_cli
    from jarvis.config import JarvisConfig
    from tests.fakes import FakePlatform

    files = CertificateFiles(tmp_path / "remote")
    make_certificate(files, ["127.0.0.1"])
    platform = FakePlatform()
    platform.keychain.put("remote-token", "tok-https-1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    server = RemoteServer(
        "127.0.0.1", port, lambda: "tok-https-1",
        lambda text, client: (200, {"text": "Jarvis can help with: help"}),
        tls=server_context(files),
    )  # fmt: skip
    server.start()
    try:
        config = JarvisConfig.model_validate(
            {"remote": {"host": "127.0.0.1", "port": port, "https": True}}
        )
        assert remote_cli.self_test(config, platform, files=files) == 0
        assert f"OK: https://127.0.0.1:{port}/ask answered." in capsys.readouterr().out
    finally:
        server.stop()
