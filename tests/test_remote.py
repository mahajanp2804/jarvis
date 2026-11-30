"""The phone endpoint, over real HTTP on 127.0.0.1 (nothing leaves the Mac)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from jarvis.runtime.remote import MAX_BODY, Lockout, RemoteServer

TOKEN = "tok_" + "x" * 40


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def handled() -> list[str]:
    return []


@pytest.fixture
def server(handled: list[str], clock: Clock) -> Iterator[RemoteServer]:
    def handle(text: str) -> tuple[int, str]:
        handled.append(text)
        return 200, f"Done: {text}"

    remote = RemoteServer("127.0.0.1", 0, lambda: TOKEN, handle, lockout=Lockout(clock=clock))
    remote.start()
    yield remote
    remote.stop()


def call(
    server: RemoteServer,
    body: bytes | None = b'{"text": "what\'s on my calendar today?"}',
    *,
    token: str | None = TOKEN,
    path: str = "/ask",
    content_type: str = "application/json",
) -> tuple[int, dict[str, Any]]:
    host, port = server.address
    headers = {"Content-Type": content_type}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"http://{host}:{port}{path}", data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - test server
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def test_a_request_with_the_token_is_handled(server: RemoteServer, handled: list[str]) -> None:
    assert call(server) == (200, {"text": "Done: what's on my calendar today?"})
    assert call(server, b"  turn   up the volume ", content_type="text/plain")[0] == 200
    assert handled == ["what's on my calendar today?", "turn up the volume"]


@pytest.mark.parametrize("token", [None, "", "wrong", TOKEN + "x"])
def test_wrong_or_missing_tokens_are_refused(
    server: RemoteServer, handled: list[str], token: str | None
) -> None:
    assert call(server, token=token) == (401, {"error": "unauthorized"})
    assert handled == []


def test_five_wrong_tokens_lock_the_address_out(
    server: RemoteServer, handled: list[str], clock: Clock
) -> None:
    for _ in range(5):
        assert call(server, token="guess")[0] == 401
    assert call(server)[0] == 429  # even the right token, for a while
    clock.now += 601
    assert call(server)[0] == 200
    assert handled == ["what's on my calendar today?"]


def test_only_small_requests_to_ask(server: RemoteServer, handled: list[str]) -> None:
    assert call(server, path="/other")[0] == 404
    assert call(server, b"x" * (MAX_BODY + 1))[0] == 413
    assert call(server, b'{"nothing": 1}')[0] == 400
    assert call(server, b"{not json")[0] == 400
    host, port = server.address
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(f"http://{host}:{port}/ask", timeout=5)
    assert info.value.code == 404
    assert handled == []


def test_no_token_saved_means_nothing_is_accepted(handled: list[str]) -> None:
    remote = RemoteServer("127.0.0.1", 0, lambda: None, lambda t: (200, t))
    remote.start()
    try:
        assert call(remote)[0] == 401
    finally:
        remote.stop()
