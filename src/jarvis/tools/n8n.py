"""n8n workflows: run the ones you've listed, for online services Jarvis has no tool for.

* **Allowlist only.** Jarvis calls just the workflows in ``[n8n] workflows``,
  each by its Webhook trigger path, at ``[n8n] url`` (loopback unless
  ``allow_remote``). The model can't name a URL.
* **Risk is yours to set** per workflow: low runs without asking, medium asks,
  high always asks. A webhook can post, send or buy, so the default is medium,
  and nothing is retried.
* **Auth**: with ``[n8n] auth_header`` set, the header's value is the Keychain
  secret ``jarvis.n8n-token`` (``jarvis n8n token``), never a config value.
* What a workflow returns is outside content: shown as data, never as
  instructions.
"""

from __future__ import annotations

import difflib
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from jarvis import __version__
from jarvis.api.schemas import RiskLevel, ToolResult, ToolStatus
from jarvis.config import N8nConfig, N8nWorkflow
from jarvis.errors import JarvisError, NeedsClarificationError, ToolExecutionError
from jarvis.platforms.base import PlatformAdapter
from jarvis.tools.base import PreparedAction, ToolSpec

KEYCHAIN_ITEM = "n8n-token"  # the Keychain item jarvis.n8n-token holds the value
MAX_REPLY = 2000
MAX_BODY = 64 * 1024
_RISKS = {"low": RiskLevel.LOW, "medium": RiskLevel.MEDIUM, "high": RiskLevel.HIGH}

# (url, JSON payload, headers, timeout) -> (status, content type, body)
PostJSON = Callable[[str, dict[str, Any], dict[str, str], float], tuple[int, str, bytes]]


def post_json(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
) -> tuple[int, str, bytes]:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"not an http(s) URL: {url}")
    request = urllib.request.Request(  # noqa: S310 - http(s) only, the URL comes from the config
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": f"jarvis/{__version__}",
                 **headers},
        method="POST",
    )  # fmt: skip
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        body = response.read(MAX_BODY)
        return response.status, response.headers.get("Content-Type", ""), body


def reply_text(content_type: str, body: bytes) -> str:
    """What a workflow answered: a "text"/"message"/"reply" field, else the JSON, else text."""
    text = body.decode("utf-8", errors="replace").strip()
    if "json" in content_type or text[:1] in "[{":
        try:
            data = json.loads(text)
        except ValueError:
            return text
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        if isinstance(data, dict):
            for key in ("text", "message", "reply", "answer"):
                if isinstance(data.get(key), str):
                    return str(data[key]).strip()
        return json.dumps(data, ensure_ascii=False, separators=(", ", ": "))
    return text


class RunArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow: str = Field(min_length=1, max_length=60, description="the workflow's name")
    input: str | None = Field(default=None, max_length=4000, description="text to send it")


class N8nTools:
    """Builds the ``n8n.*`` tool spec (none when no workflows are configured)."""

    def __init__(
        self, config: N8nConfig, platform: PlatformAdapter, post: PostJSON | None = None
    ) -> None:
        self._config = config
        self._platform = platform
        self._post = post or post_json

    def specs(self) -> list[ToolSpec]:
        if not self._config.workflows:
            return []
        listed = "; ".join(f"{w.name}: {w.description}" for w in self._config.workflows[:12])
        return [
            ToolSpec(
                "n8n.run",
                f"Run one of the user's n8n workflows ({listed}).",
                RunArgs,
                RiskLevel.MEDIUM,
                self._prepare_run,
            )
        ]

    def _resolve(self, wanted: str) -> N8nWorkflow:
        by_key = {w.name.casefold(): w for w in self._config.workflows}
        key = wanted.casefold().removesuffix(" workflow").strip()
        if key in by_key:
            return by_key[key]
        close = difflib.get_close_matches(key, list(by_key), n=2, cutoff=0.75)
        if close:
            options = " or ".join(f"“{by_key[c].name}”" for c in close)
            raise NeedsClarificationError(
                f"There's no n8n workflow called “{wanted}”. Did you mean {options}?"
            )
        names = ", ".join(w.name for w in self._config.workflows)
        raise ToolExecutionError(
            f"There's no n8n workflow called “{wanted}”.",
            hint=f"Set up in [n8n] workflows: {names}.",
        )

    def _headers(self) -> dict[str, str]:
        header = self._config.auth_header
        if not header:
            return {}
        try:
            token = self._platform.secrets().get(KEYCHAIN_ITEM)
        except JarvisError:
            token = None
        if not token:
            raise ToolExecutionError(
                f"[n8n] auth_header is {header}, but no token is saved.",
                hint="Save it with `jarvis n8n token` (it goes to the Keychain).",
            )
        return {header: token}

    def _prepare_run(self, args: RunArgs) -> PreparedAction:
        workflow = self._resolve(args.workflow)
        text = (args.input or "").strip()
        url = f"{self._config.url.rstrip('/')}/webhook/{workflow.webhook}"
        risk = _RISKS[workflow.risk]

        def run(cancel: threading.Event) -> ToolResult:
            headers = self._headers()
            try:
                status, content_type, body = self._post(
                    url, {"input": text, "from": "jarvis"}, headers, self._config.timeout_seconds
                )
            except urllib.error.HTTPError as exc:
                raise _http_error(exc.code, workflow) from exc
            except (urllib.error.URLError, OSError, ValueError) as exc:
                raise ToolExecutionError(
                    f"Couldn't reach n8n at {self._config.url}: {getattr(exc, 'reason', exc)}",
                    hint="Is n8n running? Start it (for example `npx n8n`) and try again.",
                ) from exc
            if status >= 400:
                raise _http_error(status, workflow)
            answer = reply_text(content_type, body)
            if len(answer) > MAX_REPLY:
                answer = answer[:MAX_REPLY] + "\n[… more not shown]"
            message = f"Ran the n8n workflow “{workflow.name}”."
            if answer:
                message += f" It answered:\n{answer}"
            return ToolResult(
                tool="n8n.run",
                status=ToolStatus.SUCCESS,
                message=message,
                data={"workflow": workflow.name, "status": status},
                untrusted=bool(answer),  # what an online service returns is outside content
            )

        preview = f" with “{text[:80]}{'…' if len(text) > 80 else ''}”" if text else ""
        return PreparedAction(
            description=f"Run the n8n workflow “{workflow.name}”{preview}",
            run=run,
            warning=f"It {workflow.description}." if risk >= RiskLevel.MEDIUM else None,
            risk=risk,
        )


def _http_error(status: int, workflow: N8nWorkflow) -> ToolExecutionError:
    if status == 404:
        return ToolExecutionError(
            f"n8n has no active workflow at /webhook/{workflow.webhook}.",
            hint="Activate the workflow in n8n (production webhooks work only while it's "
            "active), and check [n8n] workflows webhook.",
        )
    if status in (401, 403):
        return ToolExecutionError(
            f"n8n refused the request for “{workflow.name}” ({status}).",
            hint="Check [n8n] auth_header and the token (`jarvis n8n token`).",
        )
    return ToolExecutionError(f"The n8n workflow “{workflow.name}” failed ({status}).")
