"""Main Desktop GUI window assembling timetable grid, filters, CRUD, AI & dialogs."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
import shiboken6

from src.ai.assistant import AITimetableService
from src.ai.secrets_manager import SecretManager
from src.core.scheduler import (
    CSPBacktrackingStrategy,
    GenerationResult,
    GreedyHeuristicStrategy,
    SimulatedAnnealingOptimizer,
)
from src.core.service import (
    ReplaceTimetableCommand,
    SchedulerService,
    TimetableObserver,
)
from src.models.config import (
    INSTITUTION_COURSE,
    INSTITUTION_DEPARTMENT,
    INSTITUTION_NAME,
    UIT_BRAND_COLORS,
)
from src.models.entities import ScheduleDataset, Timetable, TimetableStatus
from src.models.errors import StorageError, TimetableError, ValidationError
from src.services.exporters import CSVExporter, PDFExporter
from src.services.pdf_importer import EduSmartzPDFAdapter, PDFImportResult
from src.services.persistence import JSONTimetableRepository, SQLiteTimetableRepository

from .ai_panel import AIPanelWidget
from .assets import UIT_CREST_SVG, render_svg_icon, render_svg_pixmap
from .calendar_dialog import CalendarAndFacilitiesDialog
from .crud_views import CrudWorkspaceWidget
from .edit_dialog import EditEntryDialog
from .settings_dialog import SettingsDialog
from .theme import ThemeName, apply_theme, normalize_theme
from .timetable_grid import TimetableGridWidget
from .workers import WorkerManager


class _MainWindowObserver(TimetableObserver):
    """Forwards ``SchedulerService`` notifications back to ``MainWindow`` safely."""

    def __init__(self, window: MainWindow) -> None:
        self._window = window

    def on_timetable_changed(self, timetable: Timetable, event: str) -> None:
        if shiboken6.isValid(self._window) and not self._window.is_closing:
            self._window.service_notified.emit(event)


class MainWindow(QMainWindow):
    """Primary PySide6 desktop window for the UIT Timetable Generator."""

    service_notified = Signal(str)

    def __init__(
        self,
        service: SchedulerService | None = None,
        *,
        theme: str = "light",
        ai_service: AITimetableService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("main_window")
        self.setWindowTitle(f"{INSTITUTION_NAME} - Smart University Timetable Generator")
        self.setWindowIcon(render_svg_icon(UIT_CREST_SVG, 64))
        self.resize(1320, 820)
        self.setMinimumSize(960, 620)

        self._is_closing = False
        self._theme: ThemeName = normalize_theme(theme)
        self._service: SchedulerService = (
            service if service is not None else SchedulerService(ScheduleDataset())
        )
        self._ai_service: AITimetableService = (
            ai_service if ai_service is not None else AITimetableService()
        )
        self._secret_manager = SecretManager()
        self._worker_manager = WorkerManager(self, max_threads=4)
        self._observer = _MainWindowObserver(self)
        self._service.add_observer(self._observer)
        self.service_notified.connect(self._on_service_notified)

        self._build_ui()
        self.apply_theme(self._theme)
        self.refresh_all()

    @property
    def is_closing(self) -> bool:
        """Return ``True`` once ``closeEvent`` has started teardown."""
        return self._is_closing

    @property
    def service(self) -> SchedulerService:
        """Return the active ``SchedulerService`` facade."""
        return self._service

    @property
    def current_theme(self) -> ThemeName:
        """Return active theme (``'light'`` or ``'dark'``)."""
        return self._theme

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("central_container")
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 8)
        root_layout.setSpacing(8)

        # ------------------------------------------------------------------
        # 1. UIT Branded Header Banner
        # ------------------------------------------------------------------
        banner = QFrame(central)
        banner.setObjectName("header_banner")
        banner_layout = QHBoxLayout(banner)
        banner_layout.setContentsMargins(12, 8, 12, 8)

        crest_label = QLabel(banner)
        crest_label.setPixmap(render_svg_pixmap(UIT_CREST_SVG, 46, 46))
        banner_layout.addWidget(crest_label)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(
            f"<b>{INSTITUTION_NAME} — Smart University Timetable Generator</b>",
            banner,
        )
        subtitle_lbl = QLabel(
            f"{INSTITUTION_DEPARTMENT} | {INSTITUTION_COURSE}",
            banner,
        )
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle_lbl)
        banner_layout.addLayout(title_col, 1)

        self.status_badge = QLabel("DRAFT", banner)
        self.status_badge.setObjectName("status_badge")
        banner_layout.addWidget(self.status_badge)

        self.btn_calendar = QPushButton("Calendar && Labs", banner)
        self.btn_calendar.setObjectName("btn_calendar")
        self.btn_calendar.clicked.connect(self._open_calendar_dialog)
        banner_layout.addWidget(self.btn_calendar)

        self.btn_theme_toggle = QPushButton("Toggle Theme", banner)
        self.btn_theme_toggle.setObjectName("btn_theme_toggle")
        self.btn_theme_toggle.clicked.connect(self.toggle_theme)
        banner_layout.addWidget(self.btn_theme_toggle)

        self.btn_ai_settings = QPushButton("Settings", banner)
        self.btn_ai_settings.setObjectName("btn_ai_settings")
        self.btn_ai_settings.clicked.connect(self._open_settings_dialog)
        banner_layout.addWidget(self.btn_ai_settings)

        root_layout.addWidget(banner)

        # ------------------------------------------------------------------
        # 2. Primary Action Toolbar
        # ------------------------------------------------------------------
        toolbar_row = QHBoxLayout()
        toolbar_row.setSpacing(6)

        self.strategy_combo = QComboBox(central)
        self.strategy_combo.setObjectName("strategy_combo")
        self.strategy_combo.addItem("CSP Backtracking", "csp")
        self.strategy_combo.addItem("CSP + SA Optimize", "csp_opt")
        self.strategy_combo.addItem("Greedy Heuristic", "greedy")
        toolbar_row.addWidget(self.strategy_combo)

        self.btn_generate = QPushButton("Generate Timetable", central)
        self.btn_generate.setObjectName("btn_generate")
        self.btn_generate.clicked.connect(self._on_generate_clicked)
        toolbar_row.addWidget(self.btn_generate)

        self.btn_approve = QPushButton("Approve", central)
        self.btn_approve.setObjectName("btn_approve")
        self.btn_approve.clicked.connect(self._on_approve_clicked)
        toolbar_row.addWidget(self.btn_approve)

        self.btn_edit_entry = QPushButton("Edit Selected", central)
        self.btn_edit_entry.setObjectName("btn_edit_entry")
        self.btn_edit_entry.clicked.connect(self._on_edit_selected_clicked)
        toolbar_row.addWidget(self.btn_edit_entry)

        self.btn_undo = QPushButton("Undo", central)
        self.btn_undo.setObjectName("btn_undo")
        self.btn_undo.clicked.connect(self._on_undo_clicked)
        toolbar_row.addWidget(self.btn_undo)

        self.btn_redo = QPushButton("Redo", central)
        self.btn_redo.setObjectName("btn_redo")
        self.btn_redo.clicked.connect(self._on_redo_clicked)
        toolbar_row.addWidget(self.btn_redo)

        toolbar_row.addStretch(1)

        self.btn_load = QPushButton("Load", central)
        self.btn_load.setObjectName("btn_load")
        self.btn_load.clicked.connect(self._on_load_clicked)
        toolbar_row.addWidget(self.btn_load)

        self.btn_save = QPushButton("Save", central)
        self.btn_save.setObjectName("btn_save")
        self.btn_save.clicked.connect(self._on_save_clicked)
        toolbar_row.addWidget(self.btn_save)

        self.btn_import_pdf = QPushButton("Import UIT PDF", central)
        self.btn_import_pdf.setObjectName("btn_import_pdf")
        self.btn_import_pdf.clicked.connect(self._on_import_pdf_clicked)
        toolbar_row.addWidget(self.btn_import_pdf)

        self.btn_export_csv = QPushButton("Export CSV", central)
        self.btn_export_csv.setObjectName("btn_export_csv")
        self.btn_export_csv.clicked.connect(self._on_export_csv_clicked)
        toolbar_row.addWidget(self.btn_export_csv)

        self.btn_export_pdf = QPushButton("Export PDF", central)
        self.btn_export_pdf.setObjectName("btn_export_pdf")
        self.btn_export_pdf.clicked.connect(self._on_export_pdf_clicked)
        toolbar_row.addWidget(self.btn_export_pdf)

        root_layout.addLayout(toolbar_row)

        # ------------------------------------------------------------------
        # 3. Navigation Tabs (Schedule+AI Tab & Dynamic CRUD Tab)
        # ------------------------------------------------------------------
        self.nav_tabs = QTabWidget(central)
        self.nav_tabs.setObjectName("nav_tabs")
        root_layout.addWidget(self.nav_tabs, 1)

        # Tab 0: Weekly Grid + Filters + Conflicts + AI Panel
        schedule_tab = QWidget(self.nav_tabs)
        schedule_tab.setObjectName("schedule_tab")
        schedule_layout = QVBoxLayout(schedule_tab)
        schedule_layout.setContentsMargins(6, 6, 6, 6)

        main_splitter = QSplitter(Qt.Orientation.Horizontal, schedule_tab)
        schedule_layout.addWidget(main_splitter, 1)

        # Left pane: Filters + Weekly Timetable Grid + Conflict List
        left_pane = QWidget(main_splitter)
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Section:", left_pane))
        self.filter_section_combo = QComboBox(left_pane)
        self.filter_section_combo.setObjectName("filter_section_combo")
        self.filter_section_combo.currentIndexChanged.connect(
            self._refresh_grid_only
        )
        filter_row.addWidget(self.filter_section_combo, 1)

        filter_row.addWidget(QLabel("Instructor:", left_pane))
        self.filter_instructor_combo = QComboBox(left_pane)
        self.filter_instructor_combo.setObjectName("filter_instructor_combo")
        self.filter_instructor_combo.currentIndexChanged.connect(
            self._refresh_grid_only
        )
        filter_row.addWidget(self.filter_instructor_combo, 1)

        filter_row.addWidget(QLabel("Room:", left_pane))
        self.filter_room_combo = QComboBox(left_pane)
        self.filter_room_combo.setObjectName("filter_room_combo")
        self.filter_room_combo.currentIndexChanged.connect(
            self._refresh_grid_only
        )
        filter_row.addWidget(self.filter_room_combo, 1)

        left_layout.addLayout(filter_row)

        self.timetable_table = TimetableGridWidget(left_pane)
        self.timetable_table.entry_edit_requested.connect(self._open_edit_dialog)
        self.timetable_table.entry_move_requested.connect(self._on_grid_drag_move)
        left_layout.addWidget(self.timetable_table, 4)

        self.metrics_label = QLabel(left_pane)
        self.metrics_label.setObjectName("metrics_label")
        left_layout.addWidget(self.metrics_label)

        conflict_hdr = QLabel("<b>Active Conflicts & Validation Diagnostics</b>", left_pane)
        left_layout.addWidget(conflict_hdr)
        self.conflict_list = QListWidget(left_pane)
        self.conflict_list.setObjectName("conflict_list")
        self.conflict_list.setMaximumHeight(120)
        left_layout.addWidget(self.conflict_list)

        # Right pane: AI Assistant Panel
        self.ai_panel = AIPanelWidget(
            self._service,
            self._ai_service,
            self._worker_manager,
            main_splitter,
        )
        self.ai_panel.proposal_applied.connect(self.refresh_all)
        self.ai_panel.status_message.connect(self._set_status_message)

        main_splitter.setSizes([900, 390])
        self.nav_tabs.addTab(schedule_tab, "Timetable && AI")

        # Tab 1: Dynamic CRUD Workspace
        self.crud_workspace = CrudWorkspaceWidget(self._service, self.nav_tabs)
        self.crud_workspace.dataset_changed.connect(self._on_crud_dataset_changed)
        self.nav_tabs.addTab(self.crud_workspace, "Manage Data (CRUD)")

        self._set_status_message(
            f"Ready — {INSTITUTION_NAME} ({UIT_BRAND_COLORS['primary_blue']})"
        )

    # ------------------------------------------------------------------
    # Theme & Status Helpers
    # ------------------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        """Apply ``'light'`` or ``'dark'`` UIT theme and refresh cell colors."""
        self._theme = apply_theme(self, theme)
        self.btn_theme_toggle.setText(
            "Dark Mode" if self._theme == "light" else "Light Mode"
        )
        self._refresh_grid_only()

    def toggle_theme(self) -> None:
        """Switch between Light and Dark UIT themes."""
        next_theme = "dark" if self._theme == "light" else "light"
        self.apply_theme(next_theme)
        self._set_status_message(f"Switched theme to {next_theme.title()}.")

    def _set_status_message(self, message: str) -> None:
        if shiboken6.isValid(self) and not self._is_closing:
            self.statusBar().showMessage(message)

    def _on_service_notified(self, _event: str) -> None:
        if self._is_closing or not shiboken6.isValid(self):
            return
        self._refresh_schedule_view()

    # ------------------------------------------------------------------
    # Refresh & Filtering
    # ------------------------------------------------------------------
    def refresh_all(self) -> None:
        """Refresh filters, grid, conflict list, status badge, and CRUD views."""
        if self._is_closing or not shiboken6.isValid(self):
            return
        self._refresh_filter_combos()
        self._refresh_schedule_view()
        self.crud_workspace.refresh_all()

    def _on_crud_dataset_changed(self) -> None:
        self._refresh_filter_combos()
        self._refresh_schedule_view()
        self._set_status_message("Dataset updated; grid, filters, and AI context synced.")

    def _refresh_filter_combos(self) -> None:
        ds = self._service.dataset

        def _populate(
            combo: QComboBox,
            all_label: str,
            items: list[tuple[str, str]],
        ) -> None:
            prev = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(all_label, None)
            for label, val in items:
                combo.addItem(label, val)
            if prev is not None:
                for idx in range(combo.count()):
                    if combo.itemData(idx) == prev:
                        combo.setCurrentIndex(idx)
                        break
            combo.blockSignals(False)

        _populate(
            self.filter_section_combo,
            "All Sections",
            [
                (f"{sid} — {ds.sections[sid].name}", sid)
                for sid in sorted(ds.sections.keys())
            ],
        )
        _populate(
            self.filter_instructor_combo,
            "All Instructors",
            [
                (f"{iid} — {ds.instructors[iid].name}", iid)
                for iid in sorted(ds.instructors.keys())
            ],
        )
        _populate(
            self.filter_room_combo,
            "All Rooms",
            [
                (f"{rid} ({ds.classrooms[rid].room_type.value})", rid)
                for rid in sorted(ds.classrooms.keys())
            ],
        )

    def _refresh_grid_only(self) -> None:
        if self._is_closing or not shiboken6.isValid(self):
            return
        self._refresh_schedule_view()

    def _refresh_schedule_view(self) -> None:
        ds = self._service.dataset
        tt = self._service.timetable
        validator = self._service.validator

        sec_id = self.filter_section_combo.currentData()
        inst_id = self.filter_instructor_combo.currentData()
        room_id = self.filter_room_combo.currentData()

        filtered = self._service.filter_entries(
            section_id=str(sec_id) if sec_id is not None else None,
            instructor_id=str(inst_id) if inst_id is not None else None,
            room_id=str(room_id) if room_id is not None else None,
        )

        conflicts = validator.validate_timetable(tt, ds)
        errors = [c for c in conflicts if c.is_error]
        warnings = [c for c in conflicts if c.is_warning]
        conflicted_entry_ids: set[str] = {
            eid for c in errors for eid in c.entry_ids
        }

        self.timetable_table.refresh(
            ds,
            tt,
            filtered,
            conflicted_entry_ids=conflicted_entry_ids,
            theme=self._theme,
        )

        self.conflict_list.clear()
        if errors:
            for c in errors:
                self.conflict_list.addItem(f"[{c.constraint_id}] {c.message}")
            self.status_badge.setText(f"CONFLICT ({len(errors)} error(s))")
            self.status_badge.setProperty("status", "invalid")
        else:
            if tt.status == TimetableStatus.APPROVED:
                self.status_badge.setText("APPROVED")
                self.status_badge.setProperty("status", "approved")
            else:
                self.status_badge.setText("DRAFT (Valid)")
                self.status_badge.setProperty("status", "draft")

        self.status_badge.style().unpolish(self.status_badge)
        self.status_badge.style().polish(self.status_badge)

        metrics = validator.score_soft_constraints(tt, ds)
        warn_txt = f" | Placeholders: {len(warnings)}" if warnings else ""
        self.metrics_label.setText(
            f"Showing {len(filtered)}/{len(tt.entries)} sessions | "
            f"Score: {metrics.total_score:.1f} | "
            f"Student Gaps: {metrics.student_gap_minutes}m | "
            f"Jummah Violations: {metrics.jummah_violations} | "
            f"Room Util: {metrics.room_utilization_ratio * 100:.1f}%{warn_txt}"
        )

        self.btn_undo.setEnabled(self._service.undo_redo.can_undo)
        self.btn_redo.setEnabled(self._service.undo_redo.can_redo)

    # ------------------------------------------------------------------
    # Generation, Manual Editing, Undo/Redo & Approval
    # ------------------------------------------------------------------
    def _on_generate_clicked(self) -> None:
        if self._worker_manager.is_closing:
            return
        strategy = str(self.strategy_combo.currentData() or "csp")
        ds_snapshot = self._service.dataset.clone()
        validator = self._service.validator

        self.btn_generate.setEnabled(False)
        self._set_status_message(f"Generating timetable ({strategy})...")

        def _run_solver() -> GenerationResult:
            if strategy == "greedy":
                return GreedyHeuristicStrategy(validator=validator).generate(
                    ds_snapshot, seed=42
                )
            if strategy == "csp_opt":
                return SimulatedAnnealingOptimizer(validator=validator).generate(
                    ds_snapshot, seed=42
                )
            return CSPBacktrackingStrategy(validator=validator).generate(
                ds_snapshot, seed=42
            )

        def _on_done(res_obj: object) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_generate.setEnabled(True)
            if not isinstance(res_obj, GenerationResult):
                return

            if res_obj.success:
                cmd = ReplaceTimetableCommand(
                    self._service,
                    res_obj.timetable,
                    description=f"Generate ({res_obj.strategy_name})",
                )
                self._service.undo_redo.execute(cmd)
                self._service.notify_observers("generated")
                self._set_status_message(
                    f"Generated {len(res_obj.timetable.entries)} sessions "
                    f"in {res_obj.elapsed_ms:.1f} ms."
                )
            else:
                if self._service.timetable.status != TimetableStatus.APPROVED:
                    cmd = ReplaceTimetableCommand(
                        self._service,
                        res_obj.timetable,
                        description=f"Failed generation ({res_obj.strategy_name})",
                    )
                    self._service.undo_redo.execute(cmd)
                    self._service.notify_observers("generation_failed")
                diag = "\n".join(res_obj.diagnostics) or "Dataset is unschedulable."
                QMessageBox.warning(
                    self,
                    "Generation Incomplete",
                    f"Could not generate a complete valid schedule:\n\n{diag}",
                )

        def _on_err(err_msg: str) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_generate.setEnabled(True)
            QMessageBox.warning(self, "Generation Error", err_msg)

        self._worker_manager.submit(
            _run_solver,
            on_success=_on_done,
            on_error=_on_err,
            owner=self,
        )

    def _on_approve_clicked(self) -> None:
        try:
            self._service.approve_timetable()
            self._set_status_message("Timetable validated and marked APPROVED.")
        except ValidationError as exc:
            details = "\n".join(
                f"[{c.constraint_id}] {c.message}" for c in exc.conflicts
            ) or str(exc)
            QMessageBox.warning(
                self,
                "Cannot Approve Timetable",
                f"Resolve all hard conflicts before approving:\n\n{details}",
            )

    def _on_edit_selected_clicked(self) -> None:
        entry_id = self.timetable_table.get_selected_entry_id()
        if entry_id is None:
            QMessageBox.information(
                self,
                "No Entry Selected",
                "Select or double-click a scheduled class cell to edit.",
            )
            return
        self._open_edit_dialog(entry_id)

    def _open_edit_dialog(self, entry_id: str) -> None:
        if self._service.timetable.get_entry(entry_id) is None:
            return
        dlg = EditEntryDialog(self._service, entry_id, self)
        if dlg.exec() == int(EditEntryDialog.DialogCode.Accepted):
            self._set_status_message(f"Updated entry {entry_id}.")

    def _on_grid_drag_move(self, entry_id: str, target_slot_id: str) -> None:
        try:
            self._service.edit_entry(entry_id, new_slot_id=target_slot_id)
            self._set_status_message(
                f"Moved {entry_id} to {target_slot_id}."
            )
        except ValidationError as exc:
            details = "\n".join(
                f"[{c.constraint_id}] {c.message}" for c in exc.conflicts
            ) or str(exc)
            QMessageBox.warning(
                self,
                "Invalid Move Rejected",
                f"Move cancelled; schedule left unchanged:\n\n{details}",
            )
        except (TimetableError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Move Failed", str(exc))

    def _on_undo_clicked(self) -> None:
        if self._service.undo():
            self._set_status_message("Undid last timetable change.")

    def _on_redo_clicked(self) -> None:
        if self._service.redo():
            self._set_status_message("Redid timetable change.")

    # ------------------------------------------------------------------
    # Save / Load / Export / PDF Import
    # ------------------------------------------------------------------
    def load_file(self, path: Path | str) -> None:
        """Load a JSON or SQLite schedule file into the active service."""
        target = Path(path)
        if target.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            ds, tt = SQLiteTimetableRepository().load(target)
        else:
            ds, tt = JSONTimetableRepository().load(target)
        self._bind_new_dataset_and_timetable(ds, tt)
        self._set_status_message(f"Loaded schedule from {target.name}.")

    def _bind_new_dataset_and_timetable(
        self,
        dataset: ScheduleDataset,
        timetable: Timetable,
    ) -> None:
        self._service.remove_observer(self._observer)
        self._service = SchedulerService(dataset, timetable=timetable)
        self._service.add_observer(self._observer)
        self.ai_panel.set_services(self._service, self._ai_service)
        self.crud_workspace.set_service(self._service)
        self.refresh_all()

    def save_to_path(self, path: Path | str) -> None:
        """Save active dataset & timetable to JSON or SQLite with validation guard."""
        target = Path(path)
        if target.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            SQLiteTimetableRepository().save(
                target,
                self._service.dataset,
                self._service.timetable,
                validator=self._service.validator,
            )
        else:
            JSONTimetableRepository().save(
                target,
                self._service.dataset,
                self._service.timetable,
                validator=self._service.validator,
            )
        self._set_status_message(f"Saved schedule to {target.name}.")

    def _on_load_clicked(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Load Timetable",
            "",
            "Timetable Files (*.json *.db *.sqlite);;All Files (*)",
        )
        if not path_str:
            return
        try:
            self.load_file(path_str)
        except (StorageError, TimetableError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Load Failed", str(exc))

    def _on_save_clicked(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Save Timetable",
            "timetable.json",
            "JSON Files (*.json);;SQLite DB (*.db)",
        )
        if not path_str:
            return
        try:
            self.save_to_path(path_str)
        except ValidationError as exc:
            details = "\n".join(
                f"[{c.constraint_id}] {c.message}" for c in exc.conflicts
            ) or str(exc)
            QMessageBox.warning(
                self,
                "Save Blocked (Approved With Conflicts)",
                f"Cannot save APPROVED timetable with conflicts:\n\n{details}",
            )
        except (StorageError, TimetableError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))

    def _on_export_csv_clicked(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Timetable CSV",
            "timetable_grid.csv",
            "CSV Files (*.csv)",
        )
        if not path_str:
            return
        sec_id = self.filter_section_combo.currentData()
        tt_snap = self._service.timetable.clone()
        ds_snap = self._service.dataset.clone()
        self.btn_export_csv.setEnabled(False)

        def _do_export() -> Path:
            return CSVExporter().export(
                path_str,
                tt_snap,
                ds_snap,
                mode="grid",
                section_id=str(sec_id) if sec_id is not None else None,
            )

        def _on_done(out: object) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_export_csv.setEnabled(True)
            self._set_status_message(f"Exported CSV to {out}.")

        def _on_err(err: str) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_export_csv.setEnabled(True)
            QMessageBox.warning(self, "CSV Export Failed", err)

        self._worker_manager.submit(
            _do_export,
            on_success=_on_done,
            on_error=_on_err,
            owner=self,
        )

    def _on_export_pdf_clicked(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export UIT Timetable PDF",
            "uit_timetable.pdf",
            "PDF Files (*.pdf)",
        )
        if not path_str:
            return
        sec_id = self.filter_section_combo.currentData()
        tt_snap = self._service.timetable.clone()
        ds_snap = self._service.dataset.clone()
        self.btn_export_pdf.setEnabled(False)

        def _do_export() -> Path:
            return PDFExporter().export(
                path_str,
                tt_snap,
                ds_snap,
                section_id=str(sec_id) if sec_id is not None else None,
            )

        def _on_done(out: object) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_export_pdf.setEnabled(True)
            self._set_status_message(f"Exported PDF to {out}.")

        def _on_err(err: str) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_export_pdf.setEnabled(True)
            QMessageBox.warning(self, "PDF Export Failed", err)

        self._worker_manager.submit(
            _do_export,
            on_success=_on_done,
            on_error=_on_err,
            owner=self,
        )

    def _on_import_pdf_clicked(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Import UIT e-du Smartz PDF",
            "",
            "PDF Files (*.pdf)",
        )
        if not path_str:
            return
        self.import_pdf_from_path(path_str)

    def import_pdf_from_path(self, pdf_path: Path | str) -> None:
        """Asynchronously import a UIT ``e-du Smartz`` PDF and refresh GUI."""
        if self._worker_manager.is_closing:
            return
        target = Path(pdf_path)
        self.btn_import_pdf.setEnabled(False)
        self._set_status_message(f"Importing UIT PDF {target.name}...")

        def _do_import() -> PDFImportResult:
            return EduSmartzPDFAdapter().import_pdf(target)

        def _on_done(res_obj: object) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_import_pdf.setEnabled(True)
            if not isinstance(res_obj, PDFImportResult):
                return
            self._bind_new_dataset_and_timetable(res_obj.dataset, res_obj.timetable)
            self._set_status_message(
                f"Imported {res_obj.sessions_imported} session(s) across "
                f"{res_obj.pages_parsed} page(s) ({len(res_obj.conflicts)} conflict(s), "
                f"{len(res_obj.warnings)} warning(s))."
            )

        def _on_err(err: str) -> None:
            if self._is_closing or not shiboken6.isValid(self):
                return
            self.btn_import_pdf.setEnabled(True)
            QMessageBox.warning(self, "PDF Import Failed", err)

        self._worker_manager.submit(
            _do_import,
            on_success=_on_done,
            on_error=_on_err,
            owner=self,
        )

    # ------------------------------------------------------------------
    # Dialogs & Safe Teardown
    # ------------------------------------------------------------------
    def _open_settings_dialog(self) -> None:
        dlg = SettingsDialog(
            self._service,
            secret_manager=self._secret_manager,
            parent=self,
        )
        dlg.settings_updated.connect(self._on_settings_updated)
        dlg.exec()

    def _on_settings_updated(self) -> None:
        self._ai_service = AITimetableService()
        self.ai_panel.set_ai_service(self._ai_service)
        self._refresh_schedule_view()
        self._set_status_message("AI & Scheduling policy settings updated.")

    def _open_calendar_dialog(self) -> None:
        dlg = CalendarAndFacilitiesDialog(self)
        dlg.exec()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._is_closing = True
        self._service.remove_observer(self._observer)
        self._worker_manager.shutdown(timeout_ms=5000)
        super().closeEvent(event)


__all__ = ["MainWindow"]
