"""Desktop GUI entry point for the UIT University Smart Timetable Generator."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import os
from pathlib import Path
import sys
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QWidget

from src.ai.assistant import AITimetableService
from src.core.service import SchedulerService
from src.models.entities import ScheduleDataset, Timetable
from src.models.errors import StorageError, TimetableError
from src.services.persistence import JSONTimetableRepository, SQLiteTimetableRepository
from src.ui.main_window import MainWindow
from src.ui.theme import normalize_theme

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


def resolve_resource_path(relative_path: str | Path) -> Path:
    """Resolve bundled data/asset paths cleanly under source or PyInstaller."""
    base = Path(
        getattr(
            sys,
            "_MEIPASS",
            Path(__file__).resolve().parent.parent,
        )
    )
    return base / relative_path


def _load_dataset_and_timetable(
    path: Path,
) -> tuple[ScheduleDataset, Timetable]:
    if path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        return SQLiteTimetableRepository().load(path)
    return JSONTimetableRepository().load(path)


def create_main_window(
    dataset_path: Path | str | None = None,
    *,
    service: SchedulerService | None = None,
    dataset: ScheduleDataset | None = None,
    timetable: Timetable | None = None,
    theme: str = "light",
    ai_service: AITimetableService | None = None,
) -> MainWindow:
    """Construct a configured ``MainWindow`` for runtime or deterministic testing."""
    normalized_theme = normalize_theme(theme)

    resolved_service = service
    if resolved_service is None:
        if dataset is not None:
            resolved_service = SchedulerService(dataset, timetable=timetable)
        elif dataset_path is not None:
            loaded_ds, loaded_tt = _load_dataset_and_timetable(Path(dataset_path))
            resolved_service = SchedulerService(loaded_ds, timetable=loaded_tt)
        else:
            default_seed = resolve_resource_path("data/sample_data.json")
            if default_seed.is_file():
                loaded_ds, loaded_tt = _load_dataset_and_timetable(default_seed)
                resolved_service = SchedulerService(loaded_ds, timetable=loaded_tt)
            else:
                resolved_service = SchedulerService(
                    ScheduleDataset(), timetable=timetable
                )

    return MainWindow(
        service=resolved_service,
        theme=normalized_theme,
        ai_service=ai_service,
    )


def _verify_contracted_widgets(window: MainWindow) -> None:
    missing: list[str] = []
    for name in CONTRACTED_OBJECT_NAMES:
        if window.objectName() == name:
            continue
        widget: Any = window.findChild(QWidget, name)
        if widget is None:
            widget = window.findChild(QObject, name)
        if widget is None:
            missing.append(name)
    if missing:
        raise RuntimeError(
            f"Missing contracted Qt widget objectName(s): {missing}"
        )


def build_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for ``python -m src.main``."""
    parser = argparse.ArgumentParser(
        prog="uit-timetable-gui",
        description="UIT University Smart University Timetable Generator (Desktop GUI)",
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default=None,
        help="Path to initial schedule JSON or SQLite file.",
    )
    parser.add_argument(
        "--theme",
        type=str,
        choices=("light", "dark"),
        default="light",
        help="Initial UI theme ('light' or 'dark').",
    )
    parser.add_argument(
        "--headless-smoke",
        action="store_true",
        help="Construct and verify the window headlessly, then exit cleanly.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Launch the PySide6 desktop GUI application."""
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.headless_smoke and "QT_QPA_PLATFORM" not in os.environ:
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "offscreen"

    app = QApplication.instance()
    if app is None:
        app = QApplication(["uit-timetable-generator"])

    try:
        window = create_main_window(
            dataset_path=args.dataset,
            theme=args.theme,
        )
    except (StorageError, TimetableError, OSError, ValueError) as exc:
        print(f"Error loading timetable: {exc}", file=sys.stderr)
        return 3 if isinstance(exc, StorageError) else 1

    window.show()
    app.processEvents()

    if args.headless_smoke:
        try:
            _verify_contracted_widgets(window)
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            window.close()
            app.processEvents()
            return 1
        window.close()
        app.processEvents()
        return 0

    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
