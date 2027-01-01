"""CSV and UIT-branded ReportLab PDF timetable exporters.

Implements the export services specified in ``PROJECT.md`` Section 3 and
``SPEC.md`` Section 6.2 (FR-09 / F10):

- ``CSVExporter``: Exports chronological weekly grid (``mode="grid"``,
  ``WEEKDAYS_ORDER`` columns, ``"Free"`` empty slots) or flat row-per-entry
  CSV (``mode="flat"``), supporting optional ``section_id`` filtering.
- ``PDFExporter``: Exports UIT-branded landscape ReportLab PDF with header
  banner (``INSTITUTION_NAME``, ``INSTITUTION_DEPARTMENT``, ``UIT_BRAND_COLORS``),
  chronological ``WEEKDAYS_ORDER`` grid with XML-escaped ``Paragraph`` cells,
  ``"Free"`` empty cells, and bottom course/faculty legend table.

Zero GUI, network, or ``assert`` statements are permitted in this module.
"""

from __future__ import annotations

from collections.abc import Iterable
import csv
from html import escape as html_escape
import os
from pathlib import Path
import tempfile
from typing import Any, Protocol

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from src.models.config import (
    DEFAULT_WORKING_DAYS,
    INSTITUTION_DEPARTMENT,
    INSTITUTION_NAME,
    UIT_BRAND_COLORS,
    WEEKDAYS_ORDER,
)
from src.models.entities import ScheduleDataset, TimeSlot, Timetable, TimetableEntry
from src.models.errors import StorageError

_DAY_RANK: dict[str, int] = {day: idx for idx, day in enumerate(WEEKDAYS_ORDER)}


class _CsvWriter(Protocol):
    def writerow(self, row: Iterable[Any]) -> Any:
        ...


def _coerce_export_path(path: Path | str) -> Path:
    if isinstance(path, Path):
        return path
    if isinstance(path, str):
        stripped = path.strip()
        if not stripped:
            raise StorageError("Export output path must not be empty.")
        return Path(stripped)
    raise StorageError(
        f"Export output path must be a Path or str, got {type(path).__name__}."
    )


def _validate_export_args(
    timetable: Timetable,
    dataset: ScheduleDataset,
    section_id: str | None,
) -> None:
    if not isinstance(timetable, Timetable):
        raise TypeError(
            f"timetable must be a Timetable, got {type(timetable).__name__}."
        )
    if not isinstance(dataset, ScheduleDataset):
        raise TypeError(
            f"dataset must be a ScheduleDataset, got {type(dataset).__name__}."
        )
    if section_id is not None and (
        not isinstance(section_id, str) or not section_id.strip()
    ):
        raise ValueError("section_id must be a non-empty string or None.")


def _filter_entries(
    timetable: Timetable,
    section_id: str | None,
) -> list[TimetableEntry]:
    if section_id is None:
        return list(timetable.entries)
    clean_sec = section_id.strip()
    return [entry for entry in timetable.entries if entry.section_id == clean_sec]


def _ordered_weekdays(
    dataset: ScheduleDataset,
    entries: list[TimetableEntry],
) -> list[str]:
    """Return active weekdays strictly in chronological ``WEEKDAYS_ORDER``."""
    present: set[str] = set(dataset.working_days)
    for slot in dataset.time_slots.values():
        present.add(slot.day)
    for entry in entries:
        entry_slot = dataset.time_slots.get(entry.slot_id)
        if entry_slot is not None:
            present.add(entry_slot.day)
    ordered = [day for day in WEEKDAYS_ORDER if day in present]
    return ordered if ordered else list(DEFAULT_WORKING_DAYS)


def _ordered_time_windows(
    dataset: ScheduleDataset,
) -> list[tuple[int, int, str, str]]:
    """Return distinct ``(start_minutes, end_minutes, start_time, end_time)`` windows."""
    windows: dict[tuple[int, int], tuple[str, str]] = {}
    for slot in dataset.time_slots.values():
        key = (slot.start_minutes, slot.end_minutes)
        if key not in windows:
            windows[key] = (slot.start_time, slot.end_time)
    return [
        (start_m, end_m, times[0], times[1])
        for (start_m, end_m), times in sorted(windows.items())
    ]


def _sort_entries_chronologically(
    entries: list[TimetableEntry],
    dataset: ScheduleDataset,
) -> list[TimetableEntry]:
    slots = dataset.time_slots

    def _key(entry: TimetableEntry) -> tuple[int, int, int, str]:
        slot = slots.get(entry.slot_id)
        if slot is None:
            return (len(WEEKDAYS_ORDER), 10**6, 10**6, entry.entry_id)
        return (
            _DAY_RANK.get(slot.day, len(WEEKDAYS_ORDER)),
            slot.start_minutes,
            slot.end_minutes,
            entry.entry_id,
        )

    return sorted(entries, key=_key)


def _group_entries_by_cell(
    entries: list[TimetableEntry],
    dataset: ScheduleDataset,
) -> dict[tuple[str, int, int], list[TimetableEntry]]:
    grouped: dict[tuple[str, int, int], list[TimetableEntry]] = {}
    for entry in _sort_entries_chronologically(entries, dataset):
        slot: TimeSlot | None = dataset.time_slots.get(entry.slot_id)
        if slot is None:
            continue
        key = (slot.day, slot.start_minutes, slot.end_minutes)
        grouped.setdefault(key, []).append(entry)
    return grouped


def _format_cell_lines(
    entry: TimetableEntry,
    dataset: ScheduleDataset,
) -> list[str]:
    course = dataset.courses.get(entry.course_id)
    instructor = dataset.instructors.get(entry.instructor_id)
    course_title = course.title if course is not None else entry.course_id
    if instructor is not None:
        inst_label = (
            f"{instructor.name} ({instructor.initials})"
            if instructor.initials
            else instructor.name
        )
    else:
        inst_label = entry.instructor_id
    return [
        f"{entry.course_id} - {course_title}",
        f"Faculty: {inst_label}",
        f"Room: {entry.room_id} | Sec: {entry.section_id}",
    ]


class CSVExporter:
    """Export a ``Timetable`` to CSV in chronological ``grid`` or ``flat`` mode."""

    def export(
        self,
        path: Path | str,
        timetable: Timetable,
        dataset: ScheduleDataset,
        mode: str = "grid",
        section_id: str | None = None,
    ) -> Path:
        """Write timetable CSV to ``path`` and return the resolved ``Path``."""
        _validate_export_args(timetable, dataset, section_id)
        if not isinstance(mode, str):
            raise TypeError(f"mode must be a str, got {type(mode).__name__}.")
        normalized_mode = mode.strip().lower()
        if normalized_mode not in ("grid", "flat"):
            raise ValueError(
                f"Unsupported CSV export mode {mode!r}; expected 'grid' or 'flat'."
            )

        target = _coerce_export_path(path)
        if target.exists() and target.is_dir():
            raise StorageError(f"CSV export path is a directory: {target}")

        filtered = _filter_entries(timetable, section_id)

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                f"Failed to create directory for CSV export {target}: {exc}"
            ) from exc

        tmp_path: Path | None = None
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=str(target.parent),
            )
            tmp_path = Path(raw_tmp)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                if normalized_mode == "flat":
                    self._write_flat_rows(writer, filtered, dataset)
                else:
                    self._write_grid_rows(writer, filtered, dataset)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
            tmp_path = None
        except OSError as exc:
            raise StorageError(
                f"Failed to write CSV export to {target}: {exc}"
            ) from exc
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        return target

    def _write_flat_rows(
        self,
        writer: _CsvWriter,
        entries: list[TimetableEntry],
        dataset: ScheduleDataset,
    ) -> None:
        writer.writerow(
            [
                "entry_id",
                "day",
                "start_time",
                "end_time",
                "course_id",
                "course_title",
                "instructor_id",
                "instructor_name",
                "room_id",
                "section_id",
                "section_name",
            ]
        )
        for entry in _sort_entries_chronologically(entries, dataset):
            slot = dataset.time_slots.get(entry.slot_id)
            course = dataset.courses.get(entry.course_id)
            instructor = dataset.instructors.get(entry.instructor_id)
            section = dataset.sections.get(entry.section_id)
            writer.writerow(
                [
                    entry.entry_id,
                    slot.day if slot is not None else "",
                    slot.start_time if slot is not None else "",
                    slot.end_time if slot is not None else "",
                    entry.course_id,
                    course.title if course is not None else entry.course_id,
                    entry.instructor_id,
                    instructor.name if instructor is not None else entry.instructor_id,
                    entry.room_id,
                    entry.section_id,
                    section.name if section is not None else entry.section_id,
                ]
            )

    def _write_grid_rows(
        self,
        writer: _CsvWriter,
        entries: list[TimetableEntry],
        dataset: ScheduleDataset,
    ) -> None:
        days = _ordered_weekdays(dataset, entries)
        windows = _ordered_time_windows(dataset)
        cell_map = _group_entries_by_cell(entries, dataset)

        writer.writerow(["Time Slot", *days])
        for start_m, end_m, start_t, end_t in windows:
            row = [f"{start_t}-{end_t}"]
            for day in days:
                cell_entries = cell_map.get((day, start_m, end_m), [])
                if not cell_entries:
                    row.append("Free")
                else:
                    formatted = [
                        " | ".join(_format_cell_lines(ent, dataset))
                        for ent in cell_entries
                    ]
                    row.append(" ; ".join(formatted))
            writer.writerow(row)


class PDFExporter:
    """Export a ``Timetable`` as a UIT-branded landscape ReportLab PDF."""

    def export(
        self,
        path: Path | str,
        timetable: Timetable,
        dataset: ScheduleDataset,
        section_id: str | None = None,
        title: str | None = None,
    ) -> Path:
        """Render a landscape UIT University PDF timetable to ``path``."""
        _validate_export_args(timetable, dataset, section_id)
        if title is not None and not isinstance(title, str):
            raise TypeError(f"title must be a str or None, got {type(title).__name__}.")

        target = _coerce_export_path(path)
        if target.exists() and target.is_dir():
            raise StorageError(f"PDF export path is a directory: {target}")

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                f"Failed to create directory for PDF export {target}: {exc}"
            ) from exc

        filtered = _filter_entries(timetable, section_id)
        days = _ordered_weekdays(dataset, filtered)
        windows = _ordered_time_windows(dataset)
        cell_map = _group_entries_by_cell(filtered, dataset)

        page_size = landscape(letter)
        margin = 24.0
        usable_width = float(page_size[0] - (2.0 * margin))

        styles = getSampleStyleSheet()
        banner_title_style = ParagraphStyle(
            "UITBannerTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=13.0,
            leading=16.0,
            alignment=TA_CENTER,
            textColor=colors.HexColor(UIT_BRAND_COLORS["white"]),
            splitLongWords=1,
        )
        banner_sub_style = ParagraphStyle(
            "UITBannerSub",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.0,
            alignment=TA_CENTER,
            textColor=colors.HexColor(UIT_BRAND_COLORS["white"]),
            splitLongWords=1,
        )
        grid_hdr_style = ParagraphStyle(
            "UITGridHeader",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.0,
            leading=10.0,
            alignment=TA_CENTER,
            textColor=colors.HexColor(UIT_BRAND_COLORS["white"]),
            splitLongWords=1,
        )
        grid_time_style = ParagraphStyle(
            "UITGridTime",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.0,
            leading=8.8,
            alignment=TA_CENTER,
            textColor=colors.HexColor(UIT_BRAND_COLORS["deep_blue"]),
            splitLongWords=1,
        )
        grid_cell_style = ParagraphStyle(
            "UITGridCell",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=6.8,
            leading=8.4,
            alignment=TA_LEFT,
            textColor=colors.HexColor(UIT_BRAND_COLORS["ink_dark"]),
            splitLongWords=1,
        )
        free_cell_style = ParagraphStyle(
            "UITFreeCell",
            parent=styles["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=7.0,
            leading=8.5,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#7E8299"),
            splitLongWords=1,
        )
        legend_hdr_style = ParagraphStyle(
            "UITLegendHdr",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=9.5,
            alignment=TA_LEFT,
            textColor=colors.HexColor(UIT_BRAND_COLORS["white"]),
            splitLongWords=1,
        )
        legend_cell_style = ParagraphStyle(
            "UITLegendCell",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=7.0,
            leading=8.8,
            alignment=TA_LEFT,
            textColor=colors.HexColor(UIT_BRAND_COLORS["ink_dark"]),
            splitLongWords=1,
        )

        def _p(text: str, style: ParagraphStyle) -> Paragraph:
            safe_html = html_escape(text, quote=False).replace("\n", "<br/>")
            return Paragraph(safe_html, style)

        clean_title = (
            title.strip()
            if title is not None and title.strip()
            else f"{INSTITUTION_NAME} - Weekly Timetable ({timetable.term})"
        )
        section_label = "All Sections"
        if section_id is not None:
            sec_obj = dataset.sections.get(section_id.strip())
            section_label = (
                f"{sec_obj.section_id} ({sec_obj.name})"
                if sec_obj is not None
                else section_id.strip()
            )
        subtitle = (
            f"{INSTITUTION_NAME} | {INSTITUTION_DEPARTMENT} | "
            f"Term: {timetable.term} | Scope: {section_label} | "
            f"Status: {timetable.status.value.upper()}"
        )

        primary_blue = colors.HexColor(UIT_BRAND_COLORS["primary_blue"])
        deep_blue = colors.HexColor(UIT_BRAND_COLORS["deep_blue"])
        gold_accent = colors.HexColor(UIT_BRAND_COLORS["gold"])
        surface_alt = colors.HexColor("#F3F6F9")
        border_col = colors.HexColor("#CFD6E0")

        story: list[object] = []

        banner_table = Table(
            [
                [_p(clean_title, banner_title_style)],
                [_p(subtitle, banner_sub_style)],
            ],
            colWidths=[usable_width],
        )
        banner_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, 0), primary_blue),
                    ("BACKGROUND", (0, 1), (0, 1), deep_blue),
                    ("LINEBELOW", (0, 1), (0, 1), 2.0, gold_accent),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(banner_table)
        story.append(Spacer(1, 10))

        # Chronological weekly grid table
        time_col_w = 72.0
        day_col_w = (usable_width - time_col_w) / max(1, len(days))
        grid_rows: list[list[Paragraph]] = [
            [_p("Time Slot", grid_hdr_style)]
            + [_p(day, grid_hdr_style) for day in days]
        ]

        if not windows:
            grid_rows.append(
                [_p("--", grid_time_style)]
                + [_p("Free", free_cell_style) for _ in days]
            )
        else:
            for start_m, end_m, start_t, end_t in windows:
                row_cells: list[Paragraph] = [
                    _p(f"{start_t} - {end_t}", grid_time_style)
                ]
                for day in days:
                    cell_entries = cell_map.get((day, start_m, end_m), [])
                    if not cell_entries:
                        row_cells.append(_p("Free", free_cell_style))
                    else:
                        blocks = [
                            "\n".join(_format_cell_lines(ent, dataset))
                            for ent in cell_entries
                        ]
                        row_cells.append(_p("\n---\n".join(blocks), grid_cell_style))
                grid_rows.append(row_cells)

        grid_table = Table(
            grid_rows,
            colWidths=[time_col_w] + [day_col_w] * len(days),
            repeatRows=1,
        )
        grid_styles: list[tuple[object, ...]] = [
            ("BACKGROUND", (0, 0), (-1, 0), deep_blue),
            ("GRID", (0, 0), (-1, -1), 0.5, border_col),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for row_idx in range(1, len(grid_rows)):
            if row_idx % 2 == 0:
                grid_styles.append(
                    ("BACKGROUND", (0, row_idx), (-1, row_idx), surface_alt)
                )
        grid_table.setStyle(TableStyle(grid_styles))
        story.append(grid_table)
        story.append(Spacer(1, 12))

        # Bottom Course & Instructor Legend Table
        legend_rows: list[list[Paragraph]] = [
            [
                _p("Course ID", legend_hdr_style),
                _p("Course Title", legend_hdr_style),
                _p("C.Hrs", legend_hdr_style),
                _p("Instructor", legend_hdr_style),
                _p("Section", legend_hdr_style),
            ]
        ]
        seen_keys: set[tuple[str, str, str]] = set()
        for entry in _sort_entries_chronologically(filtered, dataset):
            key = (entry.course_id, entry.instructor_id, entry.section_id)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            course = dataset.courses.get(entry.course_id)
            inst = dataset.instructors.get(entry.instructor_id)
            sec = dataset.sections.get(entry.section_id)
            c_title = course.title if course is not None else entry.course_id
            c_hrs = course.credit_hours_label if course is not None else "--"
            inst_disp = (
                f"{inst.name} ({inst.initials or inst.instructor_id})"
                if inst is not None
                else entry.instructor_id
            )
            sec_disp = (
                f"{sec.section_id} - {sec.name}"
                if sec is not None
                else entry.section_id
            )
            legend_rows.append(
                [
                    _p(entry.course_id, legend_cell_style),
                    _p(c_title, legend_cell_style),
                    _p(c_hrs, legend_cell_style),
                    _p(inst_disp, legend_cell_style),
                    _p(sec_disp, legend_cell_style),
                ]
            )

        if len(legend_rows) == 1:
            legend_rows.append(
                [
                    _p("--", legend_cell_style),
                    _p("No scheduled sessions in current view.", legend_cell_style),
                    _p("--", legend_cell_style),
                    _p("--", legend_cell_style),
                    _p(section_label, legend_cell_style),
                ]
            )

        legend_widths = [
            usable_width * 0.14,
            usable_width * 0.34,
            usable_width * 0.08,
            usable_width * 0.24,
            usable_width * 0.20,
        ]
        legend_table = Table(legend_rows, colWidths=legend_widths, repeatRows=1)
        legend_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), primary_blue),
                    ("GRID", (0, 0), (-1, -1), 0.5, border_col),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(legend_table)

        tmp_path: Path | None = None
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp.pdf",
                dir=str(target.parent),
            )
            os.close(fd)
            tmp_path = Path(raw_tmp)
            doc = SimpleDocTemplate(
                str(tmp_path),
                pagesize=page_size,
                leftMargin=margin,
                rightMargin=margin,
                topMargin=margin,
                bottomMargin=margin,
                title=clean_title,
                author=INSTITUTION_NAME,
            )
            doc.build(story)
            os.replace(tmp_path, target)
            tmp_path = None
        except Exception as exc:
            raise StorageError(
                f"Failed to export PDF timetable to {target}: {exc}"
            ) from exc
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        return target


__all__ = [
    "CSVExporter",
    "PDFExporter",
]
