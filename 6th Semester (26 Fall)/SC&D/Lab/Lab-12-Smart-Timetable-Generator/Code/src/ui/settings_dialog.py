"""AI Settings (masked Gemini key + Test Connection) and SchedulePolicy dialog."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
import shiboken6

from src.ai.providers import GeminiAIProvider
from src.ai.secrets_manager import SecretManager
from src.core.service import SchedulerService
from src.models.entities import SchedulePolicy, TermType

from .workers import WorkerManager


class SettingsDialog(QDialog):
    """Configures Gemini API credentials (masked) and ``SchedulePolicy`` flags."""

    settings_updated = Signal()

    def __init__(
        self,
        service: SchedulerService,
        secret_manager: SecretManager | None = None,
        config_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("settings_dialog")
        self.setWindowTitle("AI & Scheduling Policy Settings")
        self.setMinimumWidth(520)

        self._service = service
        self._secret_manager = secret_manager or SecretManager()
        self._config_path = config_path
        self._worker_manager = WorkerManager(self, max_threads=2)

        layout = QVBoxLayout(self)

        # --- Gemini API Credentials Section ---
        ai_group = QGroupBox("Gemini AI Configuration", self)
        ai_form = QFormLayout(ai_group)

        self.key_source_label = QLabel(ai_group)
        self.key_source_label.setWordWrap(True)
        ai_form.addRow("Key Status:", self.key_source_label)

        key_row = QHBoxLayout()
        self.api_key_input = QLineEdit(ai_group)
        self.api_key_input.setObjectName("gemini_api_key_input")
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText("Enter Gemini API key (stored 0600)")
        self.show_key_chk = QCheckBox("Show", ai_group)
        self.show_key_chk.toggled.connect(self._on_toggle_show_key)
        key_row.addWidget(self.api_key_input, 1)
        key_row.addWidget(self.show_key_chk)
        ai_form.addRow("API Key:", key_row)

        key_btns = QHBoxLayout()
        self.btn_save_key = QPushButton("Save Key", ai_group)
        self.btn_clear_key = QPushButton("Clear Key", ai_group)
        self.btn_test_conn = QPushButton("Test Connection", ai_group)
        self.btn_save_key.clicked.connect(self._on_save_key)
        self.btn_clear_key.clicked.connect(self._on_clear_key)
        self.btn_test_conn.clicked.connect(self._on_test_connection)
        key_btns.addWidget(self.btn_save_key)
        key_btns.addWidget(self.btn_clear_key)
        key_btns.addWidget(self.btn_test_conn)
        ai_form.addRow("", key_btns)

        self.conn_status_label = QLabel("Connection not tested yet.", ai_group)
        self.conn_status_label.setWordWrap(True)
        ai_form.addRow("Status:", self.conn_status_label)
        layout.addWidget(ai_group)

        # --- SchedulePolicy Section ---
        policy_group = QGroupBox("Scheduling && Validation Policy", self)
        policy_form = QFormLayout(policy_group)
        policy = service.dataset.policy

        self.chk_strict_sep = QCheckBox(
            "Strict lecture/lab room separation (disallow lectures in labs)",
            policy_group,
        )
        self.chk_strict_sep.setChecked(policy.strict_lecture_room_separation)

        self.chk_avoid_jummah = QCheckBox(
            "Avoid Friday Jummah prayer window",
            policy_group,
        )
        self.chk_avoid_jummah.setChecked(policy.avoid_friday_jummah)

        self.jummah_start_edit = QLineEdit(policy.jummah_start, policy_group)
        self.jummah_end_edit = QLineEdit(policy.jummah_end, policy_group)

        self.chk_placeholder_warn = QCheckBox(
            "Treat placeholder faculty (DT/TBC) overlaps as warnings",
            policy_group,
        )
        self.chk_placeholder_warn.setChecked(
            policy.treat_placeholder_faculty_as_warning
        )

        self.term_type_combo = QComboBox(policy_group)
        for tt in TermType:
            self.term_type_combo.addItem(tt.value, tt.value)
        for idx in range(self.term_type_combo.count()):
            if self.term_type_combo.itemData(idx) == policy.term_type.value:
                self.term_type_combo.setCurrentIndex(idx)
                break

        policy_form.addRow("", self.chk_strict_sep)
        policy_form.addRow("", self.chk_avoid_jummah)
        policy_form.addRow("Jummah Start (HH:MM):", self.jummah_start_edit)
        policy_form.addRow("Jummah End (HH:MM):", self.jummah_end_edit)
        policy_form.addRow("", self.chk_placeholder_warn)
        policy_form.addRow("Academic Term Type:", self.term_type_combo)
        layout.addWidget(policy_group)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        apply_btn = buttons.button(QDialogButtonBox.StandardButton.Apply)
        if apply_btn is not None:
            apply_btn.clicked.connect(self._apply_policy)
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._refresh_key_status()

    def _on_toggle_show_key(self, checked: bool) -> None:
        self.api_key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )

    def _refresh_key_status(self) -> None:
        env_key = os.environ.get("GEMINI_API_KEY", "").strip()
        resolved = self._secret_manager.get_gemini_api_key(
            config_path=self._config_path
        )
        if env_key:
            self.key_source_label.setText(
                "Configured via GEMINI_API_KEY environment variable (masked)."
            )
        elif resolved:
            self.key_source_label.setText(
                "Configured via .env or OS user config (0600, masked)."
            )
        else:
            self.key_source_label.setText(
                "Not configured (Offline LocalDeterministicAIProvider active)."
            )

    def _on_save_key(self) -> None:
        raw_key = self.api_key_input.text().strip()
        if not raw_key:
            QMessageBox.warning(
                self, "Invalid Key", "Please enter a non-empty Gemini API key."
            )
            return
        try:
            saved_path = self._secret_manager.save_gemini_api_key(
                raw_key, config_path=self._config_path
            )
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.warning(
                self,
                "Save Failed",
                self._secret_manager.redact_secrets(str(exc), [raw_key]),
            )
            return
        self.api_key_input.clear()
        self._refresh_key_status()
        self.conn_status_label.setText(
            f"API key saved securely to {saved_path}."
        )
        self.settings_updated.emit()

    def _on_clear_key(self) -> None:
        self._secret_manager.clear_gemini_api_key(config_path=self._config_path)
        self.api_key_input.clear()
        self._refresh_key_status()
        self.conn_status_label.setText(
            "Stored API key cleared. Offline local AI remains available."
        )
        self.settings_updated.emit()

    def _on_test_connection(self) -> None:
        typed = self.api_key_input.text().strip()
        active_key = typed or self._secret_manager.get_gemini_api_key(
            config_path=self._config_path
        )
        if not active_key:
            self.conn_status_label.setText(
                "No Gemini API key configured. Offline deterministic mode is ready."
            )
            return

        self.btn_test_conn.setEnabled(False)
        self.conn_status_label.setText("Testing Gemini API connection...")

        def _probe() -> tuple[bool, str]:
            provider = GeminiAIProvider(
                api_key=active_key,
                secret_manager=self._secret_manager,
            )
            return provider.test_connection()

        def _on_ok(res: object) -> None:
            if not shiboken6.isValid(self):
                return
            self.btn_test_conn.setEnabled(True)
            if isinstance(res, tuple) and len(res) == 2:
                ok, msg = bool(res[0]), str(res[1])
                safe_msg = self._secret_manager.redact_secrets(msg, [active_key])
                prefix = "Connected: " if ok else "Connection failed: "
                self.conn_status_label.setText(prefix + safe_msg)

        def _on_err(err: str) -> None:
            if not shiboken6.isValid(self):
                return
            self.btn_test_conn.setEnabled(True)
            safe_err = self._secret_manager.redact_secrets(err, [active_key])
            self.conn_status_label.setText(f"Connection failed: {safe_err}")

        self._worker_manager.submit(
            _probe,
            on_success=_on_ok,
            on_error=_on_err,
            owner=self,
            extra_secrets=(active_key,),
        )

    def _apply_policy(self) -> bool:
        try:
            new_policy = SchedulePolicy(
                strict_lecture_room_separation=self.chk_strict_sep.isChecked(),
                avoid_friday_jummah=self.chk_avoid_jummah.isChecked(),
                jummah_start=self.jummah_start_edit.text().strip(),
                jummah_end=self.jummah_end_edit.text().strip(),
                treat_placeholder_faculty_as_warning=(
                    self.chk_placeholder_warn.isChecked()
                ),
                term_type=TermType(str(self.term_type_combo.currentData())),
            )
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Invalid Policy", str(exc))
            return False

        self._service.dataset.policy = new_policy
        self.settings_updated.emit()
        return True

    def _on_ok(self) -> None:
        if self._apply_policy():
            self.accept()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._worker_manager.shutdown(timeout_ms=3000)
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._worker_manager.shutdown(timeout_ms=3000)
        super().done(result)


__all__ = ["SettingsDialog"]
