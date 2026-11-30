"""n8n.run against a local HTTP server standing in for n8n (nothing leaves the Mac)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from pydantic import ValidationError

from jarvis.api.schemas import ToolCall, ToolResult, ToolStatus
from jarvis.bootstrap import Runtime
from jarvis.config import JarvisConfig
from jarvis.tools.n8n import reply_text
from tests.fakes import FakePlatform, ScriptedConfirmer

MakeRuntime = Callable[..., tuple[Runtime, ScriptedConfirmer]]


class FakeN8n:
    """Webhook paths -> (status, content type, body); records what arrived."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, str, bytes]] = {}
        self.received: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                fake.received.append((self.path, dict(self.headers), payload))
                status, kind, body = fake.routes.get(self.path, (404, "text/plain", b"nope"))
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def n8n() -> Iterator[FakeN8n]:
    fake = FakeN8n()
    yield fake
    fake.server.shutdown()


WORKFLOWS = [
    {
        "name": "Post to Slack",
        "webhook": "jarvis/slack",
        "description": "posts to #team",
        "risk": "high",
    },
    {
        "name": "Bitcoin price",
        "webhook": "btc",
        "description": "looks up the bitcoin price",
        "risk": "low",
    },
]


def run(runtime: Runtime, **args: Any) -> ToolResult:
    return runtime.dispatcher.execute(ToolCall(tool="n8n.run", arguments=args))


def test_no_tool_without_workflows(make_runtime: MakeRuntime) -> None:
    runtime, _ = make_runtime()
    assert "n8n.run" not in runtime.registry.names()


def test_a_low_risk_workflow_runs_and_its_answer_is_outside_content(
    make_runtime: MakeRuntime, n8n: FakeN8n
) -> None:
    n8n.routes["/webhook/btc"] = (200, "application/json", b'{"text": "BTC is $91,000"}')
    runtime, confirmer = make_runtime(confirm=False, n8n={"url": n8n.url, "workflows": WORKFLOWS})
    spec = runtime.registry.get("n8n.run")
    assert "Post to Slack: posts to #team" in spec.description
    result = run(runtime, workflow="bitcoin price", input="in USD")
    assert result.message == "Ran the n8n workflow “Bitcoin price”. It answered:\nBTC is $91,000"
    assert result.untrusted and confirmer.prompts == []
    path, headers, payload = n8n.received[0]
    assert path == "/webhook/btc" and payload == {"input": "in USD", "from": "jarvis"}
    assert headers["Content-Type"] == "application/json"


def test_a_high_risk_workflow_always_asks(make_runtime: MakeRuntime, n8n: FakeN8n) -> None:
    n8n.routes["/webhook/jarvis/slack"] = (200, "text/plain", b"")
    runtime, confirmer = make_runtime(confirm=False, n8n={"url": n8n.url, "workflows": WORKFLOWS})
    result = run(runtime, workflow="Post to Slack", input="Deploy done")
    assert result.status is ToolStatus.CANCELLED and n8n.received == []
    assert "Run the n8n workflow “Post to Slack” with “Deploy done”" in confirmer.prompts[0]
    assert "It posts to #team." in confirmer.prompts[0]
    runtime, _ = make_runtime(confirm=True, n8n={"url": n8n.url, "workflows": WORKFLOWS})
    assert (
        run(runtime, workflow="Post to Slack", input="x").message
        == "Ran the n8n workflow “Post to Slack”."
    )


def test_the_token_comes_from_the_keychain(
    make_runtime: MakeRuntime, n8n: FakeN8n, fake_platform: FakePlatform
) -> None:
    n8n.routes["/webhook/btc"] = (200, "text/plain", b"ok")
    settings = {"url": n8n.url, "workflows": WORKFLOWS, "auth_header": "X-Jarvis-Token"}
    runtime, _ = make_runtime(n8n=settings)
    missing = run(runtime, workflow="Bitcoin price")
    assert (
        missing.status is ToolStatus.FAILED and missing.hint and "jarvis n8n token" in missing.hint
    )
    fake_platform.keychain.put("n8n-token", "s3cret-token")
    assert run(runtime, workflow="Bitcoin price").ok
    assert n8n.received[-1][1]["X-Jarvis-Token"] == "s3cret-token"


def test_errors_say_what_to_fix(make_runtime: MakeRuntime, n8n: FakeN8n) -> None:
    runtime, _ = make_runtime(n8n={"url": n8n.url, "workflows": WORKFLOWS})
    inactive = run(runtime, workflow="Bitcoin price")
    assert "no active workflow at /webhook/btc" in inactive.message
    assert inactive.hint and "Activate the workflow" in inactive.hint
    near = run(runtime, workflow="bitcoin prce")
    assert near.status is ToolStatus.NEEDS_CLARIFICATION and "“Bitcoin price”" in near.message
    n8n.server.shutdown()
    n8n.server.server_close()
    down = run(runtime, workflow="Bitcoin price")
    assert down.status is ToolStatus.FAILED and down.hint and "Is n8n running?" in down.hint


def test_only_loopback_unless_allowed() -> None:
    with pytest.raises(ValidationError, match="requests would leave this Mac"):
        JarvisConfig.model_validate({"n8n": {"url": "https://n8n.example.com"}})
    allowed = {"url": "https://n8n.example.com", "allow_remote": True}
    assert JarvisConfig.model_validate({"n8n": allowed}).n8n.allow_remote
    with pytest.raises(ValidationError, match="same name"):
        JarvisConfig.model_validate({"n8n": {"workflows": [WORKFLOWS[0], WORKFLOWS[0]]}})


def test_reply_text() -> None:
    assert reply_text("application/json", b'[{"message": "Posted."}]') == "Posted."
    assert reply_text("application/json", b'{"count": 3}') == '{"count": 3}'
    assert reply_text("text/plain", b"  done \n") == "done"
