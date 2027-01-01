"""UIT Fall 2026 Academic Calendar & Verified Campus Facilities Dialog."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.models.config import (
    FALL_2026_ACADEMIC_CALENDAR,
    FALL_2026_CALENDAR_REF,
    FALL_2026_CALENDAR_UPDATED,
    INSTITUTION_ADDRESS,
    INSTITUTION_DEPARTMENT,
    INSTITUTION_NAME,
    INSTITUTION_UAN,
    INSTITUTION_WEBSITE,
    UIT_FACILITY_CATALOG,
)


class CalendarAndFacilitiesDialog(QDialog):
    """Reference dialog displaying UIT Fall 2026 Calendar and Facilities Catalog."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("calendar_dialog")
        self.setWindowTitle(f"{INSTITUTION_NAME} - Academic Calendar & Facilities")
        self.setMinimumSize(780, 480)

        layout = QVBoxLayout(self)

        header = QLabel(
            f"<b>{INSTITUTION_NAME}</b> — {INSTITUTION_DEPARTMENT}<br/>"
            f"Calendar Reference: <b>{FALL_2026_CALENDAR_REF}</b> "
            f"(Updated {FALL_2026_CALENDAR_UPDATED})<br/>"
            f"{INSTITUTION_ADDRESS} | {INSTITUTION_WEBSITE} | UAN: {INSTITUTION_UAN}",
            self,
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_calendar_tab(), "Fall 2026 Academic Calendar")
        tabs.addTab(self._build_facilities_tab(), "UIT Campus Facilities && Labs")
        layout.addWidget(tabs)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    def _build_calendar_tab(self) -> QWidget:
        table = QTableWidget(len(FALL_2026_ACADEMIC_CALENDAR), 5, self)
        table.setObjectName("academic_calendar_table")
        table.setHorizontalHeaderLabels(
            ["Event", "Start Date", "End Date", "Week", "Category"]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        for r, item in enumerate(FALL_2026_ACADEMIC_CALENDAR):
            vals = (
                str(item["event"]),
                str(item["start_date"]),
                str(item["end_date"]),
                str(item["week"]),
                str(item["category"]),
            )
            for c, val in enumerate(vals):
                table.setItem(r, c, QTableWidgetItem(val))
        return table

    def _build_facilities_tab(self) -> QWidget:
        table = QTableWidget(len(UIT_FACILITY_CATALOG), 7, self)
        table.setObjectName("facilities_catalog_table")
        table.setHorizontalHeaderLabels(
            [
                "Room ID",
                "Facility Name",
                "Type",
                "Capacity",
                "Verified",
                "Equipment / Facilities",
                "In-Charge",
            ]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        for r, item in enumerate(UIT_FACILITY_CATALOG):
            vals = (
                str(item["room_id"]),
                str(item["name"]),
                str(item["room_type"]),
                str(item["capacity"]),
                "Yes" if bool(item["verified_capacity"]) else "Default",
                str(item["facilities"]),
                str(item["in_charge"]),
            )
            for c, val in enumerate(vals):
                table.setItem(r, c, QTableWidgetItem(val))
        return table


__all__ = ["CalendarAndFacilitiesDialog"]
