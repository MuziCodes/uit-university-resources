"""Headless PySide6 GUI acceptance and regression tests (``pytest-qt``).

Covers:
1. All 25 contracted Qt ``objectName`` widgets on ``MainWindow`` via
   ``create_main_window(...)`` with ``data/sample_data.json``.
2. Chronological ``WEEKDAYS_ORDER`` headers, ``"Free"`` empty cells, and native
   ``QTableWidget.setSpan()`` for 3-hour labs overlapping 55-min lecture rows
   using ``data/uit_fall2026_bsse_seed.json``.
3. Filter dropdowns (``filter_section_combo``, ``filter_instructor_combo``,
   ``filter_room_combo``), ``btn_generate``, ``btn_undo``/``btn_redo``,
   ``btn_theme_toggle`` (Light <-> Dark QSS), and ``conflict_list`` +
   ``status_badge`` on valid vs. ``data/conflict_demo.json``.
4. AI panel 3-gate confirmation (``ai_prompt_input``, ``btn_ai_propose``,
   ``ai_review_box``, ``btn_ai_reject`` vs ``btn_ai_confirm``).
5. Dynamic elective swap & new faculty addition via CRUD views updating
   filter dropdowns and scheduling immediately without restart.
6. Clean ``close()`` teardown without Qt C++ deleted-object errors.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QObject, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTabWidget,
    QWidget,
)
import pytest

from src.ai import AITimetableService
from src.models import Timetable, TimetableStatus, WEEKDAYS_ORDER
from src.services import JSONTimetableRepository

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = REPO_ROOT / "data"
SAMPLE_DATA_PATH: Path = DATA_DIR / "sample_data.json"
CONFLICT_DEMO_PATH: Path = DATA_DIR / "conflict_demo.json"
UIT_SEED_PATH: Path = DATA_DIR / "uit_fall2026_bsse_seed.json"

CONTRACTED_OBJECT_NAMES: tuple[str, ...] = (
    "main_window",
    "nav_tabs",
    "timetable_table",
    "filter_section_combo",
    "filter_instructor_combo",
    "filter_room_combo",
    "btn_generate",
    "btn_undo",
    "btn_redo",
    "btn_save",
    "btn_load",
    "btn_export_csv",
    "btn_export_pdf",
    "btn_import_pdf",
    "btn_theme_toggle",
    "btn_ai_settings",
    "status_badge",
    "conflict_list",
    "ai_prompt_input",
    "btn_ai_propose",
    "btn_ai_generate",
    "btn_ai_optimize",
    "btn_ai_confirm",
    "btn_ai_reject",
    "ai_review_box",
)

_CONFLICT_CODE_RE = re.compile(r"\b(?:C-0[1-6]|C-REF|C-DUP|C-W-PLACEHOLDER)\b")


def _create_window(**kwargs: Any) -> Any:
    from src.main import create_main_window

    return create_main_window(**kwargs)


def _find_widget(root: QWidget, object_name: str) -> Any:
    if root.objectName() == object_name:
        return root
    found = root.findChild(QWidget, object_name)
    if found is None:
        found = root.findChild(QObject, object_name)
    assert found is not None, f"Missing contracted Qt widget objectName={object_name!r}"
    return found


def _widget_text(widget: Any) -> str:
    for attr in ("toPlainText", "text"):
        fn = getattr(widget, attr, None)
        if callable(fn):
            val = fn()
            if isinstance(val, str):
                return val
    return ""


def _cell_text(table: QTableWidget, row: int, col: int) -> str:
    parts: list[str] = []
    item = table.item(row, col)
    if item is not None and item.text().strip():
        parts.append(item.text().strip())
    cw = table.cellWidget(row, col)
    if cw is not None:
        txt = _widget_text(cw).strip()
        if txt and txt not in parts:
            parts.append(txt)
    return " ".join(parts)


def _table_snapshot(table: QTableWidget) -> list[list[str]]:
    return [
        [_cell_text(table, r, c) for c in range(table.columnCount())]
        for r in range(table.rowCount())
    ]


def _table_contains(table: QTableWidget, needle: str) -> bool:
    return any(
        needle in _cell_text(table, r, c)
        for r in range(table.rowCount())
        for c in range(table.columnCount())
    )


def _select_combo_by_substring(combo: QComboBox, needle: str) -> bool:
    for idx in range(combo.count()):
        txt = combo.itemText(idx) or ""
        data = str(combo.itemData(idx) or "")
        if needle in txt or needle in data:
            combo.setCurrentIndex(idx)
            QApplication.processEvents()
            return True
    return False


def _conflict_list_texts(conflict_widget: Any) -> list[str]:
    if callable(getattr(conflict_widget, "count", None)) and callable(
        getattr(conflict_widget, "item", None)
    ):
        items: list[str] = []
        for idx in range(int(conflict_widget.count())):
            it = conflict_widget.item(idx)
            if it is not None and it.text().strip():
                items.append(it.text().strip())
        return items
    text = _widget_text(conflict_widget).strip()
    return [text] if text else []


def _select_tab_by_keyword(root: QWidget, keyword: str) -> QWidget | None:
    """Activate and return the tab widget page whose title matches ``keyword``."""
    kw = keyword.lower()
    for tab_widget in root.findChildren(QTabWidget):
        for idx in range(tab_widget.count()):
            if kw in tab_widget.tabText(idx).lower():
                # Ensure any ancestor QTabWidget also selects the page holding this tab_widget.
                parent = tab_widget.parentWidget()
                cur_child: QWidget = tab_widget
                while parent is not None:
                    if isinstance(parent, QTabWidget):
                        for p_idx in range(parent.count()):
                            page = parent.widget(p_idx)
                            if page is not None and (
                                page is cur_child or page.isAncestorOf(cur_child)
                            ):
                                parent.setCurrentIndex(p_idx)
                                break
                    cur_child = parent
                    parent = parent.parentWidget()
                tab_widget.setCurrentIndex(idx)
                QApplication.processEvents()
                return tab_widget.widget(idx)
    return None


def _find_form_field(container: QWidget, label_keyword: str) -> QWidget:
    kw = label_keyword.lower()
    for form in container.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            label_item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            field_item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
            if label_item is None or field_item is None:
                continue
            label_w = label_item.widget()
            field_w = field_item.widget()
            if isinstance(label_w, QLabel) and field_w is not None:
                if kw in label_w.text().lower():
                    return field_w
    raise AssertionError(f"Could not find form field matching {label_keyword!r}")


def _find_button(container: QWidget, exact_text: str) -> QPushButton:
    target = exact_text.strip().lower()
    for btn in container.findChildren(QPushButton):
        if btn.text().strip().lower() == target:
            return btn
    raise AssertionError(f"Could not find QPushButton with text {exact_text!r}")


def test_25_contracted_object_names_exist(qtbot: Any) -> None:
    win = _create_window(dataset_path=SAMPLE_DATA_PATH, theme="light")
    qtbot.addWidget(win)
    win.show()
    QApplication.processEvents()

    for name in CONTRACTED_OBJECT_NAMES:
        widget = _find_widget(win, name)
        assert widget is not None


def test_chronological_headers_free_cells_and_3hr_lab_span(qtbot: Any) -> None:
    win = _create_window(dataset_path=UIT_SEED_PATH, theme="light")
    qtbot.addWidget(win)
    win.show()
    QApplication.processEvents()

    table: QTableWidget = _find_widget(win, "timetable_table")
    assert table.rowCount() >= 5
    assert table.columnCount() >= 6

    headers = [
        table.horizontalHeaderItem(c).text() if table.horizontalHeaderItem(c) else ""
        for c in range(table.columnCount())
    ]
    expected_days = [d for d in WEEKDAYS_ORDER if d in headers]
    assert expected_days[:6] == list(WEEKDAYS_ORDER[:6])
    assert [headers.index(d) for d in expected_days] == sorted(
        headers.index(d) for d in expected_days
    )

    assert _table_contains(table, "Free")

    max_span = max(
        max(table.rowSpan(r, c), table.columnSpan(r, c))
        for r in range(table.rowCount())
        for c in range(table.columnCount())
    )
    assert max_span > 1, "Expected native setSpan() > 1 for 3-hr lab block"


def test_filters_generate_undo_redo_and_theme_toggle(qtbot: Any) -> None:
    ds, _ = JSONTimetableRepository().load(SAMPLE_DATA_PATH)
    empty_tt = Timetable("tt-empty", entries=[], status=TimetableStatus.DRAFT)
    win = _create_window(dataset=ds, timetable=empty_tt, theme="light")
    qtbot.addWidget(win)
    win.show()
    QApplication.processEvents()

    table: QTableWidget = _find_widget(win, "timetable_table")
    btn_gen: QPushButton = _find_widget(win, "btn_generate")
    btn_undo: QPushButton = _find_widget(win, "btn_undo")
    btn_redo: QPushButton = _find_widget(win, "btn_redo")
    btn_theme: QPushButton = _find_widget(win, "btn_theme_toggle")
    filter_sec: QComboBox = _find_widget(win, "filter_section_combo")
    filter_inst: QComboBox = _find_widget(win, "filter_instructor_combo")
    filter_room: QComboBox = _find_widget(win, "filter_room_combo")
    conflict_list = _find_widget(win, "conflict_list")

    initial_snap = _table_snapshot(table)
    assert not _table_contains(table, "CSE-301")

    qtbot.mouseClick(btn_gen, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: _table_contains(table, "CSE-301") and _table_contains(table, "CSC-302"),
        timeout=10000,
    )
    assert not any(_CONFLICT_CODE_RE.search(t) for t in _conflict_list_texts(conflict_list))
    generated_snap = _table_snapshot(table)

    # Filter by Section
    assert _select_combo_by_substring(filter_sec, "SEC-A")
    assert _table_contains(table, "CSE-301")
    assert not _table_contains(table, "CSC-302")
    filter_sec.setCurrentIndex(0)
    QApplication.processEvents()
    assert _table_contains(table, "CSC-302")

    # Filter by Instructor
    assert _select_combo_by_substring(filter_inst, "INST-4")
    assert _table_contains(table, "CSC-302")
    assert not _table_contains(table, "CSE-301")
    filter_inst.setCurrentIndex(0)
    QApplication.processEvents()

    # Filter by Room
    assert _select_combo_by_substring(filter_room, "CL-II")
    assert _table_contains(table, "CSE-301L") or _table_contains(table, "CSC-302L")
    assert not _table_contains(table, "CNS-302")
    filter_room.setCurrentIndex(0)
    QApplication.processEvents()

    # Undo & Redo
    qtbot.mouseClick(btn_undo, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: _table_snapshot(table) == initial_snap, timeout=5000)

    qtbot.mouseClick(btn_redo, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: _table_snapshot(table) == generated_snap, timeout=5000)

    # Theme toggle (Light <-> Dark)
    app = QApplication.instance()
    assert app is not None
    qss_light = (app.styleSheet() or "") + "\n" + (win.styleSheet() or "")
    qtbot.mouseClick(btn_theme, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    qss_dark = (app.styleSheet() or "") + "\n" + (win.styleSheet() or "")
    assert qss_dark != qss_light
    combined_lower = (qss_light + "\n" + qss_dark).lower()
    assert any(
        tok in combined_lower
        for tok in ("#0851a0", "#06366b", "#890c25", "#c89b3c", "#3699ff", "#1bc5bd")
    )

    qtbot.mouseClick(btn_theme, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    qss_toggled_back = (app.styleSheet() or "") + "\n" + (win.styleSheet() or "")
    assert qss_toggled_back == qss_light


def test_conflict_list_and_status_badge_valid_vs_conflicted(qtbot: Any) -> None:
    win_valid = _create_window(dataset_path=SAMPLE_DATA_PATH, theme="light")
    qtbot.addWidget(win_valid)
    win_valid.show()
    QApplication.processEvents()

    valid_conflicts = _conflict_list_texts(_find_widget(win_valid, "conflict_list"))
    valid_badge = _widget_text(_find_widget(win_valid, "status_badge")).strip().lower()
    assert not any(_CONFLICT_CODE_RE.search(t) for t in valid_conflicts)
    assert "approved" in valid_badge or "valid" in valid_badge

    win_bad = _create_window(dataset_path=CONFLICT_DEMO_PATH, theme="light")
    qtbot.addWidget(win_bad)
    win_bad.show()
    QApplication.processEvents()

    bad_conflicts = _conflict_list_texts(_find_widget(win_bad, "conflict_list"))
    bad_badge = _widget_text(_find_widget(win_bad, "status_badge")).strip().lower()
    joined = "\n".join(bad_conflicts)
    assert _CONFLICT_CODE_RE.search(joined) is not None
    assert "approved" not in bad_badge
    assert bad_badge != valid_badge


def test_ai_panel_confirmation_gate_reject_and_confirm(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_cfg"))
    ai_svc = AITimetableService(offline=True)

    win = _create_window(
        dataset_path=SAMPLE_DATA_PATH,
        theme="light",
        ai_service=ai_svc,
    )
    qtbot.addWidget(win)
    win.show()
    QApplication.processEvents()

    table: QTableWidget = _find_widget(win, "timetable_table")
    prompt_input: QLineEdit = _find_widget(win, "ai_prompt_input")
    btn_propose: QPushButton = _find_widget(win, "btn_ai_propose")
    btn_confirm: QPushButton = _find_widget(win, "btn_ai_confirm")
    btn_reject: QPushButton = _find_widget(win, "btn_ai_reject")
    btn_undo: QPushButton = _find_widget(win, "btn_undo")
    review_box = _find_widget(win, "ai_review_box")
    conflict_list = _find_widget(win, "conflict_list")

    before_grid = _table_snapshot(table)
    prompt_input.setText("Move CSE-301 to Tuesday 10:00")
    qtbot.mouseClick(btn_propose, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(
        lambda: bool(_widget_text(review_box).strip()) and btn_confirm.isEnabled(),
        timeout=10000,
    )
    assert _table_snapshot(table) == before_grid

    qtbot.mouseClick(btn_reject, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert _table_snapshot(table) == before_grid
    assert not btn_confirm.isEnabled()

    # Re-propose and confirm
    prompt_input.setText("Move CSE-301 to Tuesday 10:00")
    qtbot.mouseClick(btn_propose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: btn_confirm.isEnabled(), timeout=10000)

    qtbot.mouseClick(btn_confirm, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: _table_snapshot(table) != before_grid, timeout=5000)
    assert not any(_CONFLICT_CODE_RE.search(t) for t in _conflict_list_texts(conflict_list))

    qtbot.mouseClick(btn_undo, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: _table_snapshot(table) == before_grid, timeout=5000)


def test_dynamic_elective_swap_and_new_faculty_crud_refreshes_filters(
    qtbot: Any,
) -> None:
    win = _create_window(dataset_path=SAMPLE_DATA_PATH, theme="light")
    qtbot.addWidget(win)
    win.show()
    QApplication.processEvents()

    nav_tabs: QTabWidget = _find_widget(win, "nav_tabs")
    table: QTableWidget = _find_widget(win, "timetable_table")
    filter_inst: QComboBox = _find_widget(win, "filter_instructor_combo")
    btn_gen: QPushButton = _find_widget(win, "btn_generate")

    # 1. Onboard a new faculty member via CRUD Instructors view
    inst_tab = _select_tab_by_keyword(win, "instructor")
    assert inst_tab is not None
    inst_id_field = _find_form_field(inst_tab, "instructor id")
    inst_name_field = _find_form_field(inst_tab, "name")
    inst_init_field = _find_form_field(inst_tab, "initials")
    inst_dept_field = _find_form_field(inst_tab, "department")
    assert isinstance(inst_id_field, QLineEdit)
    assert isinstance(inst_name_field, QLineEdit)
    assert isinstance(inst_init_field, QLineEdit)
    assert isinstance(inst_dept_field, QLineEdit)

    inst_id_field.setText("INST-NEW")
    inst_name_field.setText("Dr. Zara Tariq")
    inst_init_field.setText("ZT")
    inst_dept_field.setText("Software Engineering")
    select_all_btn = _find_button(inst_tab, "Select All Slots")
    qtbot.mouseClick(select_all_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(_find_button(inst_tab, "Add"), Qt.MouseButton.LeftButton)
    QApplication.processEvents()

    assert _select_combo_by_substring(filter_inst, "INST-NEW") or _select_combo_by_substring(
        filter_inst, "Dr. Zara Tariq"
    ), "filter_instructor_combo did not refresh immediately after adding faculty"
    filter_inst.setCurrentIndex(0)
    QApplication.processEvents()

    # 2. Swap elective via CRUD Courses view (remove MSC-203, add CSE-499 assigned to INST-NEW)
    courses_tab = _select_tab_by_keyword(win, "course")
    assert courses_tab is not None
    cid_field = _find_form_field(courses_tab, "course id")
    title_field = _find_form_field(courses_tab, "title")
    c_inst_combo = _find_form_field(courses_tab, "instructor")
    c_sec_combo = _find_form_field(courses_tab, "section")
    c_sessions_spin = _find_form_field(courses_tab, "weekly sessions")
    c_dur_spin = _find_form_field(courses_tab, "duration")
    assert isinstance(cid_field, QLineEdit)
    assert isinstance(title_field, QLineEdit)
    assert isinstance(c_inst_combo, QComboBox)
    assert isinstance(c_sec_combo, QComboBox)
    assert isinstance(c_sessions_spin, QSpinBox)
    assert isinstance(c_dur_spin, QSpinBox)

    cid_field.setText("MSC-203")
    qtbot.mouseClick(_find_button(courses_tab, "Remove"), Qt.MouseButton.LeftButton)
    QApplication.processEvents()

    cid_field.setText("CSE-499")
    title_field.setText("Cloud Native Elective")
    assert _select_combo_by_substring(c_inst_combo, "INST-NEW")
    assert _select_combo_by_substring(c_sec_combo, "SEC-B")
    c_sessions_spin.setValue(2)
    c_dur_spin.setValue(60)
    for chk in courses_tab.findChildren(QCheckBox):
        chk.setChecked(False)
    qtbot.mouseClick(_find_button(courses_tab, "Add"), Qt.MouseButton.LeftButton)
    QApplication.processEvents()

    # 3. Return to timetable view, regenerate, and filter by new faculty without restarting
    nav_tabs.setCurrentIndex(0)
    QApplication.processEvents()
    qtbot.mouseClick(btn_gen, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: _table_contains(table, "CSE-499"), timeout=10000)
    assert not _table_contains(table, "MSC-203")

    assert _select_combo_by_substring(filter_inst, "INST-NEW")
    assert _table_contains(table, "CSE-499")
    assert not _table_contains(table, "CSE-301")


def test_clean_close_teardown_after_background_work(qtbot: Any) -> None:
    ds, _ = JSONTimetableRepository().load(SAMPLE_DATA_PATH)
    empty_tt = Timetable("tt-close", entries=[], status=TimetableStatus.DRAFT)
    win = _create_window(dataset=ds, timetable=empty_tt, theme="light")
    win.show()
    QApplication.processEvents()

    btn_gen: QPushButton = _find_widget(win, "btn_generate")
    qtbot.mouseClick(btn_gen, Qt.MouseButton.LeftButton)

    closed = win.close()
    assert closed is True
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


def test_drop_event_prefers_matching_lab_vs_lecture_slot(qtbot: Any) -> None:
    from src.ui.timetable_grid import TimetableGridWidget

    ds, tt = JSONTimetableRepository().load(UIT_SEED_PATH)
    grid = TimetableGridWidget()
    qtbot.addWidget(grid)
    grid.resize(900, 600)
    grid.refresh(ds, tt, tt.entries)
    grid.show()
    QApplication.processEvents()

    # Find Tuesday column and the 14:30 base row (shared by TUE_1430 55-min & TUE_1430_LAB 175-min)
    tue_col = next(
        c
        for c in range(grid.columnCount())
        if grid.horizontalHeaderItem(c) and grid.horizontalHeaderItem(c).text() == "Tuesday"
    )
    row_1430 = next(
        r
        for r in range(grid.rowCount())
        if grid.verticalHeaderItem(r)
        and grid.verticalHeaderItem(r).text().startswith("14:30")
    )
    target_item = grid.item(row_1430, tue_col)
    assert target_item is not None
    drop_pos = QPointF(grid.visualItemRect(target_item).center())

    lecture_entry = next(
        e for e in tt.entries if not ds.courses[e.course_id].requires_lab
    )
    lab_entry = next(
        e for e in tt.entries if ds.courses[e.course_id].requires_lab
    )

    emitted: list[tuple[str, str]] = []
    grid.entry_move_requested.connect(lambda eid, sid: emitted.append((eid, sid)))

    for entry in (lecture_entry, lab_entry):
        mime = QMimeData()
        mime.setData("application/x-uit-timetable-entry", entry.entry_id.encode("utf-8"))
        event = QDropEvent(
            drop_pos,
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        grid.dropEvent(event)
        assert event.isAccepted()

    assert emitted == [
        (lecture_entry.entry_id, "TUE_1430"),
        (lab_entry.entry_id, "TUE_1430_LAB"),
    ]
