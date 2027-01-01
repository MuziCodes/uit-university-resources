"""QThreadPool / QRunnable background concurrency and safe teardown helpers."""

from __future__ import annotations

from collections.abc import Callable
import threading
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
import shiboken6

from src.ai.secrets_manager import SecretManager


class WorkerSignals(QObject):
    """Qt signals emitted from background ``QRunnable`` workers."""

    finished = Signal(object)
    error = Signal(str)


class FunctionRunnable(QRunnable):
    """``QRunnable`` executing a pure callable and emitting sanitized results."""

    def __init__(
        self,
        fn: Callable[[], Any],
        signals: WorkerSignals,
        *,
        cancel_event: threading.Event | None = None,
        secret_manager: SecretManager | None = None,
        extra_secrets: tuple[str, ...] = (),
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._fn = fn
        self._signals = signals
        self._cancel_event = cancel_event or threading.Event()
        self._secret_manager = secret_manager or SecretManager()
        self._extra_secrets = extra_secrets

    def run(self) -> None:
        """Execute ``self._fn`` and safely emit result or sanitized error."""
        if self._cancel_event.is_set():
            return
        try:
            result = self._fn()
        except Exception as exc:
            if self._cancel_event.is_set():
                return
            sanitized = self._secret_manager.redact_secrets(
                str(exc) or type(exc).__name__,
                extra_secrets=self._extra_secrets,
            )
            if shiboken6.isValid(self._signals):
                try:
                    self._signals.error.emit(sanitized)
                except RuntimeError as emit_err:
                    _ = emit_err
            return

        if self._cancel_event.is_set():
            return
        if shiboken6.isValid(self._signals):
            try:
                self._signals.finished.emit(result)
            except RuntimeError as emit_err:
                _ = emit_err


class WorkerManager(QObject):
    """Owns a ``QThreadPool`` with guarded callbacks and safe shutdown draining."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        max_threads: int = 4,
    ) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, int(max_threads)))
        self._cancel_event = threading.Event()
        self._closing = False
        self._active_signals: list[WorkerSignals] = []
        self._lock = threading.Lock()

    @property
    def is_closing(self) -> bool:
        """Return ``True`` once shutdown has been initiated."""
        return self._closing

    def submit(
        self,
        fn: Callable[[], Any],
        *,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        owner: QObject | None = None,
        extra_secrets: tuple[str, ...] = (),
    ) -> WorkerSignals | None:
        """Schedule ``fn`` on the worker thread pool with safe UI-thread callbacks."""
        if self._closing:
            return None

        signals = WorkerSignals(self)
        with self._lock:
            self._active_signals.append(signals)

        def _cleanup() -> None:
            with self._lock:
                if signals in self._active_signals:
                    self._active_signals.remove(signals)
            if shiboken6.isValid(signals):
                signals.deleteLater()

        def _handle_finished(result: Any) -> None:
            try:
                if self._closing or self._cancel_event.is_set():
                    return
                if owner is not None and not shiboken6.isValid(owner):
                    return
                if on_success is not None:
                    on_success(result)
            finally:
                _cleanup()

        def _handle_error(message: str) -> None:
            try:
                if self._closing or self._cancel_event.is_set():
                    return
                if owner is not None and not shiboken6.isValid(owner):
                    return
                if on_error is not None:
                    on_error(message)
            finally:
                _cleanup()

        signals.finished.connect(_handle_finished)
        signals.error.connect(_handle_error)

        runnable = FunctionRunnable(
            fn,
            signals,
            cancel_event=self._cancel_event,
            extra_secrets=extra_secrets,
        )
        self._pool.start(runnable)
        return signals

    def shutdown(self, timeout_ms: int = 5000) -> bool:
        """Cancel pending work and drain active ``QThreadPool`` tasks safely."""
        self._closing = True
        self._cancel_event.set()
        drained = self._pool.waitForDone(max(0, int(timeout_ms)))
        with self._lock:
            for sig in list(self._active_signals):
                if shiboken6.isValid(sig):
                    sig.deleteLater()
            self._active_signals.clear()
        return drained


__all__ = [
    "FunctionRunnable",
    "WorkerManager",
    "WorkerSignals",
]
