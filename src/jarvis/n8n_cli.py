"""`jarvis n8n`: list the workflows Jarvis may run, and save or remove n8n's token."""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable

from jarvis.config import JarvisConfig
from jarvis.errors import JarvisError
from jarvis.platforms.base import PlatformAdapter
from jarvis.tools.n8n import KEYCHAIN_ITEM

EXIT_OK, EXIT_ERROR = 0, 1


def list_workflows(config: JarvisConfig) -> int:
    n8n = config.n8n
    if not n8n.workflows:
        print("No n8n workflows set up. Add them under [n8n] workflows in the config.")
        return EXIT_OK
    print(f"n8n at {n8n.url}" + (f" (header {n8n.auth_header})" if n8n.auth_header else ""))
    for workflow in n8n.workflows:
        print(f"  {workflow.name:<24} {workflow.risk:<6} /webhook/{workflow.webhook}")
        print(f"  {'':<24} {workflow.description}")
    return EXIT_OK


def token(
    platform: PlatformAdapter,
    *,
    delete: bool,
    read_secret: Callable[[str], str] = getpass.getpass,
) -> int:
    """Save (asking for it without echo) or delete the token n8n's Header Auth checks."""
    try:
        store = platform.secrets()
        if delete:
            removed = store.delete(KEYCHAIN_ITEM)
            print("Deleted the n8n token." if removed else "No n8n token was saved.")
            return EXIT_OK
        value = read_secret("n8n token (not shown): ").strip()
        if not value:
            print("Nothing saved.")
            return EXIT_ERROR
        store.put(KEYCHAIN_ITEM, value)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except JarvisError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return EXIT_ERROR
    print(f"Saved in the Keychain as jarvis.{KEYCHAIN_ITEM}. Set [n8n] auth_header to its header.")
    return EXIT_OK
