"""Desktop GUI Presentation Layer exports (PySide6-Essentials)."""

from __future__ import annotations

from .ai_panel import AIPanelWidget
from .assets import UIT_CREST_SVG, render_svg_icon, render_svg_pixmap
from .calendar_dialog import CalendarAndFacilitiesDialog
from .crud_views import CrudWorkspaceWidget
from .edit_dialog import EditEntryDialog
from .main_window import MainWindow
from .settings_dialog import SettingsDialog
from .theme import apply_theme, build_stylesheet, normalize_theme
from .timetable_grid import TimetableGridWidget
from .workers import FunctionRunnable, WorkerManager, WorkerSignals

__all__ = [
    "AIPanelWidget",
    "CalendarAndFacilitiesDialog",
    "CrudWorkspaceWidget",
    "EditEntryDialog",
    "FunctionRunnable",
    "MainWindow",
    "SettingsDialog",
    "TimetableGridWidget",
    "UIT_CREST_SVG",
    "WorkerManager",
    "WorkerSignals",
    "apply_theme",
    "build_stylesheet",
    "normalize_theme",
    "render_svg_icon",
    "render_svg_pixmap",
]
