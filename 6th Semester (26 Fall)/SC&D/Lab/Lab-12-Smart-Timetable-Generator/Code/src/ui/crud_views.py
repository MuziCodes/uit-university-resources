"""Dynamic CRUD workspace for Courses, Instructors (+Availability), Rooms, Sections & Slots."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.service import SchedulerService
from src.models.config import (
    DEFAULT_BUILDING,
    LAB12_BASELINE_SLOT_PRESETS,
    UIT_LAB_SLOT_PRESETS,
    UIT_LECTURE_SLOT_PRESETS,
    WEEKDAYS_ORDER,
)
from src.models.entities import (
    Classroom,
    Course,
    Instructor,
    RoomType,
    StudentSection,
    TimeSlot,
)
from src.models.errors import TimetableError

_DAY_CODES: dict[str, str] = {
    "Monday": "MON",
    "Tuesday": "TUE",
    "Wednesday": "WED",
    "Thursday": "THU",
    "Friday": "FRI",
    "Saturday": "SAT",
    "Sunday": "SUN",
}


class CrudWorkspaceWidget(QWidget):
    """Tab-based live CRUD workspace synced with ``SchedulerService.dataset``."""

    dataset_changed = Signal()

    def __init__(
        self,
        service: SchedulerService,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("crud_workspace")
        self._service = service

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("crud_subtabs")
        layout.addWidget(self.tabs)

        self._build_courses_tab()
        self._build_instructors_tab()
        self._build_classrooms_tab()
        self._build_sections_tab()
        self._build_slots_days_tab()

        self.refresh_all()

    def set_service(self, service: SchedulerService) -> None:
        """Bind a new ``SchedulerService`` and refresh all CRUD tables/combos."""
        self._service = service
        self.refresh_all()

    def refresh_all(self) -> None:
        """Re-populate all CRUD tables and foreign-key dropdowns from dataset."""
        self._refresh_courses_tab()
        self._refresh_instructors_tab()
        self._refresh_classrooms_tab()
        self._refresh_sections_tab()
        self._refresh_slots_days_tab()

    def _emit_changed(self) -> None:
        self.refresh_all()
        self.dataset_changed.emit()

    def _show_error(self, title: str, exc: Exception) -> None:
        QMessageBox.warning(self, title, str(exc))

    # ------------------------------------------------------------------
    # 1. Courses CRUD Tab (FR-01)
    # ------------------------------------------------------------------
    def _build_courses_tab(self) -> None:
        tab = QWidget(self)
        tab.setObjectName("crud_courses_tab")
        outer = QHBoxLayout(tab)

        self.courses_table = QTableWidget(0, 7, tab)
        self.courses_table.setObjectName("crud_courses_table")
        self.courses_table.setHorizontalHeaderLabels(
            ["Course ID", "Title", "Instructor", "Section", "Sessions", "T+P", "Lab?"]
        )
        self.courses_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.courses_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.courses_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.courses_table.itemSelectionChanged.connect(self._on_course_selected)
        outer.addWidget(self.courses_table, 3)

        box = QGroupBox("Course Details", tab)
        form = QFormLayout(box)

        self.course_id_edit = QLineEdit(box)
        self.course_title_edit = QLineEdit(box)
        self.course_inst_combo = QComboBox(box)
        self.course_sec_combo = QComboBox(box)
        self.course_sessions_spin = QSpinBox(box)
        self.course_sessions_spin.setRange(1, 20)
        self.course_sessions_spin.setValue(3)
        self.course_theory_spin = QSpinBox(box)
        self.course_theory_spin.setRange(0, 10)
        self.course_theory_spin.setValue(3)
        self.course_lab_spin = QSpinBox(box)
        self.course_lab_spin.setRange(0, 10)
        self.course_lab_spin.setValue(0)
        self.course_dur_spin = QSpinBox(box)
        self.course_dur_spin.setRange(15, 360)
        self.course_dur_spin.setValue(55)
        self.course_requires_lab_chk = QCheckBox("Requires Laboratory", box)

        form.addRow("Course ID:", self.course_id_edit)
        form.addRow("Title:", self.course_title_edit)
        form.addRow("Instructor:", self.course_inst_combo)
        form.addRow("Section:", self.course_sec_combo)
        form.addRow("Weekly Sessions:", self.course_sessions_spin)
        form.addRow("Theory Credits:", self.course_theory_spin)
        form.addRow("Lab Credits:", self.course_lab_spin)
        form.addRow("Duration (min):", self.course_dur_spin)
        form.addRow("", self.course_requires_lab_chk)

        btn_row = QHBoxLayout()
        self.btn_course_add = QPushButton("Add", box)
        self.btn_course_update = QPushButton("Update", box)
        self.btn_course_remove = QPushButton("Remove", box)
        self.btn_course_add.clicked.connect(self._add_course)
        self.btn_course_update.clicked.connect(self._update_course)
        self.btn_course_remove.clicked.connect(self._remove_course)
        btn_row.addWidget(self.btn_course_add)
        btn_row.addWidget(self.btn_course_update)
        btn_row.addWidget(self.btn_course_remove)
        form.addRow(btn_row)

        outer.addWidget(box, 2)
        self.tabs.addTab(tab, "Courses")

    def _refresh_courses_tab(self) -> None:
        ds = self._service.dataset
        prev_inst = self.course_inst_combo.currentData()
        prev_sec = self.course_sec_combo.currentData()

        self.course_inst_combo.clear()
        for iid in sorted(ds.instructors.keys()):
            inst = ds.instructors[iid]
            self.course_inst_combo.addItem(f"{iid} - {inst.name}", iid)
        self._select_combo_data(self.course_inst_combo, prev_inst)

        self.course_sec_combo.clear()
        for sid in sorted(ds.sections.keys()):
            sec = ds.sections[sid]
            self.course_sec_combo.addItem(f"{sid} - {sec.name}", sid)
        self._select_combo_data(self.course_sec_combo, prev_sec)

        courses = [ds.courses[cid] for cid in sorted(ds.courses.keys())]
        self.courses_table.setRowCount(len(courses))
        for r, c in enumerate(courses):
            vals = (
                c.course_id,
                c.title,
                c.instructor_id,
                c.section_id,
                str(c.weekly_sessions),
                c.credit_hours_label,
                "Yes" if c.requires_lab else "No",
            )
            for col, val in enumerate(vals):
                self.courses_table.setItem(r, col, QTableWidgetItem(val))

    def _on_course_selected(self) -> None:
        row = self.courses_table.currentRow()
        if row < 0:
            return
        item = self.courses_table.item(row, 0)
        if item is None:
            return
        course = self._service.dataset.courses.get(item.text())
        if course is None:
            return
        self.course_id_edit.setText(course.course_id)
        self.course_title_edit.setText(course.title)
        self._select_combo_data(self.course_inst_combo, course.instructor_id)
        self._select_combo_data(self.course_sec_combo, course.section_id)
        self.course_sessions_spin.setValue(course.weekly_sessions)
        self.course_theory_spin.setValue(course.theory_credits)
        self.course_lab_spin.setValue(course.lab_credits)
        self.course_dur_spin.setValue(course.session_duration_minutes)
        self.course_requires_lab_chk.setChecked(course.requires_lab)

    def _read_course_form(self) -> Course:
        inst_id = self.course_inst_combo.currentData()
        sec_id = self.course_sec_combo.currentData()
        return Course(
            course_id=self.course_id_edit.text(),
            title=self.course_title_edit.text(),
            instructor_id=str(inst_id or ""),
            section_id=str(sec_id or ""),
            weekly_sessions=self.course_sessions_spin.value(),
            requires_lab=self.course_requires_lab_chk.isChecked(),
            theory_credits=self.course_theory_spin.value(),
            lab_credits=self.course_lab_spin.value(),
            session_duration_minutes=self.course_dur_spin.value(),
        )

    def _add_course(self) -> None:
        try:
            course = self._read_course_form()
            self._service.dataset.add_course(course, validate_refs=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Add Course Failed", exc)

    def _update_course(self) -> None:
        try:
            course = self._read_course_form()
            self._service.dataset.update_course(course, validate_refs=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Update Course Failed", exc)

    def _remove_course(self) -> None:
        try:
            cid = self.course_id_edit.text().strip()
            self._service.dataset.remove_course(cid)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Remove Course Failed", exc)

    # ------------------------------------------------------------------
    # 2. Instructors CRUD + Availability Matrix Tab (FR-02)
    # ------------------------------------------------------------------
    def _build_instructors_tab(self) -> None:
        tab = QWidget(self)
        tab.setObjectName("crud_instructors_tab")
        outer = QVBoxLayout(tab)

        splitter = QSplitter(Qt.Orientation.Horizontal, tab)
        outer.addWidget(splitter)

        self.instructors_table = QTableWidget(0, 6, splitter)
        self.instructors_table.setObjectName("crud_instructors_table")
        self.instructors_table.setHorizontalHeaderLabels(
            ["ID", "Name", "Initials", "Department", "Avail Slots", "Placeholder"]
        )
        self.instructors_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.instructors_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.instructors_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.instructors_table.itemSelectionChanged.connect(
            self._on_instructor_selected
        )

        right = QWidget(splitter)
        right_layout = QVBoxLayout(right)

        form_box = QGroupBox("Instructor Details", right)
        form = QFormLayout(form_box)
        self.inst_id_edit = QLineEdit(form_box)
        self.inst_name_edit = QLineEdit(form_box)
        self.inst_initials_edit = QLineEdit(form_box)
        self.inst_dept_edit = QLineEdit(form_box)
        self.inst_placeholder_chk = QCheckBox("Placeholder Faculty (DT/TBC)", form_box)

        form.addRow("Instructor ID:", self.inst_id_edit)
        form.addRow("Full Name:", self.inst_name_edit)
        form.addRow("Initials:", self.inst_initials_edit)
        form.addRow("Department:", self.inst_dept_edit)
        form.addRow("", self.inst_placeholder_chk)

        btn_row = QHBoxLayout()
        self.btn_inst_add = QPushButton("Add", form_box)
        self.btn_inst_update = QPushButton("Update", form_box)
        self.btn_inst_remove = QPushButton("Remove", form_box)
        self.btn_inst_add.clicked.connect(self._add_instructor)
        self.btn_inst_update.clicked.connect(self._update_instructor)
        self.btn_inst_remove.clicked.connect(self._remove_instructor)
        btn_row.addWidget(self.btn_inst_add)
        btn_row.addWidget(self.btn_inst_update)
        btn_row.addWidget(self.btn_inst_remove)
        form.addRow(btn_row)
        right_layout.addWidget(form_box)

        avail_box = QGroupBox("Interactive Availability Matrix", right)
        avail_layout = QVBoxLayout(avail_box)
        quick_row = QHBoxLayout()
        btn_all_avail = QPushButton("Select All Slots", avail_box)
        btn_clear_avail = QPushButton("Clear All Slots", avail_box)
        btn_all_avail.clicked.connect(lambda: self._set_all_availability(True))
        btn_clear_avail.clicked.connect(lambda: self._set_all_availability(False))
        quick_row.addWidget(btn_all_avail)
        quick_row.addWidget(btn_clear_avail)
        quick_row.addStretch(1)
        avail_layout.addLayout(quick_row)

        self.availability_matrix = QTableWidget(0, 0, avail_box)
        self.availability_matrix.setObjectName("instructor_availability_matrix")
        self.availability_matrix.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.availability_matrix.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        avail_layout.addWidget(self.availability_matrix)
        right_layout.addWidget(avail_box)

        splitter.setSizes([380, 520])
        self.tabs.addTab(tab, "Instructors && Availability")

    def _refresh_instructors_tab(self) -> None:
        ds = self._service.dataset
        instructors = [ds.instructors[iid] for iid in sorted(ds.instructors.keys())]
        self.instructors_table.setRowCount(len(instructors))
        for r, inst in enumerate(instructors):
            vals = (
                inst.instructor_id,
                inst.name,
                inst.initials,
                inst.department,
                str(len(inst.available_slot_ids)),
                "Yes" if inst.is_placeholder else "No",
            )
            for col, val in enumerate(vals):
                self.instructors_table.setItem(r, col, QTableWidgetItem(val))

        selected_inst = ds.instructors.get(self.inst_id_edit.text().strip())
        self._rebuild_availability_matrix(selected_inst)

    def _rebuild_availability_matrix(self, instructor: Instructor | None) -> None:
        ds = self._service.dataset
        slots = ds.sorted_time_slots()
        days = [
            d
            for d in WEEKDAYS_ORDER
            if d in ds.working_days or any(s.day == d for s in slots)
        ]
        windows = sorted(
            {(s.start_minutes, s.end_minutes, s.start_time, s.end_time) for s in slots}
        )

        self.availability_matrix.clear()
        self.availability_matrix.setColumnCount(len(days))
        self.availability_matrix.setHorizontalHeaderLabels(days)
        self.availability_matrix.setRowCount(len(windows))
        self.availability_matrix.setVerticalHeaderLabels(
            [f"{st}-{et}" for _, _, st, et in windows]
        )

        slot_lookup: dict[tuple[str, int, int], list[TimeSlot]] = {}
        for s in slots:
            slot_lookup.setdefault(
                (s.day, s.start_minutes, s.end_minutes), []
            ).append(s)

        avail_set = set(instructor.available_slot_ids) if instructor else set()
        for r, (sm, em, _, _) in enumerate(windows):
            for c, day in enumerate(days):
                matching = slot_lookup.get((day, sm, em), [])
                if not matching:
                    na_item = QTableWidgetItem("--")
                    na_item.setFlags(Qt.ItemFlag.NoItemFlags)
                    na_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.availability_matrix.setItem(r, c, na_item)
                    continue
                slot_ids = [s.slot_id for s in matching]
                label = "/".join(slot_ids)
                item = QTableWidgetItem(label)
                item.setData(int(Qt.ItemDataRole.UserRole), slot_ids)
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                is_checked = (
                    all(sid in avail_set for sid in slot_ids)
                    if instructor is not None
                    else True
                )
                item.setCheckState(
                    Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked
                )
                self.availability_matrix.setItem(r, c, item)

    def _set_all_availability(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for r in range(self.availability_matrix.rowCount()):
            for c in range(self.availability_matrix.columnCount()):
                item = self.availability_matrix.item(r, c)
                if item is not None and (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                    item.setCheckState(state)

    def _collect_checked_slot_ids(self) -> list[str]:
        selected: list[str] = []
        for r in range(self.availability_matrix.rowCount()):
            for c in range(self.availability_matrix.columnCount()):
                item = self.availability_matrix.item(r, c)
                if (
                    item is not None
                    and (item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
                    and item.checkState() == Qt.CheckState.Checked
                ):
                    slot_ids = item.data(int(Qt.ItemDataRole.UserRole))
                    if isinstance(slot_ids, list):
                        for sid in slot_ids:
                            if sid not in selected:
                                selected.append(str(sid))
        return selected

    def _on_instructor_selected(self) -> None:
        row = self.instructors_table.currentRow()
        if row < 0:
            return
        item = self.instructors_table.item(row, 0)
        if item is None:
            return
        inst = self._service.dataset.instructors.get(item.text())
        if inst is None:
            return
        self.inst_id_edit.setText(inst.instructor_id)
        self.inst_name_edit.setText(inst.name)
        self.inst_initials_edit.setText(inst.initials)
        self.inst_dept_edit.setText(inst.department)
        self.inst_placeholder_chk.setChecked(inst.is_placeholder)
        self._rebuild_availability_matrix(inst)

    def _read_instructor_form(self, *, preserve_prefs: bool = True) -> Instructor:
        iid = self.inst_id_edit.text().strip()
        existing = self._service.dataset.instructors.get(iid)
        avail_ids = self._collect_checked_slot_ids()
        pref_ids = (
            [sid for sid in existing.preferred_slot_ids if sid in self._service.dataset.time_slots]
            if (preserve_prefs and existing is not None)
            else []
        )
        return Instructor(
            instructor_id=self.inst_id_edit.text(),
            name=self.inst_name_edit.text(),
            available_slot_ids=avail_ids,
            initials=self.inst_initials_edit.text(),
            department=self.inst_dept_edit.text(),
            preferred_slot_ids=pref_ids,
            is_placeholder=self.inst_placeholder_chk.isChecked(),
        )

    def _add_instructor(self) -> None:
        try:
            inst = self._read_instructor_form(preserve_prefs=False)
            self._service.dataset.add_instructor(inst, validate_refs=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Add Instructor Failed", exc)

    def _update_instructor(self) -> None:
        try:
            inst = self._read_instructor_form(preserve_prefs=True)
            self._service.dataset.update_instructor(inst, validate_refs=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Update Instructor Failed", exc)

    def _remove_instructor(self) -> None:
        try:
            iid = self.inst_id_edit.text().strip()
            self._service.dataset.remove_instructor(iid, check_references=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Remove Instructor Failed", exc)

    # ------------------------------------------------------------------
    # 3. Classrooms CRUD Tab (FR-03)
    # ------------------------------------------------------------------
    def _build_classrooms_tab(self) -> None:
        tab = QWidget(self)
        tab.setObjectName("crud_classrooms_tab")
        outer = QHBoxLayout(tab)

        self.classrooms_table = QTableWidget(0, 5, tab)
        self.classrooms_table.setObjectName("crud_classrooms_table")
        self.classrooms_table.setHorizontalHeaderLabels(
            ["Room ID", "Name", "Capacity", "Type", "Building"]
        )
        self.classrooms_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.classrooms_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.classrooms_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.classrooms_table.itemSelectionChanged.connect(
            self._on_classroom_selected
        )
        outer.addWidget(self.classrooms_table, 3)

        box = QGroupBox("Classroom Details", tab)
        form = QFormLayout(box)
        self.room_id_edit = QLineEdit(box)
        self.room_name_edit = QLineEdit(box)
        self.room_cap_spin = QSpinBox(box)
        self.room_cap_spin.setRange(1, 1000)
        self.room_cap_spin.setValue(50)
        self.room_type_combo = QComboBox(box)
        for rt in RoomType:
            self.room_type_combo.addItem(rt.value, rt.value)
        self.room_building_edit = QLineEdit(DEFAULT_BUILDING, box)

        form.addRow("Room ID:", self.room_id_edit)
        form.addRow("Name:", self.room_name_edit)
        form.addRow("Capacity:", self.room_cap_spin)
        form.addRow("Room Type:", self.room_type_combo)
        form.addRow("Building:", self.room_building_edit)

        btn_row = QHBoxLayout()
        self.btn_room_add = QPushButton("Add", box)
        self.btn_room_update = QPushButton("Update", box)
        self.btn_room_remove = QPushButton("Remove", box)
        self.btn_room_add.clicked.connect(self._add_classroom)
        self.btn_room_update.clicked.connect(self._update_classroom)
        self.btn_room_remove.clicked.connect(self._remove_classroom)
        btn_row.addWidget(self.btn_room_add)
        btn_row.addWidget(self.btn_room_update)
        btn_row.addWidget(self.btn_room_remove)
        form.addRow(btn_row)

        outer.addWidget(box, 2)
        self.tabs.addTab(tab, "Classrooms")

    def _refresh_classrooms_tab(self) -> None:
        ds = self._service.dataset
        rooms = [ds.classrooms[rid] for rid in sorted(ds.classrooms.keys())]
        self.classrooms_table.setRowCount(len(rooms))
        for r, room in enumerate(rooms):
            vals = (
                room.room_id,
                room.name,
                str(room.capacity),
                room.room_type.value,
                room.building,
            )
            for col, val in enumerate(vals):
                self.classrooms_table.setItem(r, col, QTableWidgetItem(val))

    def _on_classroom_selected(self) -> None:
        row = self.classrooms_table.currentRow()
        if row < 0:
            return
        item = self.classrooms_table.item(row, 0)
        if item is None:
            return
        room = self._service.dataset.classrooms.get(item.text())
        if room is None:
            return
        self.room_id_edit.setText(room.room_id)
        self.room_name_edit.setText(room.name)
        self.room_cap_spin.setValue(room.capacity)
        self._select_combo_data(self.room_type_combo, room.room_type.value)
        self.room_building_edit.setText(room.building)

    def _read_classroom_form(self) -> Classroom:
        return Classroom(
            room_id=self.room_id_edit.text(),
            capacity=self.room_cap_spin.value(),
            room_type=RoomType(str(self.room_type_combo.currentData())),
            name=self.room_name_edit.text(),
            building=self.room_building_edit.text(),
        )

    def _add_classroom(self) -> None:
        try:
            self._service.dataset.add_classroom(self._read_classroom_form())
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Add Classroom Failed", exc)

    def _update_classroom(self) -> None:
        try:
            self._service.dataset.update_classroom(self._read_classroom_form())
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Update Classroom Failed", exc)

    def _remove_classroom(self) -> None:
        try:
            rid = self.room_id_edit.text().strip()
            self._service.dataset.remove_classroom(rid)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Remove Classroom Failed", exc)

    # ------------------------------------------------------------------
    # 4. Sections CRUD Tab (FR-10)
    # ------------------------------------------------------------------
    def _build_sections_tab(self) -> None:
        tab = QWidget(self)
        tab.setObjectName("crud_sections_tab")
        outer = QHBoxLayout(tab)

        self.sections_table = QTableWidget(0, 6, tab)
        self.sections_table.setObjectName("crud_sections_table")
        self.sections_table.setHorizontalHeaderLabels(
            ["Section ID", "Name", "Size", "Program", "Semester", "Batch"]
        )
        self.sections_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.sections_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.sections_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.sections_table.itemSelectionChanged.connect(self._on_section_selected)
        outer.addWidget(self.sections_table, 3)

        box = QGroupBox("Student Section Details", tab)
        form = QFormLayout(box)
        self.sec_id_edit = QLineEdit(box)
        self.sec_name_edit = QLineEdit(box)
        self.sec_size_spin = QSpinBox(box)
        self.sec_size_spin.setRange(1, 500)
        self.sec_size_spin.setValue(40)
        self.sec_program_edit = QLineEdit(box)
        self.sec_semester_edit = QLineEdit(box)
        self.sec_batch_edit = QLineEdit(box)

        form.addRow("Section ID:", self.sec_id_edit)
        form.addRow("Name:", self.sec_name_edit)
        form.addRow("Size:", self.sec_size_spin)
        form.addRow("Program:", self.sec_program_edit)
        form.addRow("Semester:", self.sec_semester_edit)
        form.addRow("Batch:", self.sec_batch_edit)

        btn_row = QHBoxLayout()
        self.btn_sec_add = QPushButton("Add", box)
        self.btn_sec_update = QPushButton("Update", box)
        self.btn_sec_remove = QPushButton("Remove", box)
        self.btn_sec_add.clicked.connect(self._add_section)
        self.btn_sec_update.clicked.connect(self._update_section)
        self.btn_sec_remove.clicked.connect(self._remove_section)
        btn_row.addWidget(self.btn_sec_add)
        btn_row.addWidget(self.btn_sec_update)
        btn_row.addWidget(self.btn_sec_remove)
        form.addRow(btn_row)

        outer.addWidget(box, 2)
        self.tabs.addTab(tab, "Sections")

    def _refresh_sections_tab(self) -> None:
        ds = self._service.dataset
        sections = [ds.sections[sid] for sid in sorted(ds.sections.keys())]
        self.sections_table.setRowCount(len(sections))
        for r, sec in enumerate(sections):
            vals = (
                sec.section_id,
                sec.name,
                str(sec.size),
                sec.program,
                sec.semester,
                sec.batch,
            )
            for col, val in enumerate(vals):
                self.sections_table.setItem(r, col, QTableWidgetItem(val))

    def _on_section_selected(self) -> None:
        row = self.sections_table.currentRow()
        if row < 0:
            return
        item = self.sections_table.item(row, 0)
        if item is None:
            return
        sec = self._service.dataset.sections.get(item.text())
        if sec is None:
            return
        self.sec_id_edit.setText(sec.section_id)
        self.sec_name_edit.setText(sec.name)
        self.sec_size_spin.setValue(sec.size)
        self.sec_program_edit.setText(sec.program)
        self.sec_semester_edit.setText(sec.semester)
        self.sec_batch_edit.setText(sec.batch)

    def _read_section_form(self) -> StudentSection:
        return StudentSection(
            section_id=self.sec_id_edit.text(),
            name=self.sec_name_edit.text(),
            size=self.sec_size_spin.value(),
            program=self.sec_program_edit.text(),
            semester=self.sec_semester_edit.text(),
            batch=self.sec_batch_edit.text(),
        )

    def _add_section(self) -> None:
        try:
            self._service.dataset.add_section(self._read_section_form())
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Add Section Failed", exc)

    def _update_section(self) -> None:
        try:
            self._service.dataset.update_section(self._read_section_form())
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Update Section Failed", exc)

    def _remove_section(self) -> None:
        try:
            sid = self.sec_id_edit.text().strip()
            self._service.dataset.remove_section(sid, check_references=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Remove Section Failed", exc)

    # ------------------------------------------------------------------
    # 5. Working Days & Time Slots CRUD Tab (FR-04)
    # ------------------------------------------------------------------
    def _build_slots_days_tab(self) -> None:
        tab = QWidget(self)
        tab.setObjectName("crud_slots_tab")
        outer = QVBoxLayout(tab)

        days_box = QGroupBox("Active Working Days", tab)
        days_row = QHBoxLayout(days_box)
        self.day_checkboxes: dict[str, QCheckBox] = {}
        for day in WEEKDAYS_ORDER:
            chk = QCheckBox(day, days_box)
            self.day_checkboxes[day] = chk
            days_row.addWidget(chk)
        btn_apply_days = QPushButton("Apply Working Days", days_box)
        btn_apply_days.clicked.connect(self._apply_working_days)
        days_row.addWidget(btn_apply_days)
        outer.addWidget(days_box)

        content = QHBoxLayout()
        outer.addLayout(content)

        self.slots_table = QTableWidget(0, 5, tab)
        self.slots_table.setObjectName("crud_slots_table")
        self.slots_table.setHorizontalHeaderLabels(
            ["Slot ID", "Day", "Start", "End", "Lab Slot?"]
        )
        self.slots_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.slots_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.slots_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.slots_table.itemSelectionChanged.connect(self._on_slot_selected)
        content.addWidget(self.slots_table, 3)

        box = QGroupBox("Time Slot Details", tab)
        form = QFormLayout(box)
        self.slot_id_edit = QLineEdit(box)
        self.slot_day_combo = QComboBox(box)
        for day in WEEKDAYS_ORDER:
            self.slot_day_combo.addItem(day, day)
        self.slot_start_edit = QLineEdit("08:30", box)
        self.slot_end_edit = QLineEdit("09:25", box)
        self.slot_is_lab_chk = QCheckBox("Laboratory Time Block", box)

        form.addRow("Slot ID:", self.slot_id_edit)
        form.addRow("Day:", self.slot_day_combo)
        form.addRow("Start (HH:MM):", self.slot_start_edit)
        form.addRow("End (HH:MM):", self.slot_end_edit)
        form.addRow("", self.slot_is_lab_chk)

        btn_row = QHBoxLayout()
        self.btn_slot_add = QPushButton("Add", box)
        self.btn_slot_update = QPushButton("Update", box)
        self.btn_slot_remove = QPushButton("Remove", box)
        self.btn_slot_add.clicked.connect(self._add_slot)
        self.btn_slot_update.clicked.connect(self._update_slot)
        self.btn_slot_remove.clicked.connect(self._remove_slot)
        btn_row.addWidget(self.btn_slot_add)
        btn_row.addWidget(self.btn_slot_update)
        btn_row.addWidget(self.btn_slot_remove)
        form.addRow(btn_row)

        preset_row = QHBoxLayout()
        btn_uit_preset = QPushButton("Add Missing UIT Slots", box)
        btn_lab12_preset = QPushButton("Add Lab12 60m Slots", box)
        btn_uit_preset.clicked.connect(self._apply_uit_slot_presets)
        btn_lab12_preset.clicked.connect(self._apply_lab12_slot_presets)
        preset_row.addWidget(btn_uit_preset)
        preset_row.addWidget(btn_lab12_preset)
        form.addRow(preset_row)

        hint = QLabel(
            "All CRUD changes immediately update grid, filters, and AI context.",
            box,
        )
        hint.setWordWrap(True)
        form.addRow(hint)

        content.addWidget(box, 2)
        self.tabs.addTab(tab, "Days && Slots")

    def _refresh_slots_days_tab(self) -> None:
        ds = self._service.dataset
        for day, chk in self.day_checkboxes.items():
            chk.blockSignals(True)
            chk.setChecked(day in ds.working_days)
            chk.blockSignals(False)

        slots = ds.sorted_time_slots()
        self.slots_table.setRowCount(len(slots))
        for r, slot in enumerate(slots):
            vals = (
                slot.slot_id,
                slot.day,
                slot.start_time,
                slot.end_time,
                "Yes" if slot.is_lab_slot else "No",
            )
            for col, val in enumerate(vals):
                self.slots_table.setItem(r, col, QTableWidgetItem(val))

    def _apply_working_days(self) -> None:
        selected = [
            day for day in WEEKDAYS_ORDER if self.day_checkboxes[day].isChecked()
        ]
        if not selected:
            QMessageBox.warning(
                self,
                "Invalid Working Days",
                "At least one working day must remain active.",
            )
            self._refresh_slots_days_tab()
            return
        self._service.dataset.working_days = selected
        self._emit_changed()

    def _on_slot_selected(self) -> None:
        row = self.slots_table.currentRow()
        if row < 0:
            return
        item = self.slots_table.item(row, 0)
        if item is None:
            return
        slot = self._service.dataset.time_slots.get(item.text())
        if slot is None:
            return
        self.slot_id_edit.setText(slot.slot_id)
        self._select_combo_data(self.slot_day_combo, slot.day)
        self.slot_start_edit.setText(slot.start_time)
        self.slot_end_edit.setText(slot.end_time)
        self.slot_is_lab_chk.setChecked(slot.is_lab_slot)

    def _read_slot_form(self) -> TimeSlot:
        return TimeSlot(
            slot_id=self.slot_id_edit.text(),
            day=str(self.slot_day_combo.currentData()),
            start_time=self.slot_start_edit.text(),
            end_time=self.slot_end_edit.text(),
            is_lab_slot=self.slot_is_lab_chk.isChecked(),
        )

    def _add_slot(self) -> None:
        try:
            self._service.dataset.add_time_slot(self._read_slot_form())
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Add Slot Failed", exc)

    def _update_slot(self) -> None:
        try:
            self._service.dataset.update_time_slot(self._read_slot_form())
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Update Slot Failed", exc)

    def _remove_slot(self) -> None:
        try:
            sid = self.slot_id_edit.text().strip()
            self._service.dataset.remove_time_slot(sid, check_references=True)
            self._emit_changed()
        except (TimetableError, TypeError, ValueError) as exc:
            self._show_error("Remove Slot Failed", exc)

    def _apply_uit_slot_presets(self) -> None:
        ds = self._service.dataset
        for day in ds.working_days:
            code = _DAY_CODES[day]
            for st, et in UIT_LECTURE_SLOT_PRESETS:
                sid = f"{code}_{st.replace(':', '')}"
                if sid not in ds.time_slots:
                    ds.add_time_slot(TimeSlot(sid, day, st, et, is_lab_slot=False))
            for st, et in UIT_LAB_SLOT_PRESETS:
                sid = f"{code}_{st.replace(':', '')}_LAB"
                if sid not in ds.time_slots:
                    ds.add_time_slot(TimeSlot(sid, day, st, et, is_lab_slot=True))
        self._emit_changed()

    def _apply_lab12_slot_presets(self) -> None:
        ds = self._service.dataset
        for day in ds.working_days:
            code = _DAY_CODES[day]
            for st, et in LAB12_BASELINE_SLOT_PRESETS:
                sid = f"{code}_{st.replace(':', '')}"
                if sid not in ds.time_slots:
                    ds.add_time_slot(TimeSlot(sid, day, st, et, is_lab_slot=False))
        self._emit_changed()

    @staticmethod
    def _select_combo_data(combo: QComboBox, target: object) -> None:
        if target is None:
            return
        for idx in range(combo.count()):
            if combo.itemData(idx) == target:
                combo.setCurrentIndex(idx)
                return


__all__ = ["CrudWorkspaceWidget"]
