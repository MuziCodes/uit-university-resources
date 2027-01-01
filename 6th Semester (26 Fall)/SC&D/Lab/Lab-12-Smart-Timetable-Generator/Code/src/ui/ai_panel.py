"""AI Timetable Assistant panel with deterministic preview & 3-gate confirmation."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
import shiboken6

from src.ai.assistant import AIReviewResult, AITimetableService
from src.core.service import SchedulerService
from src.models.errors import TimetableError, ValidationError

from .workers import WorkerManager


class AIPanelWidget(QGroupBox):
    """Right-hand AI assistant panel supporting NL Edit, Generate, and Optimize."""

    proposal_applied = Signal()
    status_message = Signal(str)

    def __init__(
        self,
        service: SchedulerService,
        ai_service: AITimetableService,
        worker_manager: WorkerManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("AI Timetable Assistant (Validated Preview)", parent)
        self.setObjectName("ai_panel")
        self._service = service
        self._ai_service = ai_service
        self._worker_manager = worker_manager
        self._pending_review: AIReviewResult | None = None
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        mode_hint = QLabel(
            "Enter a natural-language edit request, or run AI Generate / Optimize.\n"
            "All AI suggestions are checked by ConstraintValidator before confirmation.",
            self,
        )
        mode_hint.setWordWrap(True)
        layout.addWidget(mode_hint)

        self.ai_prompt_input = QLineEdit(self)
        self.ai_prompt_input.setObjectName("ai_prompt_input")
        self.ai_prompt_input.setPlaceholderText(
            "e.g., Move CSE-301 to Tuesday morning"
        )
        self.ai_prompt_input.returnPressed.connect(self._on_propose_clicked)
        layout.addWidget(self.ai_prompt_input)

        action_row = QHBoxLayout()
        self.btn_ai_propose = QPushButton("Propose Edit", self)
        self.btn_ai_propose.setObjectName("btn_ai_propose")
        self.btn_ai_generate = QPushButton("AI Generate", self)
        self.btn_ai_generate.setObjectName("btn_ai_generate")
        self.btn_ai_optimize = QPushButton("AI Optimize", self)
        self.btn_ai_optimize.setObjectName("btn_ai_optimize")

        self.btn_ai_propose.clicked.connect(self._on_propose_clicked)
        self.btn_ai_generate.clicked.connect(self._on_generate_clicked)
        self.btn_ai_optimize.clicked.connect(self._on_optimize_clicked)

        action_row.addWidget(self.btn_ai_propose)
        action_row.addWidget(self.btn_ai_generate)
        action_row.addWidget(self.btn_ai_optimize)
        layout.addLayout(action_row)

        self.ai_review_box = QPlainTextEdit(self)
        self.ai_review_box.setObjectName("ai_review_box")
        self.ai_review_box.setReadOnly(True)
        self.ai_review_box.setPlaceholderText(
            "AI proposal diff, soft-constraint metrics, and validation verdict "
            "will appear here for your review..."
        )
        layout.addWidget(self.ai_review_box, 1)

        confirm_row = QHBoxLayout()
        self.btn_ai_confirm = QPushButton("Confirm && Apply", self)
        self.btn_ai_confirm.setObjectName("btn_ai_confirm")
        self.btn_ai_confirm.setEnabled(False)

        self.btn_ai_reject = QPushButton("Reject", self)
        self.btn_ai_reject.setObjectName("btn_ai_reject")

        self.btn_ai_confirm.clicked.connect(self._on_confirm_clicked)
        self.btn_ai_reject.clicked.connect(self._on_reject_clicked)

        confirm_row.addWidget(self.btn_ai_confirm)
        confirm_row.addWidget(self.btn_ai_reject)
        layout.addLayout(confirm_row)

    def set_services(
        self,
        service: SchedulerService,
        ai_service: AITimetableService | None = None,
    ) -> None:
        """Update bound services and clear any stale pending AI review."""
        self._service = service
        if ai_service is not None:
            self._ai_service = ai_service
        self._pending_review = None
        self.btn_ai_confirm.setEnabled(False)

    def set_ai_service(self, ai_service: AITimetableService) -> None:
        """Replace the active ``AITimetableService`` (e.g. after key change)."""
        self._ai_service = ai_service

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn in (
            self.btn_ai_propose,
            self.btn_ai_generate,
            self.btn_ai_optimize,
            self.btn_ai_reject,
        ):
            if shiboken6.isValid(btn):
                btn.setEnabled(not busy)
        if shiboken6.isValid(self.btn_ai_confirm):
            can_confirm = (
                not busy
                and self._pending_review is not None
                and self._pending_review.is_valid
                and len(self._pending_review.conflicts) == 0
            )
            self.btn_ai_confirm.setEnabled(can_confirm)

    def _format_review(self, review: AIReviewResult) -> str:
        verdict = "VALID (Ready to Confirm)" if review.is_valid else "INVALID (Blocked)"
        lines: list[str] = [
            f"Verdict: {verdict}",
            f"Mode: {review.mode} | Provider: {review.source}"
            + (" [Fallback]" if review.used_fallback else ""),
            f"Summary: {review.summary}",
            "",
            f"Proposed Changes ({len(review.proposals)}):",
        ]
        if not review.proposals:
            lines.append("  (none)")
        else:
            for prop in review.proposals:
                parts = [f"[{prop.action}]"]
                if prop.entry_id:
                    parts.append(f"entry={prop.entry_id}")
                if prop.target_slot_id:
                    parts.append(f"slot->{prop.target_slot_id}")
                if prop.target_room_id:
                    parts.append(f"room->{prop.target_room_id}")
                if prop.target_instructor_id:
                    parts.append(f"inst->{prop.target_instructor_id}")
                if prop.rationale:
                    parts.append(f"({prop.rationale})")
                lines.append("  - " + " ".join(parts))

        if review.before_metrics is not None or review.after_metrics is not None:
            lines.append("")
            lines.append("Soft Metrics:")
            if review.before_metrics is not None:
                bm = review.before_metrics
                lines.append(
                    f"  Before: score={bm.total_score:.2f}, "
                    f"student_gap={bm.student_gap_minutes}m, "
                    f"jummah={bm.jummah_violations}, "
                    f"prefs={bm.preference_matches}"
                )
            if review.after_metrics is not None:
                am = review.after_metrics
                lines.append(
                    f"  After:  score={am.total_score:.2f}, "
                    f"student_gap={am.student_gap_minutes}m, "
                    f"jummah={am.jummah_violations}, "
                    f"prefs={am.preference_matches}"
                )

        if review.conflicts:
            lines.append("")
            lines.append(f"Hard Conflicts ({len(review.conflicts)}):")
            for c in review.conflicts:
                lines.append(f"  * [{c.constraint_id}] {c.message}")

        if review.warnings:
            lines.append("")
            lines.append(f"Warnings ({len(review.warnings)}):")
            for w in review.warnings:
                lines.append(f"  ! [{w.constraint_id}] {w.message}")

        return "\n".join(lines)

    def _run_async_review(
        self,
        fn_label: str,
        worker_fn: object,
    ) -> None:
        if self._busy or self._worker_manager.is_closing:
            return
        self._pending_review = None
        self._set_busy(True)
        self.status_message.emit(f"Running {fn_label}...")

        def _on_success(result: object) -> None:
            if not shiboken6.isValid(self):
                return
            if isinstance(result, AIReviewResult):
                self._pending_review = result
                self.ai_review_box.setPlainText(self._format_review(result))
                self.status_message.emit(result.summary)
            self._set_busy(False)

        def _on_error(err_msg: str) -> None:
            if not shiboken6.isValid(self):
                return
            self._pending_review = None
            self.ai_review_box.setPlainText(
                f"AI request failed safely (timetable unchanged):\n{err_msg}"
            )
            self.status_message.emit("AI proposal failed.")
            self._set_busy(False)

        self._worker_manager.submit(
            worker_fn,  # type: ignore[arg-type]
            on_success=_on_success,
            on_error=_on_error,
            owner=self,
        )

    def _on_propose_clicked(self) -> None:
        prompt = self.ai_prompt_input.text()
        tt_snapshot = self._service.timetable.clone()
        ds_snapshot = self._service.dataset.clone()
        ai_svc = self._ai_service

        self._run_async_review(
            "AI NL Edit Proposal",
            lambda: ai_svc.propose_nl_edit(prompt, tt_snapshot, ds_snapshot),
        )

    def _on_generate_clicked(self) -> None:
        preferences = self.ai_prompt_input.text().strip()
        ds_snapshot = self._service.dataset.clone()
        ai_svc = self._ai_service

        self._run_async_review(
            "AI Timetable Generation",
            lambda: ai_svc.propose_generated_timetable(ds_snapshot, preferences),
        )

    def _on_optimize_clicked(self) -> None:
        tt_snapshot = self._service.timetable.clone()
        ds_snapshot = self._service.dataset.clone()
        ai_svc = self._ai_service

        self._run_async_review(
            "AI Schedule Optimization",
            lambda: ai_svc.propose_optimizations(
                tt_snapshot, ds_snapshot, goal="minimize_gaps"
            ),
        )

    def _on_confirm_clicked(self) -> None:
        if self._pending_review is None:
            return
        try:
            self._ai_service.apply_reviewed_proposal(
                self._pending_review,
                self._service,
                user_confirmed=True,
            )
        except ValidationError as exc:
            details = "\n".join(
                f"[{c.constraint_id}] {c.message}" for c in exc.conflicts
            ) or str(exc)
            self._pending_review = None
            self.btn_ai_confirm.setEnabled(False)
            self.ai_review_box.setPlainText(
                f"Confirmation blocked by deterministic validator:\n{details}"
            )
            QMessageBox.warning(
                self,
                "Proposal Rejected by Validator",
                f"Timetable left untouched:\n\n{details}",
            )
            return
        except (TimetableError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Apply Failed", str(exc))
            return

        self._pending_review = None
        self.btn_ai_confirm.setEnabled(False)
        self.ai_review_box.setPlainText(
            "Confirmed proposal applied successfully via SchedulerService (undoable)."
        )
        self.status_message.emit("AI proposal applied.")
        self.proposal_applied.emit()

    def _on_reject_clicked(self) -> None:
        self._pending_review = None
        self.btn_ai_confirm.setEnabled(False)
        self.ai_review_box.setPlainText(
            "Proposal rejected. Active timetable remains unchanged."
        )
        self.status_message.emit("AI proposal rejected; timetable untouched.")


__all__ = ["AIPanelWidget"]
