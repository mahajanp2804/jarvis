"""The background service: start-up, idle, and graceful shutdown.

Start-up:  single-instance lock -> runtime (model *not* loaded) -> control
           socket -> global shortcut -> signal bridge -> main-thread event loop.
Idle:      the main thread sleeps in the run loop; the control thread sleeps in
           accept(); the model is unloaded after its idle timeout. No polling.
Shutdown:  (SIGTERM from launchd/logout, SIGINT from a terminal)
           1. stop accepting control requests and unregister the shortcut
           2. set the cancel event, so pending tool calls stop before acting
              and verification waits end early
           3. abort the model request in flight (kills the model worker)
           4. wait (bounded) for the request thread to finish
           5. unload the model, close the audit log, release the lock
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import tempfile
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import IO, Any

from jarvis import __version__
from jarvis.agent.orchestrator import Reply
from jarvis.bootstrap import Runtime, build_runtime
from jarvis.config import JarvisConfig
from jarvis.errors import JarvisError
from jarvis.paths import runtime_dir
from jarvis.platforms.base import PlatformAdapter
from jarvis.runtime.approvals import ApprovalDesk
from jarvis.runtime.assistant import Assistant, DialogConfirmer
from jarvis.runtime.control import ControlServer
from jarvis.runtime.event_loop import EventLoop, SignalBridge
from jarvis.runtime.hotkeys import Hotkey, HotkeyError, HotkeyListener
from jarvis.runtime.remote import RemoteServer
from jarvis.runtime.remote_tls import CertificateError, default_files, server_context
from jarvis.timers.ringer import TimerRinger, ring_message
from jarvis.timers.store import Timer
from jarvis.ui.base import HeadlessUI, UserInterface
from jarvis.voice.listen import VoiceInput
from jarvis.voice.speech import SpeechOutput

log = logging.getLogger(__name__)

SHUTDOWN_GRACE_SECONDS = 10.0
REMOTE_TOKEN = "remote-token"  # noqa: S105 - the Keychain item's name, not a secret
SOCKET_PATH_LIMIT = 100


class AlreadyRunningError(JarvisError):
    """Another Jarvis service holds the instance lock."""


@dataclass(frozen=True)
class DaemonPaths:
    lock: Path
    socket: Path

    @classmethod
    def default(cls) -> DaemonPaths:
        base = runtime_dir()
        socket_path = base / "jarvis.sock"
        if len(str(socket_path)) >= SOCKET_PATH_LIMIT:
            # Unix socket paths are limited to 104 bytes on macOS. Fall back to the
            # per-user temporary directory (private to this user on macOS).
            socket_path = Path(tempfile.gettempdir()) / f"jarvis-{os.getuid()}" / "jarvis.sock"
        return cls(lock=base / "daemon.lock", socket=socket_path)


class InstanceLock:
    """Exclusive ``flock`` on a file; released automatically if the process dies."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: IO[str] | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fh = self.path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            owner = fh.read().strip() or "unknown"
            fh.close()
            raise AlreadyRunningError(
                f"Jarvis is already running (pid {owner}).",
                hint="Use `jarvis service status`, or stop it with `jarvis service stop`.",
            ) from None
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None


def reply_payload(reply: Reply) -> dict[str, Any]:
    return {
        "ok": True,
        "text": reply.text,
        "handled": reply.handled,
        "statuses": [r.status.value for r in reply.results],
    }


class Daemon:
    """Owns the long-running service process."""

    def __init__(
        self,
        config: JarvisConfig,
        platform: PlatformAdapter,
        *,
        headless: bool = False,
        paths: DaemonPaths | None = None,
    ) -> None:
        self.config = config
        self.platform = platform
        self.headless = headless
        self.paths = paths or DaemonPaths.default()
        self.started_at = time.time()
        self.loop: EventLoop | None = None
        self.runtime: Runtime | None = None
        self.assistant: Assistant | None = None
        self.hotkey: Hotkey | None = None
        self.hotkey_error: str | None = None
        self.voice_hotkey: Hotkey | None = None
        self.ringer: TimerRinger | None = None
        self.remote: RemoteServer | None = None
        self._approvals = ApprovalDesk()
        self._remote_future: Future[Reply] | None = None
        self.remote_state = "off"  # "off", "no token", "listening on host:port", or an error
        self._ui: UserInterface | None = None
        self._speech: SpeechOutput | None = None
        self._cancel = threading.Event()
        self._ready = threading.Event()

    def wait_ready(self, timeout: float) -> bool:
        """For tests and embedding: wait until the service accepts requests."""
        return self._ready.wait(timeout)

    def run(self) -> int:
        """Run until a shutdown signal. Returns the process exit code."""
        lock = InstanceLock(self.paths.lock)
        lock.acquire()  # raises AlreadyRunningError
        control: ControlServer | None = None
        bridge: SignalBridge | None = None
        listener: HotkeyListener | None = None
        voice_listener: HotkeyListener | None = None
        try:
            loop = self.platform.event_loop(headless=self.headless)
            ui: UserInterface = HeadlessUI() if self.headless else self.platform.user_interface()
            self.loop = loop
            runtime = build_runtime(
                self.config, self.platform, DialogConfirmer(loop, ui), cancel_event=self._cancel
            )
            self.runtime = runtime
            self._ui, self._speech = ui, self._speaker()
            assistant = Assistant(
                runtime.orchestrator,
                ui,
                loop,
                show_success=self.config.service.show_success,
                speaker=self._speech,
                spoken_chars=self.config.voice.max_spoken_chars,
                voice=self._voice_input(),
                voice_shortcut=Hotkey.parse(self.config.voice.push_to_talk_hotkey).symbol(),
                voice_follow_ups=self.config.voice.spoken_follow_ups,
            )
            self.assistant = assistant
            control = ControlServer(self.paths.socket, self.handle_control)
            bridge = SignalBridge(loop, self._on_signal)
            bridge.install([signal.SIGTERM, signal.SIGINT])
            control.start()
            self._start_ringer(runtime)
            self._start_remote()
            if not self.headless:
                listener = self._register_hotkey(loop, assistant)
                if self.config.voice.push_to_talk:
                    voice_listener = self._register_voice_hotkey(loop, assistant)
            log.info(
                "Jarvis %s service started (pid %d, %s, shortcut %s)",
                __version__,
                os.getpid(),
                "headless" if self.headless else "GUI",
                self.hotkey.symbol() if self.hotkey else "none",
            )
            self._ready.set()
            loop.run()
            log.info("Shutting down")
        finally:
            self._shutdown(control, [listener, voice_listener], bridge, lock)
        return 0

    # -- requests ----------------------------------------------------------------------

    def handle_control(self, request: dict[str, Any]) -> dict[str, Any]:
        """Handle one control-socket request (runs on a control thread)."""
        loop, assistant, runtime = self.loop, self.assistant, self.runtime
        if loop is None or assistant is None or runtime is None or loop.stopping:
            return {"ok": False, "error": "Jarvis is starting up or shutting down."}
        command = request.get("cmd")
        if command == "status":
            models = runtime.models
            return {
                "ok": True,
                "version": __version__,
                "pid": os.getpid(),
                "uptime_seconds": round(time.time() - self.started_at, 1),
                "mode": "headless" if self.headless else "gui",
                "hotkey": self.hotkey.symbol() if self.hotkey else None,
                "hotkey_error": self.hotkey_error,
                "dry_run": self.config.general.dry_run,
                "ai_enabled": models is not None,
                "model_loaded": bool(models and models.is_loaded),
                "model_loads": models.stats.loads if models else 0,
                "worker_pids": models.backend.process_ids() if models else [],
                "busy": assistant.busy,
                "requests": assistant.requests_handled,
                "speak_replies": self.config.voice.speak_replies,
                "push_to_talk": self.voice_hotkey.symbol() if self.voice_hotkey else None,
                "timers_pending": self._pending_timers(runtime),
                "remote": self.remote_state,
            }
        if command == "timers-changed":  # a `jarvis` command elsewhere set or cancelled one
            return {"ok": self.ringer.changed() if self.ringer else False}
        if command == "activate":
            if self.headless:
                return {"ok": False, "error": "The service is running headless (no dialogs)."}
            loop.call_soon(assistant.activate)
            return {"ok": True}
        if command == "ask":
            text = request.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 2000:
                return {"ok": False, "error": "'ask' needs non-empty text (max 2000 characters)."}
            future = assistant.submit(text, interactive=False)
            timeout = self.config.service.request_timeout_seconds
            try:
                reply = future.result(timeout=timeout)
            except FutureTimeout:
                return {"ok": False, "error": f"no reply within {timeout:g}s"}
            except Exception as exc:
                return {"ok": False, "error": f"request failed: {exc}"}
            return reply_payload(reply)
        return {"ok": False, "error": f"unknown command {command!r}"}

    # -- internals ---------------------------------------------------------------------

    def _remote_token(self) -> str | None:
        try:
            return self.platform.secrets().get(REMOTE_TOKEN)
        except JarvisError as exc:
            log.error("Phone requests: can't read the token: %s", exc.message)
            return None

    def _start_remote(self) -> None:
        settings = self.config.remote
        if not settings.enabled:
            return
        if not self._remote_token():
            self.remote_state = "no token"
            log.error("Phone requests are on but no token is saved: run `jarvis remote setup`")
            return
        tls = None
        if settings.https:
            try:
                tls = server_context(default_files())
            except CertificateError as exc:
                self.remote_state = "no certificate (jarvis remote cert)"
                log.error("Phone requests unavailable: %s", exc.message)
                return
        try:
            self.remote = RemoteServer(
                settings.host,
                settings.port,
                self._remote_token,
                self._remote_request,
                approve=self._remote_answer if settings.approvals else None,
                tls=tls,
            )
        except OSError as exc:
            self.remote_state = f"couldn't listen on {settings.host}:{settings.port}"
            log.error("Phone requests unavailable: %s", exc)
            return
        self.remote.start()
        scheme = "https" if tls else "http"
        host, port = self.remote.address
        self.remote_state = f"listening on {scheme}://{host}:{port}"

    def _remote_request(self, text: str, client: str) -> tuple[int, dict[str, str]]:
        """A request from the phone (runs on an HTTP thread): unattended. With approvals
        on, a step that needs your OK is asked on the phone; otherwise it's refused."""
        assistant, loop = self.assistant, self.loop
        if assistant is None or loop is None or loop.stopping:
            return 503, {"text": "Jarvis is starting up or shutting down."}
        if assistant.busy:
            return 503, {"text": "Jarvis is busy with another request. Try again in a moment."}
        approve = self._approvals.for_client(client) if self.config.remote.approvals else None
        future = assistant.submit(
            text, interactive=False, source="remote", unattended=True, approve=approve
        )
        self._remote_future = future
        return self._remote_outcome(future)

    def _remote_answer(
        self, question_id: str, approve: bool, client: str
    ) -> tuple[int, dict[str, str]]:
        """Approve / Cancel from the phone: resume the request, then answer as for /ask."""
        future = self._remote_future
        if future is None or not self._approvals.answer(question_id, client, approve):
            return 410, {"text": "That question has expired or was already answered."}
        return self._remote_outcome(future)

    def _remote_outcome(self, future: Future[Reply]) -> tuple[int, dict[str, str]]:
        timeout = self.config.service.request_timeout_seconds
        question = self._approvals.wait(future, timeout)
        if question is not None:
            return 200, {"text": question.prompt.removeprefix("Jarvis wants to: "),
                         "approval": question.id}  # fmt: skip
        try:
            reply = future.result(timeout=0)
        except FutureTimeout:
            return 504, {"text": "That's taking a while; check the Mac."}
        except Exception:
            log.exception("Phone request failed")
            return 500, {"text": "That request failed."}
        return 200, {"text": reply.text}

    def _start_ringer(self, runtime: Runtime) -> None:
        if runtime.timers is None:
            return
        self.ringer = TimerRinger(runtime.timers, self._ring)
        if runtime.timer_notifier is not None:
            runtime.timer_notifier.attach(self.ringer.changed)
        self.ringer.start()  # rings anything that came due while Jarvis was stopped

    @staticmethod
    def _pending_timers(runtime: Runtime) -> int | None:
        if runtime.timers is None:
            return None
        try:
            return len(runtime.timers.pending())
        except JarvisError:
            return None

    def _ring(self, timer: Timer, late_by: timedelta) -> None:
        """Runs on the ringer thread: sound and speech now, the dialog on the main thread."""
        message = ring_message(timer, late_by)
        log.info("Ringing %s %d", timer.kind, timer.id)
        self.platform.play_alert(self.config.timers.sound)
        if self._speech is not None:
            try:
                self._speech.speak(message)
            except JarvisError as exc:
                log.warning("Couldn't speak the %s: %s", timer.kind, exc.message)
        ui, loop = self._ui, self.loop
        if ui is not None and loop is not None and not loop.stopping:
            loop.call_soon(lambda: ui.show("Jarvis", message))

    def _speaker(self) -> SpeechOutput | None:
        voice = self.config.voice
        if not voice.speak_replies:
            return None
        try:
            from jarvis.voice_cli import speaker_for  # picks a voice for [voice] language

            return speaker_for(self.config, self.platform)
        except JarvisError as exc:  # keep running without speech
            log.error("Spoken replies unavailable: %s", exc.message)
            return None

    def _voice_input(self) -> VoiceInput | None:
        if not self.config.voice.push_to_talk:
            return None
        from jarvis.voice_cli import voice_input  # the model is checked on each press

        return voice_input(self.config)

    def _register_voice_hotkey(
        self, loop: EventLoop, assistant: Assistant
    ) -> HotkeyListener | None:
        try:
            hotkey = Hotkey.parse(self.config.voice.push_to_talk_hotkey)
            listener = self.platform.hotkey_listener(loop)
            listener.register(hotkey, assistant.push_to_talk)
        except JarvisError as exc:
            log.error("Push-to-talk shortcut unavailable: %s %s", exc.message, exc.hint or "")
            return None
        self.voice_hotkey = hotkey
        return listener

    def _register_hotkey(self, loop: EventLoop, assistant: Assistant) -> HotkeyListener | None:
        try:
            hotkey = Hotkey.parse(self.config.service.hotkey)
            listener = self.platform.hotkey_listener(loop)
            listener.register(hotkey, assistant.activate)
        except JarvisError as exc:
            # Keep running: `jarvis activate` and `jarvis ask` still work.
            self.hotkey_error = exc.message
            log.error("Global shortcut unavailable: %s %s", exc.message, exc.hint or "")
            return None
        self.hotkey = hotkey
        return listener

    def _on_signal(self, signum: int) -> None:
        log.info("Stopping on %s", signal.Signals(signum).name)
        if self.loop is not None:
            self.loop.stop()

    def _shutdown(
        self,
        control: ControlServer | None,
        listeners: list[HotkeyListener | None],
        bridge: SignalBridge | None,
        lock: InstanceLock,
    ) -> None:
        started = time.monotonic()
        if self.loop is not None and not self.loop.stopping:
            self.loop.stop()  # releases any worker waiting on a dialog
        if control is not None:
            control.stop()
        for listener in listeners:
            if listener is None:
                continue
            try:
                listener.unregister()
            except HotkeyError:
                log.warning("Could not unregister a shortcut", exc_info=True)
        self._cancel.set()
        if self.remote is not None:
            self.remote.stop()
            self.remote = None
        if self.ringer is not None:
            self.ringer.stop()
            if self.runtime is not None and self.runtime.timer_notifier is not None:
                self.runtime.timer_notifier.attach(None)
        runtime = self.runtime
        if runtime is not None and runtime.models is not None:
            runtime.models.abort()
        if self.assistant is not None:
            self.assistant.shutdown(timeout=SHUTDOWN_GRACE_SECONDS)
        if runtime is not None:
            runtime.close()
        if bridge is not None:
            bridge.uninstall()
        lock.release()
        log.info("Stopped in %.2fs", time.monotonic() - started)
