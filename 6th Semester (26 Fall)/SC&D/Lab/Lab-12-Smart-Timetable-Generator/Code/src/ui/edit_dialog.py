"""Validated manual timetable entry edit dialog."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from src.core.service import SchedulerService
from src.models.entities import Conflict, TimetableEntry
from src.models.errors import TimetableError, ValidationError


class EditEntryDialog(QDialog):
    """Modal dialog editing slot/room/instructor with live deterministic preview."""

    def __init__(
        self,
        service: SchedulerService,
        entry_id: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("edit_entry_dialog")
        self.setWindowTitle(f"Edit Timetable Entry - {entry_id}")
        self.setMinimumWidth(460)

        self._service = service
        self._entry_id = entry_id
        entry = service.timetable.get_entry(entry_id)
        if entry is None:
            raise ValueError(f"Entry {entry_id!r} not found.")
        self._entry = entry

        layout = QVBoxLayout(self)
        course = service.dataset.courses.get(entry.course_id)
        section = service.dataset.sections.get(entry.section_id)
        header = QLabel(
            f"<b>Entry:</b> {entry.entry_id}<br/>"
            f"<b>Course:</b> {entry.course_id} - "
            f"{course.title if course else entry.course_id}<br/>"
            f"<b>Section:</b> {entry.section_id} "
            f"({section.name if section else ''}, size={section.size if section else '?'})"
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        form = QFormLayout()
        self.slot_combo = QComboBox(self)
        for slot in service.dataset.sorted_time_slots():
            tag = " [LAB]" if slot.is_lab_slot else ""
            self.slot_combo.addItem(
                f"{slot.slot_id}: {slot.day} {slot.start_time}-{slot.end_time}{tag}",
                slot.slot_id,
            )
        self._select_data(self.slot_combo, entry.slot_id)
        form.addRow("Time Slot:", self.slot_combo)

        self.room_combo = QComboBox(self)
        for room_id in sorted(service.dataset.classrooms.keys()):
            room = service.dataset.classrooms[room_id]
            self.room_combo.addItem(
                f"{room.room_id} ({room.room_type.value}, cap={room.capacity})",
                room.room_id,
            )
        self._select_data(self.room_combo, entry.room_id)
        form.addRow("Classroom:", self.room_combo)

        self.instructor_combo = QComboBox(self)
        for inst_id in sorted(service.dataset.instructors.keys()):
            inst = service.dataset.instructors[inst_id]
            self.instructor_combo.addItem(
                f"{inst.instructor_id}: {inst.name} ({inst.initials or '--'})",
                inst.instructor_id,
            )
        self._select_data(self.instructor_combo, entry.instructor_id)
        form.addRow("Instructor:", self.instructor_combo)
        layout.addLayout(form)

        self.preview_label = QLabel(self)
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._on_save_clicked)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.slot_combo.currentIndexChanged.connect(self._update_preview)
        self.room_combo.currentIndexChanged.connect(self._update_preview)
        self.instructor_combo.currentIndexChanged.connect(self._update_preview)
        self._update_preview()

    @staticmethod
    def _select_data(combo: QComboBox, target_val: str) -> None:
        for idx in range(combo.count()):
            if combo.itemData(idx) == target_val:
                combo.setCurrentIndex(idx)
                return

    def _build_candidate(self) -> TimetableEntry:
        return TimetableEntry(
            entry_id=self._entry.entry_id,
            course_id=self._entry.course_id,
            instructor_id=str(self.instructor_combo.currentData()),
            room_id=str(self.room_combo.currentData()),
            section_id=self._entry.section_id,
            slot_id=str(self.slot_combo.currentData()),
        )

    def _preview_conflicts(self) -> list[Conflict]:
        candidate = self._build_candidate()
        cloned = self._service.timetable.clone()
        return self._service.validator.validate_candidate_entry(
            candidate,
            cloned,
            self._service.dataset,
            exclude_entry_id=self._entry_id,
        )

    def _update_preview(self) -> None:
        conflicts = self._preview_conflicts()
        errors = [c for c in conflicts if c.is_error]
        warnings = [c for c in conflicts if c.is_warning]
        if errors:
            lines = [f"[{c.constraint_id}] {c.message}" for c in errors]
            self.preview_label.setText(
                "<b>Conflict detected (save blocked):</b><br/>" + "<br/>".join(lines)
            )
            self.preview_label.setStyleSheet("color: #F64E60;")
        elif warnings:
            lines = [f"[{c.constraint_id}] {c.message}" for c in warnings]
            self.preview_label.setText(
                "<b>Valid (with warning):</b><br/>" + "<br/>".join(lines)
            )
            self.preview_label.setStyleSheet("color: #FFA800;")
        else:
            self.preview_label.setText("<b>Valid move:</b> 0 conflicts detected.")
            self.preview_label.setStyleSheet("color: #1BC5BD;")

    def _on_save_clicked(self) -> None:
        try:
            self._service.edit_entry(
                self._entry_id,
                new_slot_id=str(self.slot_combo.currentData()),
                new_room_id=str(self.room_combo.currentData()),
                new_instructor_id=str(self.instructor_combo.currentData()),
            )
        except ValidationError as exc:
            details = "\n".join(
                f"[{c.constraint_id}] {c.message}" for c in exc.conflicts
            ) or str(exc)
            QMessageBox.warning(
                self,
                "Constraint Violation",
                f"Cannot apply edit; active timetable left unchanged:\n\n{details}",
            )
            return
        except (TimetableError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Edit Failed", str(exc))
            return
        self.accept()


__all__ = ["EditEntryDialog"]
