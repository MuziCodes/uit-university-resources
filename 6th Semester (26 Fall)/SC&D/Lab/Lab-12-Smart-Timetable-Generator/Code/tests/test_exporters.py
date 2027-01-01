"""Black-box acceptance and regression tests for ``src.services.exporters``.

Covers ``CSVExporter`` (``grid`` and ``flat`` modes, chronological
``WEEKDAYS_ORDER`` column ordering, ``"Free"`` empty cells, ``section_id``
filtering, CSV/XML special characters) and ``PDFExporter`` (valid ``%PDF-``
output verified via both ``pypdf`` and ``pdfplumber``, ``section_id`` filtering,
and XML escaping for ``<>&``).
"""

from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest

import pdfplumber
from pypdf import PdfReader

from src.models import (
    Classroom,
    Course,
    INSTITUTION_DEPARTMENT,
    INSTITUTION_NAME,
    Instructor,
    RoomType,
    ScheduleDataset,
    SchedulePolicy,
    StorageError,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
    WEEKDAYS_ORDER,
)
from src.services.exporters import CSVExporter, PDFExporter


def _build_export_fixture(
    *,
    working_days: list[str] | None = None,
) -> tuple[ScheduleDataset, Timetable]:
    """Create a multi-section dataset & timetable with special XML/CSV characters."""
    days = working_days or [
        "Friday",
        "Monday",
        "Saturday",
        "Thursday",
        "Tuesday",
        "Wednesday",
    ]
    slots = {
        "MON_0830": TimeSlot("MON_0830", "Monday", "08:30", "09:25", is_lab_slot=False),
        "TUE_0930": TimeSlot("TUE_0930", "Tuesday", "09:30", "10:25", is_lab_slot=False),
        "WED_0830": TimeSlot("WED_0830", "Wednesday", "08:30", "09:25", is_lab_slot=False),
        "FRI_0830": TimeSlot("FRI_0830", "Friday", "08:30", "09:25", is_lab_slot=False),
        "SAT_1330": TimeSlot("SAT_1330", "Saturday", "13:30", "16:25", is_lab_slot=True),
    }
    all_slot_ids = list(slots.keys())
    instructors = {
        "I-1": Instructor(
            "I-1",
            "Dr. Ayesha & Khan <PhD>",
            available_slot_ids=all_slot_ids,
            initials="AK",
        ),
        "I-2": Instructor(
            "I-2",
            "Engr. Bilal, O'Neil > Senior",
            available_slot_ids=all_slot_ids,
            initials="BO",
        ),
    }
    classrooms = {
        "R-201": Classroom("R-201", capacity=55, room_type=RoomType.LECTURE, name="Room 201"),
        "CL-I": Classroom("CL-I", capacity=72, room_type=RoomType.COMPUTER_LAB, name="Lab 1"),
    }
    sections = {
        "SEC-A": StudentSection("SEC-A", "BSSE-5A <Morning>", size=45),
        "SEC-B": StudentSection("SEC-B", "BSSE-5B & Evening", size=35),
    }
    courses = {
        "CSE-301": Course(
            "CSE-301",
            "Software <Construction> & Design, Part I",
            instructor_id="I-1",
            section_id="SEC-A",
            weekly_sessions=2,
            requires_lab=False,
        ),
        "CSE-301L": Course(
            "CSE-301L",
            "Software Construction Lab",
            instructor_id="I-1",
            section_id="SEC-A",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        ),
        "CSC-205": Course(
            "CSC-205",
            "Operating Systems",
            instructor_id="I-2",
            section_id="SEC-B",
            weekly_sessions=1,
            requires_lab=False,
        ),
    }
    dataset = ScheduleDataset(
        courses=courses,
        instructors=instructors,
        classrooms=classrooms,
        sections=sections,
        time_slots=slots,
        working_days=days,
        policy=SchedulePolicy(),
    )
    timetable = Timetable(
        "TT-EXP",
        status=TimetableStatus.APPROVED,
        term="Fall 2026",
        entries=[
            TimetableEntry("E-4", "CSE-301L", "I-1", "CL-I", "SEC-A", "SAT_1330"),
            TimetableEntry("E-2", "CSC-205", "I-2", "R-201", "SEC-B", "TUE_0930"),
            TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
            TimetableEntry("E-3", "CSE-301", "I-1", "R-201", "SEC-A", "FRI_0830"),
        ],
    )
    return dataset, timetable


class TestCSVExporter(unittest.TestCase):
    """Black-box acceptance tests for ``CSVExporter``."""

    def setUp(self) -> None:
        self.exporter = CSVExporter()

    def test_grid_mode_uses_chronological_weekdays_and_free_cells(self) -> None:
        dataset, timetable = _build_export_fixture()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "grid.csv"
            returned = self.exporter.export(out_path, timetable, dataset, mode="grid")
            self.assertEqual(returned, out_path)
            self.assertTrue(out_path.is_file())

            with out_path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))

            self.assertGreaterEqual(len(rows), 4)
            header = rows[0]
            day_columns = header[1:]
            expected_days = [
                day for day in WEEKDAYS_ORDER if day in set(dataset.working_days)
            ]
            self.assertEqual(day_columns, expected_days)
            # Never alphabetical (Friday would be first alphabetically)
            self.assertEqual(day_columns[0], "Monday")
            self.assertEqual(day_columns[-1], "Saturday")

            # Time rows ordered chronologically (08:30 before 09:30 before 13:30)
            row_labels = [row[0] for row in rows[1:]]
            self.assertEqual(
                row_labels,
                ["08:30-09:25", "09:30-10:25", "13:30-16:25"],
            )

            # Empty cells labeled "Free"; populated cells include course/room/section/instructor
            mon_0830 = rows[1][1]
            self.assertIn("CSE-301", mon_0830)
            self.assertIn("Software <Construction> & Design, Part I", mon_0830)
            self.assertIn("R-201", mon_0830)
            self.assertIn("SEC-A", mon_0830)

            # Wednesday 08:30 has no entry -> "Free"
            wed_idx = header.index("Wednesday")
            self.assertEqual(rows[1][wed_idx], "Free")
            # Monday 13:30 -> "Free"
            self.assertEqual(rows[3][1], "Free")

    def test_flat_mode_chronological_order_and_special_characters(self) -> None:
        dataset, timetable = _build_export_fixture()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "flat.csv"
            self.exporter.export(out_path, timetable, dataset, mode="flat")

            with out_path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))

            self.assertEqual(
                rows[0],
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
                ],
            )
            data_rows = rows[1:]
            self.assertEqual(len(data_rows), 4)
            # Chronological order: Monday -> Tuesday -> Friday -> Saturday
            self.assertEqual([r[1] for r in data_rows], ["Monday", "Tuesday", "Friday", "Saturday"])
            self.assertEqual(
                data_rows[0][5], "Software <Construction> & Design, Part I"
            )
            self.assertEqual(data_rows[0][7], "Dr. Ayesha & Khan <PhD>")
            self.assertEqual(data_rows[1][7], "Engr. Bilal, O'Neil > Senior")

    def test_section_filtering_and_invalid_mode(self) -> None:
        dataset, timetable = _build_export_fixture()
        with tempfile.TemporaryDirectory() as tmpdir:
            flat_filtered = Path(tmpdir) / "sec_a_flat.csv"
            self.exporter.export(
                flat_filtered, timetable, dataset, mode="flat", section_id="SEC-A"
            )
            with flat_filtered.open("r", encoding="utf-8", newline="") as handle:
                flat_rows = list(csv.reader(handle))
            self.assertEqual(len(flat_rows[1:]), 3)
            self.assertTrue(all(r[9] == "SEC-A" for r in flat_rows[1:]))
            self.assertFalse(any("CSC-205" in ",".join(r) for r in flat_rows[1:]))

            grid_filtered = Path(tmpdir) / "sec_a_grid.csv"
            self.exporter.export(
                grid_filtered, timetable, dataset, mode="grid", section_id="SEC-A"
            )
            grid_text = grid_filtered.read_text(encoding="utf-8")
            self.assertIn("CSE-301", grid_text)
            self.assertNotIn("CSC-205", grid_text)
            self.assertIn("Free", grid_text)

            with self.assertRaises((ValueError, StorageError)):
                self.exporter.export(
                    Path(tmpdir) / "bad.csv", timetable, dataset, mode="invalid_mode"
                )


class TestPDFExporter(unittest.TestCase):
    """Black-box acceptance tests for ``PDFExporter``."""

    def setUp(self) -> None:
        self.exporter = PDFExporter()

    def _extract_all_text(self, pdf_path: Path) -> tuple[str, str]:
        reader = PdfReader(str(pdf_path))
        pypdf_text = "\n".join((page.extract_text() or "") for page in reader.pages)
        with pdfplumber.open(str(pdf_path)) as pdf:
            plumber_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
        return pypdf_text, plumber_text

    def test_pdf_export_valid_document_content_and_chronological_days(self) -> None:
        dataset, timetable = _build_export_fixture()
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "timetable.pdf"
            returned = self.exporter.export(pdf_path, timetable, dataset)
            self.assertEqual(returned, pdf_path)
            self.assertTrue(pdf_path.is_file())
            raw_bytes = pdf_path.read_bytes()
            self.assertTrue(raw_bytes.startswith(b"%PDF-"))
            self.assertGreater(len(raw_bytes), 1024)

            pypdf_text, plumber_text = self._extract_all_text(pdf_path)
            for text in (pypdf_text, plumber_text):
                self.assertIn(INSTITUTION_NAME, text)
                self.assertIn(INSTITUTION_DEPARTMENT, text)
                self.assertIn("Fall 2026", text)
                self.assertIn("CSE-301", text)
                self.assertIn("CSC-205", text)
                self.assertIn("R-201", text)
                self.assertIn("CL-I", text)
                self.assertIn("Free", text)

            # Verify chronological weekday ordering in extracted table/header
            mon_pos = plumber_text.find("Monday")
            tue_pos = plumber_text.find("Tuesday")
            wed_pos = plumber_text.find("Wednesday")
            fri_pos = plumber_text.find("Friday")
            sat_pos = plumber_text.find("Saturday")
            self.assertNotEqual(mon_pos, -1)
            self.assertTrue(mon_pos < tue_pos < wed_pos < fri_pos < sat_pos)

    def test_section_filtering_and_xml_escaping(self) -> None:
        dataset, timetable = _build_export_fixture()
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "sec_a_escaped.pdf"
            custom_title = "BSSE-5A <Spring> & Fall > Export"
            self.exporter.export(
                pdf_path,
                timetable,
                dataset,
                section_id="SEC-A",
                title=custom_title,
            )
            self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))
            pypdf_text, plumber_text = self._extract_all_text(pdf_path)
            for text in (pypdf_text, plumber_text):
                self.assertIn("CSE-301", text)
                self.assertIn("BSSE-5A <Spring> & Fall > Export", text)
                self.assertNotIn("CSC-205", text)
                self.assertIn("Free", text)


if __name__ == "__main__":
    unittest.main()
