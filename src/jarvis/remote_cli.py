"""`jarvis remote`: set up requests from your iPhone, check them, or switch them off."""

from __future__ import annotations

import ipaddress
import json
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable

from jarvis.config import JarvisConfig
from jarvis.errors import JarvisError
from jarvis.platforms.base import PlatformAdapter
from jarvis.runtime.lifecycle import REMOTE_TOKEN

EXIT_OK, EXIT_ERROR = 0, 1
IFCONFIG = "/sbin/ifconfig"
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def local_addresses(
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[tuple[str, str]]:
    """This Mac's IPv4 addresses: (address, "home network" | "Tailscale/VPN" | "other")."""
    try:
        listing = run([IFCONFIG], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for address in re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", listing, re.MULTILINE):
        ip = ipaddress.ip_address(address)
        if ip.is_loopback or ip.is_link_local:
            continue
        kind = "Tailscale/VPN" if ip in _TAILSCALE else "home network" if ip.is_private else "other"
        found.append((address, kind))
    return found


def _addresses_for(config: JarvisConfig, addresses: list[tuple[str, str]]) -> list[str]:
    host = config.remote.host
    if host not in ("0.0.0.0", "::"):  # noqa: S104 - comparing, not binding
        return [host]
    return [address for address, _ in addresses]


def instructions(config: JarvisConfig, token: str, addresses: list[tuple[str, str]]) -> str:
    port = config.remote.port
    urls = [f"http://{a}:{port}/ask" for a in _addresses_for(config, addresses)]
    kinds = {a: k for a, k in addresses}
    shown = (
        "\n".join(
            f"  {url}   ({kinds.get(url.split('//')[1].split(':')[0], 'configured')})"
            for url in urls
        )
        or f"  http://<this Mac's address>:{port}/ask"
    )
    if config.remote.approvals:
        approval_steps = '''
  4. If Dictionary's "approval" has any value:
       Choose from Menu, with the prompt Dictionary's "text":
         Approve: Get Contents of URL, the address with /approve instead of /ask,
                  POST, the same Authorization header, JSON: "id" = Dictionary's
                  "approval", "answer" = "yes"
         Cancel:  the same with "answer" = "no"
       Get Dictionary Value "text" from that result, then Speak Text
     Otherwise:
       Speak Text (or Show Result): Dictionary's "text"'''
        safety = (
            "When a request needs your OK (sending a message, quitting an app,\n"
            "deleting), the phone shows exactly what will happen with Approve / Cancel.\n"
            "An approval works once, only from the phone that asked, for two minutes."
        )
    else:
        approval_steps = '''
  4. Speak Text (or Show Result): Dictionary's "text"'''
        safety = (
            "Requests from the phone never ask for confirmation: anything that would ask\n"
            "(quitting an app, sending a message, deleting) is refused and left for you\n"
            "at the Mac."
        )
    safety += (
        "\nThe token crosses your Wi-Fi unencrypted, so use a network you trust, or\n"
        "Tailscale (set [remote] host to its 100.x address)."
    )
    return f"""\
Address (use the one your iPhone can reach):
{shown}

Token (keep it private; `jarvis remote setup --new` replaces it):
  {token}

On your iPhone, open Shortcuts and make a shortcut named "Jarvis":
  1. Dictate Text (or Ask for Input, Text): "What should Jarvis do?"
  2. Get Contents of URL: the address above
       Method: POST
       Headers: Authorization = Bearer {token[:6]}… (the whole token)
       Request Body: JSON, with a Text field "text" set to the Dictated Text
  3. Get Dictionary from Input: Contents of URL{approval_steps}
Then say "Hey Siri, Jarvis", or tap the shortcut.

{safety}"""


def setup(
    config: JarvisConfig,
    platform: PlatformAdapter,
    *,
    new: bool,
    addresses: Callable[[], list[tuple[str, str]]] = local_addresses,
) -> int:
    try:
        store = platform.secrets()
        token = store.get(REMOTE_TOKEN)
        if token is None or new:
            token = secrets.token_urlsafe(32)
            store.put(REMOTE_TOKEN, token)
            print("Made a new token and saved it in the Keychain (jarvis.remote-token).\n")
        else:
            print("Using the token already saved in the Keychain.\n")
    except JarvisError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return EXIT_ERROR
    print(instructions(config, token, addresses()))
    if not config.remote.enabled:
        print('\nThen turn it on: [remote] enabled = true in the config, and run '
              "`jarvis service restart`.")  # fmt: skip
    return EXIT_OK


def off(platform: PlatformAdapter) -> int:
    try:
        removed = platform.secrets().delete(REMOTE_TOKEN)
    except JarvisError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return EXIT_ERROR
    print(
        "Deleted the token: the phone can't reach Jarvis any more."
        if removed
        else "No token was saved."
    )
    print("Set [remote] enabled = false too, so the service stops listening.")
    return EXIT_OK


def status(config: JarvisConfig, platform: PlatformAdapter, service_state: str | None) -> int:
    settings = config.remote
    try:
        has_token = platform.secrets().get(REMOTE_TOKEN) is not None
    except JarvisError:
        has_token = False
    print(f"Phone requests: {'on' if settings.enabled else 'off'} ([remote] enabled)")
    print(f"Listen on:      {settings.host}:{settings.port}")
    print(
        f"Token:          {'saved in the Keychain' if has_token else 'none (jarvis remote setup)'}"
    )
    print(f"Service:        {service_state or 'not running'}")
    return EXIT_OK


def self_test(
    config: JarvisConfig,
    platform: PlatformAdapter,
    open_url: Callable[..., object] = urllib.request.urlopen,
) -> int:
    """Send "help" to the running service's endpoint, as the phone would."""
    token = platform.secrets().get(REMOTE_TOKEN)
    if token is None:
        print("No token yet: run `jarvis remote setup`.", file=sys.stderr)
        return EXIT_ERROR
    host = config.remote.host
    target = "127.0.0.1" if host in ("0.0.0.0", "::") else host  # noqa: S104 - comparing
    url = f"http://{target}:{config.remote.port}/ask"
    request = urllib.request.Request(
        url,
        data=json.dumps({"text": "help"}).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with open_url(request, timeout=30) as response:  # type: ignore[attr-defined]
            reply = json.load(response)["text"]
    except urllib.error.HTTPError as exc:
        print(f"The endpoint answered {exc.code}.", file=sys.stderr)
        return EXIT_ERROR
    except (urllib.error.URLError, OSError) as exc:
        print(
            f"Nothing answered at {url}: {getattr(exc, 'reason', exc)}\n"
            "Is [remote] enabled, and is the service running (`jarvis service status`)?",
            file=sys.stderr,
        )
        return EXIT_ERROR
    print(f"OK: {url} answered.\n{reply.splitlines()[0] if reply else ''}")
    return EXIT_OK
