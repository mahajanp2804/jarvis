"""Phone approvals: the request waits for Approve or Cancel from the phone."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from jarvis.api.dispatcher import ExecutionContext
from jarvis.api.schemas import ToolCall, ToolStatus
from jarvis.bootstrap import Runtime
from jarvis.runtime.approvals import ApprovalDesk
from tests.fakes import FakePlatform, ScriptedConfirmer

MakeRuntime = Callable[..., tuple[Runtime, ScriptedConfirmer]]


def ask_in_background(
    desk: ApprovalDesk, client: str = "10.0.0.5"
) -> tuple[Future[bool], threading.Thread]:
    result: Future[bool] = Future()
    thread = threading.Thread(target=lambda: result.set_result(desk.ask("Quit Notes?", client)))
    thread.start()
    return result, thread


def test_the_phone_answers_the_question() -> None:
    desk = ApprovalDesk(timeout=5)
    answered, thread = ask_in_background(desk)
    question = desk.wait(answered, timeout=5)
    assert question is not None and question.prompt == "Quit Notes?"
    assert not desk.answer("wrong-id", "10.0.0.5", approve=True)
    assert not desk.answer(question.id, "10.0.0.99", approve=True)  # another address
    assert desk.answer(question.id, "10.0.0.5", approve=True)
    thread.join(5)
    assert answered.result() is True
    assert not desk.answer(question.id, "10.0.0.5", approve=True)  # works once


def test_cancel_and_silence_mean_no() -> None:
    desk = ApprovalDesk(timeout=5)
    answered, thread = ask_in_background(desk)
    question = desk.wait(answered, timeout=5)
    assert question is not None and desk.answer(question.id, "10.0.0.5", approve=False)
    thread.join(5)
    assert answered.result() is False
    quiet = ApprovalDesk(timeout=0.2)
    answered, thread = ask_in_background(quiet)
    thread.join(5)
    assert answered.result() is False


def test_wait_returns_when_the_request_finishes_without_asking() -> None:
    desk = ApprovalDesk()
    done: Future[Any] = Future()
    done.set_result("Opened Safari.")
    assert desk.wait(done, timeout=5) is None


def test_the_dispatcher_asks_the_phone(
    make_runtime: MakeRuntime, fake_platform: FakePlatform
) -> None:
    runtime, confirmer = make_runtime(confirm=True)
    fake_platform.apps.running.add("Notes")
    prompts: list[str] = []

    def phone(answer: bool) -> Callable[[str], bool]:
        def approve(prompt: str) -> bool:
            prompts.append(prompt)
            return answer

        return approve

    call = ToolCall(tool="apps.quit", arguments={"name": "Notes"})
    no = runtime.dispatcher.execute(call, ExecutionContext(unattended=True, approve=phone(False)))
    assert no.status is ToolStatus.CANCELLED
    assert no.message == "Cancelled: Quit Notes was not confirmed on your phone."
    yes = runtime.dispatcher.execute(call, ExecutionContext(unattended=True, approve=phone(True)))
    assert yes.ok and fake_platform.apps.quit_requests == ["Notes"]
    assert len(prompts) == 2 and prompts[0].startswith("Jarvis wants to: Quit Notes\n  Note:")
    assert confirmer.prompts == []  # nothing was asked at the Mac
