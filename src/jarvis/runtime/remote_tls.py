"""HTTPS for phone requests: a certificate for this Mac, made with ``openssl``.

``jarvis remote cert`` makes a self-signed certificate naming this Mac's
addresses (valid 825 days, the most iOS accepts), and a copy to AirDrop to
the iPhone, which trusts it once (Settings > General > About > Certificate
Trust Settings). The Shortcut then talks HTTPS, so the token no longer
crosses the network in the clear. The private key never leaves this Mac: it
lives in an owner-only folder next to the config.
"""

from __future__ import annotations

import hashlib
import shutil
import ssl
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from jarvis.errors import JarvisError
from jarvis.paths import config_dir

DAYS = 825  # iOS rejects TLS certificates valid for longer

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class CertificateError(JarvisError):
    """The certificate couldn't be made or loaded."""


@dataclass(frozen=True)
class CertificateFiles:
    directory: Path

    @property
    def cert(self) -> Path:  # PEM, served by Jarvis
        return self.directory / "jarvis-remote.pem"

    @property
    def key(self) -> Path:  # PEM private key, owner-only
        return self.directory / "jarvis-remote.key"

    @property
    def der(self) -> Path:  # the copy to AirDrop to the iPhone
        return self.directory / "Jarvis.cer"

    def exist(self) -> bool:
        return self.cert.is_file() and self.key.is_file()


def default_files() -> CertificateFiles:
    return CertificateFiles(config_dir() / "remote")


def fingerprint(der: bytes) -> str:
    """SHA-256 as shown by iOS and Keychain Access: "AB:CD:…"."""
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def make_certificate(
    files: CertificateFiles,
    addresses: list[str],
    *,
    openssl: str | None = None,
    run: Runner = subprocess.run,
) -> str:
    """Make the key and certificate for ``addresses``; returns the fingerprint."""
    tool = openssl or shutil.which("openssl") or "/usr/bin/openssl"
    if not addresses:
        raise CertificateError("No addresses to put in the certificate.")
    files.directory.mkdir(parents=True, exist_ok=True)
    files.directory.chmod(0o700)  # the key inside is readable by you only
    names = ",".join(f"IP:{address}" for address in dict.fromkeys(addresses))
    command = [
        tool, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-nodes", "-days", str(DAYS), "-subj", "/CN=Jarvis on this Mac",
        "-keyout", str(files.key), "-out", str(files.cert),
        "-addext", f"subjectAltName={names}",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
        "-addext", "extendedKeyUsage=serverAuth",
    ]  # fmt: skip
    try:
        run(command, check=True, capture_output=True, text=True, timeout=60)
        files.key.chmod(0o600)
        run(
            [tool, "x509", "-in", str(files.cert), "-outform", "der", "-out", str(files.der)],
            check=True, capture_output=True, text=True, timeout=30,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        raise CertificateError(f"Couldn't make the certificate: {detail.strip()[:200]}") from exc
    return fingerprint(files.der.read_bytes())


def server_context(files: CertificateFiles) -> ssl.SSLContext:
    if not files.exist():
        raise CertificateError(
            "There's no certificate for HTTPS.", hint="Make one with `jarvis remote cert`."
        )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(files.cert, files.key)
    except (OSError, ssl.SSLError) as exc:
        raise CertificateError(
            f"The HTTPS certificate can't be used: {exc}",
            hint="Make a new one with `jarvis remote cert`.",
        ) from exc
    return context
