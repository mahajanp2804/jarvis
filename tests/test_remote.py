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
    def handle(text: str, client: str) -> tuple[int, dict[str, str]]:
        handled.append(text)
        if text == "quit notes":
            return 200, {"text": "Quit Notes", "approval": "q1"}
        return 200, {"text": f"Done: {text}"}

    def approve(question_id: str, yes: bool, client: str) -> tuple[int, dict[str, str]]:
        handled.append(f"{question_id}:{'yes' if yes else 'no'}:{client}")
        return 200, {"text": "Quit Notes." if yes else "Cancelled."}

    remote = RemoteServer(
        "127.0.0.1", 0, lambda: TOKEN, handle, approve=approve, lockout=Lockout(clock=clock)
    )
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
    remote = RemoteServer("127.0.0.1", 0, lambda: None, lambda t, c: (200, {"text": t}))
    remote.start()
    try:
        assert call(remote)[0] == 401
    finally:
        remote.stop()


def test_a_question_and_its_answer(server: RemoteServer, handled: list[str]) -> None:
    assert call(server, b'{"text": "quit notes"}') == (
        200, {"text": "Quit Notes", "approval": "q1"},
    )  # fmt: skip
    assert call(server, b'{"id": "q1", "answer": "Approve"}', path="/approve") == (
        200, {"text": "Quit Notes."},
    )  # fmt: skip
    assert call(server, b'{"id": "q1", "answer": "no"}', path="/approve")[1] == {
        "text": "Cancelled."
    }
    assert handled[1:] == ["q1:yes:127.0.0.1", "q1:no:127.0.0.1"]
    assert call(server, b'{"id": "q1"}', path="/approve")[0] == 400
    assert call(server, b'{"id": "q1", "answer": "yes"}', path="/approve", token="bad")[0] == 401


def test_no_approve_path_when_approvals_are_off(handled: list[str]) -> None:
    remote = RemoteServer("127.0.0.1", 0, lambda: TOKEN, lambda t, c: (200, {"text": t}))
    remote.start()
    try:
        assert call(remote, b'{"id": "q1", "answer": "yes"}', path="/approve")[0] == 404
    finally:
        remote.stop()
