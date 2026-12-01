"""`jarvis browser login`: sign in to sites once, in the browser profile Jarvis uses.

Jarvis's browser tools drive Chrome (or Edge/Brave) with their own profile,
``~/Library/Application Support/Jarvis/browser-profile``. They can't use your
personal Chrome profile: since version 136, Chrome refuses automation of its
default profile, and macOS keeps other apps out of Chrome's data folder.

Sign-ins made in Jarvis's profile stay there, though. Sites such as Google
refuse to sign in while a browser is being automated ("this browser may not be
secure"), so this command opens Jarvis's profile in a plain browser window,
with no automation attached, as a separate instance next to your own Chrome.
Sign in, close the window, and Jarvis's browser is signed in from then on.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import urllib.parse
from collections.abc import Callable
from pathlib import Path

from jarvis.config import JarvisConfig
from jarvis.paths import config_dir
from jarvis.tools.browser import BROWSER_CANDIDATES, EXECUTABLE_CANDIDATES

EXIT_OK, EXIT_ERROR = 0, 1
DEFAULT_SIGN_IN = "https://accounts.google.com/"
OPEN = "/usr/bin/open"


def profile_dir() -> Path:
    return config_dir() / "browser-profile"


def browser_to_open(config: JarvisConfig) -> Path | None:
    """The browser Jarvis's tools use: a configured executable, else an installed app."""
    if config.browser.executable:
        return Path(config.browser.executable).expanduser()
    for _, app in BROWSER_CANDIDATES:
        if app.exists():
            return app
    return next((exe for exe in EXECUTABLE_CANDIDATES if exe.exists()), None)


def sign_in_url(site: str | None) -> str:
    """ "github.com" -> "https://github.com/"; nothing -> Google's sign-in page."""
    if not site:
        return DEFAULT_SIGN_IN
    if "://" not in site and re.match(r"^[a-z][a-z0-9+.-]*:(?!\d)", site, re.IGNORECASE):
        raise ValueError(f"not a website: {site}")  # javascript:, file:, mailto: …
    url = site if "://" in site else f"https://{site}"
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"not a website: {site}")
    return url


def login(
    config: JarvisConfig,
    site: str | None = None,
    *,
    profile: Path | None = None,
    launch: Callable[..., object] = subprocess.Popen,
) -> int:
    profile = profile or profile_dir()
    try:
        url = sign_in_url(site)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if os.path.lexists(profile / "SingletonLock"):
        print(
            "Jarvis's browser window is open, so its profile is in use. Close that window\n"
            "(or wait: it closes by itself when idle), then run this again.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    browser = browser_to_open(config)
    if browser is None:
        print("No Chrome, Edge or Brave found; set [browser] executable.", file=sys.stderr)
        return EXIT_ERROR
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = [f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", url]
    if browser.suffix == ".app":
        command = [OPEN, "-n", "-a", str(browser), "--args", *flags]  # a separate instance
    else:
        command = [str(browser), *flags]
    launch(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    print(f"""\
Opened {browser.stem} with Jarvis's own profile (a separate window from your own browser):
  {url}

Sign in to the sites you want Jarvis to use (Google, GitHub, …), then close
that window. Jarvis's browser stays signed in from then on. Run
`jarvis browser login SITE` for more sites.

Your personal browser profile isn't touched or copied. Jarvis still never types
passwords and asks before buying, sending or posting. If you also turn on
browser sync in that window, your saved passwords come along too, and the
browser may fill them in on pages Jarvis opens. Signing in to the sites alone
is enough.""")
    return EXIT_OK
