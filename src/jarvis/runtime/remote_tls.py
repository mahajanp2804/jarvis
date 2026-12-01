"""HTTPS for phone requests: a small certificate authority on this Mac, made with ``openssl``.

``jarvis remote cert`` makes two certificates, the way tools like mkcert do:

* a **"Jarvis" certificate authority**, which you AirDrop to the iPhone and
  trust once (Settings > General > About > Certificate Trust Settings), and
* a **server certificate** for this Mac's addresses, signed by it (not a CA,
  server authentication only, valid 825 days, the most iOS accepts).

When this Mac's address changes, a new server certificate is signed by the
same authority, so the iPhone doesn't have to trust anything again. The
private keys never leave this Mac: they live in an owner-only folder next to
the config. Every setting is spelled out in a config file Jarvis writes, and
keys are RSA-2048 with SHA-256 signatures (LibreSSL would otherwise sign with
SHA-1 and write EC keys with explicit curve parameters, both of which strict
TLS rejects), so the machine's own openssl and openssl.cnf can't change them.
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

_CONFIG = """\
[req]
prompt = no
distinguished_name = dn
[dn]
CN = {name}
[ca]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[server]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
extendedKeyUsage = serverAuth
subjectAltName = {names}
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
"""


class CertificateError(JarvisError):
    """The certificate couldn't be made or loaded."""


@dataclass(frozen=True)
class CertificateFiles:
    directory: Path

    @property
    def ca_cert(self) -> Path:  # the authority the iPhone trusts
        return self.directory / "jarvis-ca.pem"

    @property
    def ca_key(self) -> Path:
        return self.directory / "jarvis-ca.key"

    @property
    def cert(self) -> Path:  # server certificate + the authority (the chain Jarvis serves)
        return self.directory / "jarvis-remote.pem"

    @property
    def key(self) -> Path:  # the server certificate's private key, owner-only
        return self.directory / "jarvis-remote.key"

    @property
    def der(self) -> Path:  # the authority, to AirDrop to the iPhone
        return self.directory / "Jarvis.cer"

    def exist(self) -> bool:
        return all(p.is_file() for p in (self.ca_cert, self.cert, self.key))


def default_files() -> CertificateFiles:
    return CertificateFiles(config_dir() / "remote")


def _openssl() -> str:
    """The system's openssl (LibreSSL on macOS) first: it's always there and predictable."""
    system = Path("/usr/bin/openssl")
    return str(system) if system.exists() else shutil.which("openssl") or str(system)


def fingerprint(der: bytes) -> str:
    """SHA-256 as shown by iOS and Keychain Access: "AB:CD:…"."""
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def make_certificate(
    files: CertificateFiles,
    addresses: list[str],
    *,
    new_authority: bool = False,
    openssl: str | None = None,
    run: Runner = subprocess.run,
) -> str:
    """Sign a server certificate for ``addresses`` (making the authority first if there's
    none, or ``new_authority``). Returns the authority's fingerprint."""
    tool = openssl or _openssl()
    if not addresses:
        raise CertificateError("No addresses to put in the certificate.")
    files.directory.mkdir(parents=True, exist_ok=True)
    files.directory.chmod(0o700)  # the keys inside are readable by you only
    names = ",".join(f"IP:{address}" for address in dict.fromkeys(addresses))
    settings = files.directory / "openssl.cnf"
    request = files.directory / "jarvis-remote.csr"
    server = files.directory / "jarvis-remote-only.pem"

    def openssl_run(*args: str) -> None:
        run([tool, *args], check=True, capture_output=True, text=True, timeout=60)

    try:
        if new_authority or not (files.ca_cert.is_file() and files.ca_key.is_file()):
            settings.write_text(_CONFIG.format(name="Jarvis on this Mac", names=names))
            openssl_run(
                "req", "-x509", "-config", str(settings), "-extensions", "ca",
                "-newkey", "rsa:2048", "-nodes",
                "-sha256", "-days", str(DAYS),
                "-keyout", str(files.ca_key), "-out", str(files.ca_cert),
            )  # fmt: skip
            files.ca_key.chmod(0o600)
            openssl_run(
                "x509", "-in", str(files.ca_cert), "-outform", "der", "-out", str(files.der)
            )
        settings.write_text(_CONFIG.format(name="Jarvis server", names=names))
        openssl_run(
            "req", "-new", "-config", str(settings), "-newkey", "rsa:2048", "-nodes", "-sha256",
            "-keyout", str(files.key), "-out", str(request),
        )  # fmt: skip
        files.key.chmod(0o600)
        openssl_run(
            "x509", "-req", "-in", str(request), "-CA", str(files.ca_cert),
            "-CAkey", str(files.ca_key), "-CAcreateserial", "-sha256", "-days", str(DAYS),
            "-extfile", str(settings), "-extensions", "server", "-out", str(server),
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        raise CertificateError(f"Couldn't make the certificate: {detail.strip()[:200]}") from exc
    files.cert.write_text(server.read_text() + files.ca_cert.read_text())  # the chain
    request.unlink(missing_ok=True)
    server.unlink(missing_ok=True)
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
