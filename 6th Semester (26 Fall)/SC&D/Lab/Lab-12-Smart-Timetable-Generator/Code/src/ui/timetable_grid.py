"""Chronological Mon-Sat/Sun timetable grid widget with native lab spans & drag-drop."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QDragEnterEvent, QDragMoveEvent, QDropEvent, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from src.models.config import (
    DEFAULT_WORKING_DAYS,
    EDUSMARTZ_COLORS,
    UIT_BRAND_COLORS,
    WEEKDAYS_ORDER,
)
from src.models.entities import ScheduleDataset, TimeSlot, Timetable, TimetableEntry

_ENTRY_MIME_TYPE = "application/x-uit-timetable-entry"
_ROLE_ENTRY_ID = int(Qt.ItemDataRole.UserRole)
_ROLE_ENTRY_IDS = int(Qt.ItemDataRole.UserRole) + 1


class TimetableGridWidget(QTableWidget):
    """Chronological weekly schedule grid supporting 3-hr lab spans & drag-drop."""

    entry_edit_requested = Signal(str)
    entry_move_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("timetable_table")
        self._dataset: ScheduleDataset | None = None
        self._days: list[str] = list(DEFAULT_WORKING_DAYS)
        self._base_rows: list[tuple[int, int, str, str]] = []
        self._entry_slot_prefs: dict[str, tuple[bool, int]] = {}

        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)

        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)

        h_header = self.horizontalHeader()
        h_header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        v_header = self.verticalHeader()
        v_header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        v_header.setMinimumWidth(105)

        self.cellDoubleClicked.connect(self._on_cell_double_clicked)

    def _ordered_days(
        self,
        dataset: ScheduleDataset,
        entries: Sequence[TimetableEntry],
    ) -> list[str]:
        present: set[str] = set(dataset.working_days)
        for slot in dataset.time_slots.values():
            present.add(slot.day)
        for entry in entries:
            entry_slot = dataset.time_slots.get(entry.slot_id)
            if entry_slot is not None:
                present.add(entry_slot.day)
        ordered = [day for day in WEEKDAYS_ORDER if day in present]
        return ordered if ordered else list(DEFAULT_WORKING_DAYS)

    def _compute_base_rows(
        self,
        dataset: ScheduleDataset,
        entries: Sequence[TimetableEntry],
    ) -> list[tuple[int, int, str, str]]:
        intervals: dict[tuple[int, int], tuple[str, str]] = {}
        for slot in dataset.time_slots.values():
            intervals.setdefault(
                (slot.start_minutes, slot.end_minutes),
                (slot.start_time, slot.end_time),
            )
        for entry in entries:
            entry_slot = dataset.time_slots.get(entry.slot_id)
            if entry_slot is not None:
                intervals.setdefault(
                    (entry_slot.start_minutes, entry_slot.end_minutes),
                    (entry_slot.start_time, entry_slot.end_time),
                )

        if not intervals:
            return []

        all_keys = sorted(intervals.keys())
        base_keys: list[tuple[int, int]] = []
        for s1, e1 in all_keys:
            dur1 = e1 - s1
            overlapped_shorter = sum(
                1
                for s2, e2 in all_keys
                if (s2, e2) != (s1, e1)
                and (e2 - s2) < dur1
                and s1 < e2
                and s2 < e1
            )
            if overlapped_shorter < 2:
                base_keys.append((s1, e1))

        if not base_keys:
            base_keys = all_keys

        return [
            (s, e, intervals[(s, e)][0], intervals[(s, e)][1])
            for s, e in sorted(base_keys)
        ]

    def _covered_row_indices(self, slot: TimeSlot) -> list[int]:
        return [
            idx
            for idx, (rs, re, _, _) in enumerate(self._base_rows)
            if rs < slot.end_minutes and slot.start_minutes < re
        ]

    def _format_entries_text(
        self,
        entries: Sequence[TimetableEntry],
        dataset: ScheduleDataset,
        conflicted_entry_ids: set[str],
    ) -> str:
        blocks: list[str] = []
        for entry in entries:
            course = dataset.courses.get(entry.course_id)
            inst = dataset.instructors.get(entry.instructor_id)
            slot = dataset.time_slots.get(entry.slot_id)
            title = course.title if course is not None else entry.course_id
            inst_label = (
                inst.initials or inst.name
                if inst is not None
                else entry.instructor_id
            )
            lines = [f"{entry.course_id} - {title}"]
            lines.append(f"{inst_label} | {entry.room_id} | {entry.section_id}")
            if slot is not None and (slot.is_lab_slot or (course and course.requires_lab)):
                lines.append(f"[LAB {slot.start_time}-{slot.end_time}]")
            if entry.entry_id in conflicted_entry_ids:
                lines.append("[CONFLICT]")
            blocks.append("\n".join(lines))
        return "\n---\n".join(blocks)

    def refresh(
        self,
        dataset: ScheduleDataset,
        timetable: Timetable,
        entries: Sequence[TimetableEntry],
        *,
        conflicted_entry_ids: set[str] | None = None,
        theme: str = "light",
    ) -> None:
        """Rebuild the chronological grid and native lab row spans."""
        self._dataset = dataset
        self._entry_slot_prefs = {}
        conflicts_set = conflicted_entry_ids or set()
        self._days = self._ordered_days(dataset, entries)
        self._base_rows = self._compute_base_rows(dataset, entries)

        for entry in entries:
            course = dataset.courses.get(entry.course_id)
            ent_slot = dataset.time_slots.get(entry.slot_id)
            is_lab_entry = (
                course.requires_lab
                if course is not None
                else (ent_slot.is_lab_slot if ent_slot is not None else False)
            )
            expected_dur = (
                course.session_duration_minutes
                if course is not None
                else (ent_slot.duration_minutes if ent_slot is not None else 55)
            )
            self._entry_slot_prefs[entry.entry_id] = (is_lab_entry, expected_dur)

        self.clearSpans()
        self.clearContents()
        self.setColumnCount(len(self._days))
        self.setHorizontalHeaderLabels(self._days)

        if not self._base_rows:
            self.setRowCount(1)
            self.setVerticalHeaderLabels(["--"])
            for col in range(len(self._days)):
                self.setItem(0, col, self._make_free_item(theme))
            return

        self.setRowCount(len(self._base_rows))
        self.setVerticalHeaderLabels(
            [f"{st} - {et}" for _, _, st, et in self._base_rows]
        )

        # Group entries by day column
        col_entries: dict[int, list[tuple[TimetableEntry, TimeSlot, list[int]]]] = {
            c: [] for c in range(len(self._days))
        }
        day_to_col = {day: idx for idx, day in enumerate(self._days)}

        for entry in entries:
            entry_slot = dataset.time_slots.get(entry.slot_id)
            if entry_slot is None:
                continue
            col_idx = day_to_col.get(entry_slot.day)
            if col_idx is None:
                continue
            covered = self._covered_row_indices(entry_slot)
            if not covered:
                continue
            col_entries[col_idx].append((entry, entry_slot, covered))

        for col, day_items in col_entries.items():
            # Identify multi-row spans (e.g. 3-hr lab blocks) and merge overlapping spans
            raw_spans: list[tuple[int, int]] = []
            for _, slot, covered in day_items:
                if len(covered) >= 2 or slot.is_lab_slot:
                    if len(covered) >= 2:
                        raw_spans.append((min(covered), max(covered)))

            raw_spans.sort()
            merged_spans: list[tuple[int, int]] = []
            for r_start, r_end in raw_spans:
                if not merged_spans or r_start > merged_spans[-1][1]:
                    merged_spans.append((r_start, r_end))
                else:
                    prev_s, prev_e = merged_spans[-1]
                    merged_spans[-1] = (prev_s, max(prev_e, r_end))

            spanned_rows: set[int] = set()
            for r_start, r_end in merged_spans:
                for r in range(r_start, r_end + 1):
                    spanned_rows.add(r)
                span_entries = [
                    ent
                    for ent, _, cov in day_items
                    if any(r_start <= r <= r_end for r in cov)
                ]
                span_height = (r_end - r_start) + 1
                if span_height > 1:
                    self.setSpan(r_start, col, span_height, 1)
                if span_entries:
                    item = self._make_populated_item(
                        span_entries, dataset, conflicts_set, theme
                    )
                else:
                    item = self._make_free_item(theme)
                self.setItem(r_start, col, item)

            for r_idx in range(len(self._base_rows)):
                if r_idx in spanned_rows:
                    continue
                row_entries = [
                    ent for ent, _, cov in day_items if r_idx in cov
                ]
                if row_entries:
                    self.setItem(
                        r_idx,
                        col,
                        self._make_populated_item(
                            row_entries, dataset, conflicts_set, theme
                        ),
                    )
                else:
                    self.setItem(r_idx, col, self._make_free_item(theme))

        self.resizeRowsToContents()

    def _make_free_item(self, theme: str) -> QTableWidgetItem:
        item = QTableWidgetItem("Free")
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        font = QFont()
        font.setItalic(True)
        item.setFont(font)
        muted = (
            EDUSMARTZ_COLORS["text_muted_dark"]
            if theme == "dark"
            else EDUSMARTZ_COLORS["text_muted_light"]
        )
        item.setForeground(QBrush(QColor(muted)))
        item.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsDropEnabled
        )
        return item

    def _make_populated_item(
        self,
        entries: Sequence[TimetableEntry],
        dataset: ScheduleDataset,
        conflicted_entry_ids: set[str],
        theme: str,
    ) -> QTableWidgetItem:
        text = self._format_entries_text(entries, dataset, conflicted_entry_ids)
        item = QTableWidgetItem(text)
        item.setTextAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        entry_ids = [ent.entry_id for ent in entries]
        item.setData(_ROLE_ENTRY_ID, entry_ids[0])
        item.setData(_ROLE_ENTRY_IDS, entry_ids)

        has_conflict = any(eid in conflicted_entry_ids for eid in entry_ids)
        is_lab = any(
            (
                (course := dataset.courses.get(e.course_id)) is not None
                and course.requires_lab
            )
            or (
                (slot := dataset.time_slots.get(e.slot_id)) is not None
                and slot.is_lab_slot
            )
            for e in entries
        )

        if has_conflict:
            bg = QColor("#4A1E26") if theme == "dark" else QColor("#FDE8EC")
            fg = QColor("#FF9EAA") if theme == "dark" else QColor("#890C25")
        elif is_lab:
            bg = QColor("#1D334A") if theme == "dark" else QColor("#EBF5FF")
            fg = QColor("#CBE4FF") if theme == "dark" else QColor(UIT_BRAND_COLORS["deep_blue"])
        else:
            bg = QColor("#1F3835") if theme == "dark" else QColor("#ECFDF9")
            fg = QColor("#C6F6EC") if theme == "dark" else QColor("#0E4E4A")

        item.setBackground(QBrush(bg))
        item.setForeground(QBrush(fg))
        item.setToolTip(text)
        item.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsDragEnabled
            | Qt.ItemFlag.ItemIsDropEnabled
        )
        return item

    def get_selected_entry_id(self) -> str | None:
        """Return the ``entry_id`` of the currently selected cell, if any."""
        current: QTableWidgetItem | None = self.currentItem()
        if current is not None:
            val = current.data(_ROLE_ENTRY_ID)
            if isinstance(val, str) and val:
                return val
        return None

    def _on_cell_double_clicked(self, row: int, col: int) -> None:
        cell_item: QTableWidgetItem | None = self.item(row, col)
        if cell_item is not None:
            entry_id = cell_item.data(_ROLE_ENTRY_ID)
            if isinstance(entry_id, str) and entry_id:
                self.entry_edit_requested.emit(entry_id)

    def startDrag(self, supportedActions: Qt.DropAction) -> None:  # noqa: N802
        current: QTableWidgetItem | None = self.currentItem()
        if current is not None:
            entry_id = current.data(_ROLE_ENTRY_ID)
            if isinstance(entry_id, str) and entry_id:
                mime = QMimeData()
                mime.setData(_ENTRY_MIME_TYPE, entry_id.encode("utf-8"))
                drag = QDrag(self)
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_ENTRY_MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_ENTRY_MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if not event.mimeData().hasFormat(_ENTRY_MIME_TYPE) or self._dataset is None:
            event.ignore()
            return

        raw_bytes = bytes(event.mimeData().data(_ENTRY_MIME_TYPE).data())
        entry_id = raw_bytes.decode("utf-8", errors="ignore").strip()
        index = self.indexAt(event.position().toPoint())
        if not entry_id or not index.isValid():
            event.ignore()
            return

        row = index.row()
        col = index.column()
        if not (0 <= col < len(self._days)) or not (0 <= row < len(self._base_rows)):
            event.ignore()
            return

        target_day = self._days[col]
        row_start, row_end, _, _ = self._base_rows[row]
        matching_slots = [
            slot
            for slot in self._dataset.sorted_time_slots()
            if slot.day == target_day
            and slot.start_minutes == row_start
        ]
        if not matching_slots:
            matching_slots = [
                slot
                for slot in self._dataset.sorted_time_slots()
                if slot.day == target_day
                and slot.start_minutes < row_end
                and row_start < slot.end_minutes
            ]

        if not matching_slots:
            event.ignore()
            return

        # Prefer matching lab vs lecture slot and duration when available
        if entry_id in self._entry_slot_prefs:
            is_lab_entry, expected_dur = self._entry_slot_prefs[entry_id]
            matching_slots.sort(
                key=lambda s: (
                    0 if s.is_lab_slot == is_lab_entry else 1,
                    0 if s.duration_minutes == expected_dur else 1,
                    abs(s.duration_minutes - expected_dur),
                    s.slot_id,
                )
            )
        chosen_slot = matching_slots[0]
        event.acceptProposedAction()
        self.entry_move_requested.emit(entry_id, chosen_slot.slot_id)


__all__ = ["TimetableGridWidget"]
