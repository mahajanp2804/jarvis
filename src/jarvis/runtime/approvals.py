"""Approvals from the phone: a risky step of a phone request waits for your answer.

The request thread asks (:meth:`ApprovalDesk.ask`) and blocks. The HTTP thread
sees the question (:meth:`ApprovalDesk.wait`), sends it to the Shortcut with a
one-time id, and the Shortcut's Approve or Cancel comes back through
:meth:`ApprovalDesk.answer`.

* An id is random, works once, and only from the address that made the
  request.
* No answer within :data:`APPROVAL_SECONDS` counts as "no".
* The question text is the confirmation Jarvis would show at the Mac: the
  exact recipient, text or app. It is never logged.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

APPROVAL_SECONDS = 120.0


@dataclass
class Question:
    id: str
    prompt: str
    client: str
    asked_at: float
    answer: bool | None = None


class ApprovalDesk:
    """One phone request at a time (the service runs one request at a time)."""

    def __init__(
        self, timeout: float = APPROVAL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._timeout = timeout
        self._clock = clock
        self._cond = threading.Condition()
        self._question: Question | None = None

    def for_client(self, client: str) -> Callable[[str], bool]:
        """The approver for one request from ``client`` (passed to the dispatcher)."""

        def ask(prompt: str) -> bool:
            return self.ask(prompt, client)

        return ask

    def ask(self, prompt: str, client: str) -> bool:
        """Request thread: post the question and wait for the answer (False on timeout)."""
        question = Question(secrets.token_urlsafe(16), prompt, client, self._clock())
        with self._cond:
            self._question = question
            self._cond.notify_all()
            deadline = time.monotonic() + self._timeout
            while question.answer is None:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            self._question = None
        outcome = (
            "no answer"
            if question.answer is None
            else ("approved" if question.answer else "declined")
        )
        log.info("Phone approval: %s", outcome)
        return question.answer is True

    def wait(self, future: Future[Any], timeout: float) -> Question | None:
        """HTTP thread: wait until the request asks something (returned) or finishes (None)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while not future.done():
                question = self._question
                if question is not None and question.answer is None:
                    return question
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(min(left, 0.2))  # also notices the future finishing
        return None

    def answer(self, question_id: str, client: str, approve: bool) -> bool:
        """True if ``question_id`` was waiting for an answer from ``client``."""
        with self._cond:
            question = self._question
            if (
                question is None
                or question.answer is not None
                or not secrets.compare_digest(question.id, question_id)
                or question.client != client
                or self._clock() - question.asked_at > self._timeout
            ):
                return False
            question.answer = approve
            self._cond.notify_all()
            return True
