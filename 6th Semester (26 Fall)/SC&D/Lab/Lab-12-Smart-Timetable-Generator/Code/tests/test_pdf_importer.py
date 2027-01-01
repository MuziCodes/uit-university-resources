"""Black-box acceptance and regression tests for ``src.services.pdf_importer`` and ``data/``.

Covers:
1. Real bundled ``data/fixtures/uit_bsse_fall2026.pdf`` import
2. Synthetic ReportLab ``e-du Smartz`` PDFs exercising all 9 edge cases:
   - 12-hour AM/PM disambiguation (``01:30..06:25`` -> PM)
   - Continuation legend pages
   - ``'Records Not Found'`` pages
   - All 8 course-code formats & nested/stray parentheses
   - Dual Theory + Practical identical course codes & ``0 + 0`` credit fallback
   - Blank visiting-faculty legends back-filled from grid cells + ``DT``/``TBC*`` placeholders
   - Case & whitespace normalization for faculty + chronological ``WEEKDAYS_ORDER``
   - ``-B/-C/-D`` & ``(B)`` room aliases + generic future term (``Spring 2027``) offering tags
   - ``import_directory`` multi-PDF course-code collision disambiguation
3. ``PDFImportError`` on missing, non-PDF, corrupt, or table-less PDFs/directories
4. Contract verification of ``data/sample_data.json``, ``data/conflict_demo.json``,
   and ``data/uit_fall2026_bsse_seed.json``.
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.core.scheduler import CSPBacktrackingStrategy
from src.core.validator import ConstraintValidator
from src.models import (
    CONSTRAINT_PLACEHOLDER_WARNING,
    PDFImportError,
    RoomType,
    ScheduleDataset,
    Timetable,
    TimetableStatus,
    WEEKDAYS_ORDER,
)
from src.services.pdf_importer import EduSmartzPDFAdapter, PDFImportResult
from src.services.persistence import JSONTimetableRepository

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DATA_DIR = _REPO_ROOT / "data"
_FIXTURE_PDF = _DATA_DIR / "fixtures" / "uit_bsse_fall2026.pdf"

_GRID_STYLE = TableStyle(
    [
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("FONTSIZE", (0, 0), (-1, -1), 6.5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
)


def _build_edusmartz_pdf(path: Path, pages_spec: list[dict[str, object]]) -> Path:
    """Render a synthetic ``e-du Smartz`` PDF with ReportLab tables extractable by pdfplumber."""
    doc = SimpleDocTemplate(
        str(path),
        pagesize=landscape(A4),
        leftMargin=18,
        rightMargin=18,
        topMargin=18,
        bottomMargin=18,
    )
    styles = getSampleStyleSheet()
    story: list[object] = []

    for idx, page in enumerate(pages_spec):
        if idx > 0:
            story.append(PageBreak())

        if page.get("records_not_found"):
            story.append(Paragraph("Records Not Found", styles["Normal"]))
            continue

        term = page.get("term")
        section = page.get("section")
        if term and section:
            header_table = Table(
                [[f"Time Table: {term}"], [str(section)]],
                colWidths=[760],
            )
            header_table.setStyle(_GRID_STYLE)
            story.append(header_table)
            story.append(Spacer(1, 6))

        grid_rows = page.get("grid_rows")
        if isinstance(grid_rows, list) and grid_rows:
            col_count = len(grid_rows[0])
            col_w = [68.0] + [(760.0 - 68.0) / max(1, col_count - 1)] * (col_count - 1)
            grid_table = Table(grid_rows, colWidths=col_w)
            grid_table.setStyle(_GRID_STYLE)
            story.append(grid_table)
            story.append(Spacer(1, 6))

        legend_rows = page.get("legend_rows")
        if isinstance(legend_rows, list) and legend_rows:
            legend_table = Table(legend_rows, colWidths=[95, 250, 55, 95, 265])
            legend_table.setStyle(_GRID_STYLE)
            story.append(legend_table)

    doc.build(story)
    return path


class TestBundledFixtureAndSeedData(unittest.TestCase):
    """Verify bundled UIT PDF fixture and seed JSON dataset contracts."""

    def test_bundled_uit_bsse_fall2026_pdf_imports_cleanly(self) -> None:
        self.assertTrue(_FIXTURE_PDF.is_file(), f"Missing fixture PDF: {_FIXTURE_PDF}")
        adapter = EduSmartzPDFAdapter()
        result = adapter.import_pdf(_FIXTURE_PDF)

        self.assertIsInstance(result, PDFImportResult)
        self.assertIsInstance(result.dataset, ScheduleDataset)
        self.assertIsInstance(result.timetable, Timetable)
        self.assertGreater(result.sessions_imported, 0)
        self.assertGreater(result.pages_parsed, 0)
        self.assertEqual(len(result.timetable.entries), result.sessions_imported)

        # Days follow chronological WEEKDAYS_ORDER, never alphabetical
        day_indices = [WEEKDAYS_ORDER.index(d) for d in result.dataset.working_days]
        self.assertEqual(day_indices, sorted(day_indices))
        slot_indices = [
            WEEKDAYS_ORDER.index(slot.day) for slot in result.dataset.sorted_time_slots()
        ]
        self.assertEqual(slot_indices, sorted(slot_indices))

        # Contains placeholder warning(s) for DT / TBC*
        warning_ids = {w.constraint_id for w in result.warnings}
        self.assertIn(CONSTRAINT_PLACEHOLDER_WARNING, warning_ids)

        # Validator runs cleanly over imported dataset & timetable
        validator = ConstraintValidator()
        all_diags = validator.validate_timetable(result.timetable, result.dataset)
        self.assertIsInstance(all_diags, list)

    def test_bundled_sample_data_contract_and_schedulability(self) -> None:
        sample_path = _DATA_DIR / "sample_data.json"
        self.assertTrue(sample_path.is_file(), f"Missing seed file: {sample_path}")
        ds, tt = JSONTimetableRepository().load(sample_path)

        self.assertGreaterEqual(len(ds.courses), 6)
        lab_courses = [c for c in ds.courses.values() if c.requires_lab]
        self.assertGreaterEqual(len(lab_courses), 2)
        self.assertGreaterEqual(len(ds.instructors), 4)
        self.assertGreaterEqual(len(ds.classrooms), 4)
        self.assertTrue(any(not r.is_lab for r in ds.classrooms.values()))
        self.assertTrue(any(r.room_type is RoomType.COMPUTER_LAB for r in ds.classrooms.values()))
        self.assertGreaterEqual(len(ds.sections), 2)

        for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"):
            self.assertIn(day, ds.working_days)
            day_slots = [s for s in ds.time_slots.values() if s.day == day]
            self.assertGreaterEqual(len(day_slots), 4)

        self.assertIsInstance(tt, Timetable)
        gen = CSPBacktrackingStrategy().generate(ds, seed=42)
        self.assertTrue(gen.success, f"sample_data.json not schedulable: {gen.diagnostics}")
        self.assertTrue(ConstraintValidator().is_valid(gen.timetable, ds))

    def test_bundled_conflict_demo_contract(self) -> None:
        conflict_path = _DATA_DIR / "conflict_demo.json"
        self.assertTrue(conflict_path.is_file(), f"Missing conflict demo: {conflict_path}")
        ds, tt = JSONTimetableRepository().load(conflict_path)

        self.assertIn(tt.status, (TimetableStatus.DRAFT, TimetableStatus.INVALID))
        conflicts = ConstraintValidator().validate_timetable(tt, ds)
        errors = [c for c in conflicts if c.is_error]
        self.assertGreaterEqual(len(errors), 2)
        self.assertFalse(ConstraintValidator().is_valid(tt, ds))

    def test_bundled_uit_fall2026_bsse_seed_is_conflict_free(self) -> None:
        seed_path = _DATA_DIR / "uit_fall2026_bsse_seed.json"
        self.assertTrue(seed_path.is_file(), f"Missing BS-SE seed: {seed_path}")
        ds, tt = JSONTimetableRepository().load(seed_path)

        validator = ConstraintValidator()
        conflicts = validator.validate_timetable(tt, ds)
        errors = [c for c in conflicts if c.is_error]
        self.assertEqual(errors, [], f"BS-SE seed had unexpected errors: {errors}")
        self.assertTrue(validator.is_valid(tt, ds))
        self.assertGreater(len(tt.entries), 0)
        if "CL-I" in ds.classrooms:
            self.assertEqual(ds.classrooms["CL-I"].capacity, 72)


class TestEduSmartzPDFAdapterEdgeCases(unittest.TestCase):
    """Comprehensive synthetic tests covering all 9 UIT e-du Smartz PDF edge cases."""

    def setUp(self) -> None:
        self.adapter = EduSmartzPDFAdapter()

    def test_all_nine_edusmartz_edge_cases_and_spring_2027_term(self) -> None:
        # Page 1: Semester I (Spring 2027), alphabetical grid rows, 8 code formats,
        # dual Theory+Practical identical code ECE320, 0+0 credit fallback, 12-hr PM slots,
        # blank visiting faculty 818, DT/TBC* placeholders, case-normalized MUR/MuR,
        # -B/-C/-D and (B) room aliases, plus continuation legend on Page 2!
        page1_grid = [
            [
                "Period/Time\nDays",
                "08:30 -\n09:25",
                "01:30 -\n02:25",
                "02:30 -\n05:25",
                "03:30 -\n06:25",
            ],
            [
                "Wednesday",
                "Applied Physics\n(HSC-121(T))\nSyed Hafeez-Ur- Rahman (MuR)\nR-203-B\n"
                "Spring 2027-27SP-BS SE-HSC-121(T)-A-9001",
                "Discrete Math\n(ELE111T)\nDummy Test (DT)\nR-002 (B)\n"
                "Spring 2027-27SP-BS SE-ELE111T-A-9002",
                "Digital Systems\n(ECE320)\nVisiting 818 (818)\nCL-I\n"
                "Spring 2027-27SP-BS SE-ECE320-A-9003",
                "",
            ],
            [
                "Monday",
                "Intro Comp\n(CSC-102T)\nSyed Hafeez- Ur-Rahman (MUR)\nR-302-D\n"
                "Spring 2027-27SP-BS SE-CSC-102T-A-9004",
                "Tech Writing\n(BBA302)\nDummy Test (DT)\nNEW-ROOM-99\n"
                "Spring 2027-27SP-BS SE-BBA302-A-9005",
                "Prog Lab\n((CMP116L)\nTo Be Confirmed (TBC.)\nCL-II-B\n"
                "Spring 2027-27SP-BS SE-CMP116L-A-9006",
                "Software Lab\n(CSE-301 (P))\nEngr. Tariq (ET)\nCL-I\n"
                "Spring 2027-27SP-BS SE-CSE-301(P)-A-9007",
            ],
            [
                "Friday",
                "Engg Ethics\n(ECE320)\nEngr. Tariq (ET)\nR-201\n"
                "Spring 2027-27SP-BS SE-ECE320-A-9008",
                "Design Studio\n(SED327(P))\nDr. Nadia (ND)\nCL-II-B\n"
                "Spring 2027-27SP-BS SE-SED327(P)-A-9009",
                "Fund Lab\n(CSC-102L)\nDr. Nadia (ND)\nCL-I\n"
                "Spring 2027-27SP-BS SE-CSC-102L-A-9010",
                "Data Comm Lab\n(CSC- 203 (P))\nDummy Test (DT)\nCL-II-B\n"
                "Spring 2027-27SP-BS SE-CSC-203(P)-A-9011",
            ],
        ]
        page1_legend = [
            ["Course No.", "Course Name", "C.Hrs", "Lec / Practical", "Faculty"],
            ["Theory", "", "", "", ""],
            ["HSC-121(T)", "Applied Physics", "3 + 0", "Lecture", "Syed Hafeez-Ur- Rahman (MuR)"],
            ["ELE111T", "Discrete Math", "0 + 0", "Lecture", "Dummy Test (DT)"],
            ["CSC-102T", "Intro Comp", "3 + 0", "Lecture", "Syed Hafeez- Ur-Rahman (MUR)"],
            ["BBA302", "Tech Writing", "2 + 0", "Lecture", ""],
            ["ECE320", "Engg Ethics", "0 + 0", "Lecture", "Engr. Tariq (ET)"],
        ]
        # Page 2: Continuation legend (no header/grid!) with Practical ECE320 + blank faculty 818
        page2_cont_legend = [
            ["Practical", "", "", "", ""],
            ["ECE320", "Digital Systems", "0 + 0", "Practical", ""],
            ["CMP116L", "Prog Lab", "0 + 1", "Practical", "To Be Confirmed (TBC.)"],
            ["CSE-301 (P)", "Software Lab", "0 + 1", "Practical", "Engr. Tariq (ET)"],
            ["SED327(P)", "Design Studio", "0 + 1", "Practical", "Dr. Nadia (ND)"],
            ["CSC-102L", "Fund Lab", "0 + 1", "Practical", "Dr. Nadia (ND)"],
            ["CSC- 203 (P)", "Data Comm Lab", "0 + 1", "Practical", "Dummy Test (DT)"],
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "spring2027_edge_cases.pdf"
            _build_edusmartz_pdf(
                pdf_path,
                [
                    {
                        "term": "Spring 2027",
                        "section": (
                            "Semester I - Bachelor Of Science Software Engineering (4YR) - A"
                        ),
                        "grid_rows": page1_grid,
                        "legend_rows": page1_legend,
                    },
                    {"legend_rows": page2_cont_legend},
                    {"records_not_found": True},
                ],
            )
            result = self.adapter.import_pdf(pdf_path)

        ds = result.dataset
        tt = result.timetable

        self.assertEqual(result.sessions_imported, 11)
        self.assertEqual(result.pages_skipped, 1)
        self.assertGreaterEqual(result.pages_parsed, 1)
        self.assertEqual(tt.term, "Spring 2027")

        # Edge Case 1: 12-hr PM disambiguation (01:30 -> 13:30, 02:30 -> 14:30, 03:30 -> 15:30)
        slot_times = {(s.start_time, s.end_time) for s in ds.time_slots.values()}
        self.assertIn(("13:30", "14:25"), slot_times)
        self.assertIn(("14:30", "17:25"), slot_times)
        self.assertIn(("15:30", "18:25"), slot_times)

        # Edge Case 4 & 5: All 8 code formats + dual ECE320 Theory & Practical + 0+0 credit fallback
        ece_courses = [c for c in ds.courses.values() if "ECE320" in c.course_id]
        self.assertEqual(len(ece_courses), 2)
        self.assertEqual({c.requires_lab for c in ece_courses}, {False, True})
        for course in ds.courses.values():
            self.assertGreater(course.total_credits, 0)

        for expected_code_fragment in (
            "ELE111T",
            "BBA302",
            "CSC-102T",
            "CMP116L",
            "CSE-301",
            "SED327",
            "CSC-102L",
            "CSC-203",
            "HSC-121",
        ):
            self.assertTrue(
                any(
                    expected_code_fragment in cid.replace(" ", "")
                    for cid in ds.courses
                ),
                (
                    f"Missing parsed course containing {expected_code_fragment!r} "
                    f"in {list(ds.courses)}"
                ),
            )

        # Edge Case 6: Visiting 818 back-filled from grid cell; DT & TBC. marked placeholder
        self.assertTrue(
            any("818" in inst.initials or "818" in inst.name for inst in ds.instructors.values())
        )
        placeholders = [inst for inst in ds.instructors.values() if inst.is_placeholder]
        self.assertGreaterEqual(len(placeholders), 2)
        # Wednesday 13:30 (ELE111T, DT) vs Monday 13:30 (BBA302, DT) are different days;
        # verify placeholder instructors are flagged properly.
        self.assertTrue(
            any(
                inst.initials.upper() == "DT" and inst.is_placeholder
                for inst in ds.instructors.values()
            )
        )

        # Edge Case 7: Case & whitespace normalization collapses MUR and MuR into one instructor
        mur_matches = [
            inst for inst in ds.instructors.values() if inst.initials.upper() == "MUR"
        ]
        self.assertEqual(len(mur_matches), 1)
        self.assertEqual(
            [WEEKDAYS_ORDER.index(d) for d in ds.working_days],
            sorted(WEEKDAYS_ORDER.index(d) for d in ds.working_days),
        )

        # Edge Case 8: Room aliases preserved cleanly; Spring 2027 never leaks into room_id
        for room_id in ds.classrooms:
            self.assertNotIn("Spring 2027", room_id)
            self.assertNotIn("27SP", room_id)
        self.assertIn("CL-I", ds.classrooms)
        self.assertEqual(ds.classrooms["CL-I"].capacity, 72)
        self.assertEqual(ds.classrooms["CL-I"].room_type, RoomType.COMPUTER_LAB)
        self.assertTrue(
            any("R-203-B" in rid or "R-203" in rid for rid in ds.classrooms)
        )
        self.assertIn("NEW-ROOM-99", ds.classrooms)

    def test_placeholder_overlap_emits_c_w_placeholder_warning(self) -> None:
        grid = [
            ["Period/Time\nDays", "08:30 -\n09:25"],
            [
                "Monday",
                "Course A\n(CSC-101)\nDummy Test (DT)\nR-201\nFall 2026-26FA-BS SE-CSC-101-A-1",
            ],
        ]
        grid_b = [
            ["Period/Time\nDays", "08:30 -\n09:25"],
            [
                "Monday",
                "Course B\n(CSC-102)\nDummy Test (DT)\nR-202\nFall 2026-26FA-BS SE-CSC-102-B-2",
            ],
        ]
        legend_a = [
            ["Course No.", "Course Name", "C.Hrs", "Lec / Practical", "Faculty"],
            ["CSC-101", "Course A", "3 + 0", "Lecture", "Dummy Test (DT)"],
        ]
        legend_b = [
            ["Course No.", "Course Name", "C.Hrs", "Lec / Practical", "Faculty"],
            ["CSC-102", "Course B", "3 + 0", "Lecture", "Dummy Test (DT)"],
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "placeholder_overlap.pdf"
            _build_edusmartz_pdf(
                pdf_path,
                [
                    {
                        "term": "Fall 2026",
                        "section": "Semester I - BS SE - A",
                        "grid_rows": grid,
                        "legend_rows": legend_a,
                    },
                    {
                        "term": "Fall 2026",
                        "section": "Semester I - BS SE - B",
                        "grid_rows": grid_b,
                        "legend_rows": legend_b,
                    },
                ],
            )
            result = self.adapter.import_pdf(pdf_path)

        self.assertIn(
            CONSTRAINT_PLACEHOLDER_WARNING,
            {w.constraint_id for w in result.warnings},
        )

    def test_import_directory_disambiguates_multi_pdf_course_collisions(self) -> None:
        grid_1 = [
            ["Period/Time\nDays", "08:30 -\n09:25"],
            [
                "Monday",
                "Prog Fund SE\n(CSC-101T)\nDr. Ali (AL)\nR-201\nFall 2026-26FA-BS SE-CSC-101T-A-1",
            ],
        ]
        leg_1 = [
            ["Course No.", "Course Name", "C.Hrs", "Lec / Practical", "Faculty"],
            ["CSC-101T", "Prog Fund SE", "3 + 0", "Lecture", "Dr. Ali (AL)"],
        ]
        grid_2 = [
            ["Period/Time\nDays", "09:30 -\n10:25"],
            [
                "Tuesday",
                "Prog Fund CS\n(CSC-101T)\nDr. Sana (SN)\nR-202\nFall 2026-26FA-BS CS-CSC-101T-A-2",
            ],
        ]
        leg_2 = [
            ["Course No.", "Course Name", "C.Hrs", "Lec / Practical", "Faculty"],
            ["CSC-101T", "Prog Fund CS", "3 + 0", "Lecture", "Dr. Sana (SN)"],
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            _build_edusmartz_pdf(
                base / "bsse.pdf",
                [
                    {
                        "term": "Fall 2026",
                        "section": "Semester I - BS SE - A",
                        "grid_rows": grid_1,
                        "legend_rows": leg_1,
                    }
                ],
            )
            _build_edusmartz_pdf(
                base / "bscs.pdf",
                [
                    {
                        "term": "Fall 2026",
                        "section": "Semester I - BS CS - A",
                        "grid_rows": grid_2,
                        "legend_rows": leg_2,
                    }
                ],
            )
            result = self.adapter.import_directory(base)

        self.assertEqual(result.sessions_imported, 2)
        matching = [c for c in result.dataset.courses.values() if "CSC-101T" in c.course_id]
        self.assertEqual(len(matching), 2)
        self.assertEqual({c.title for c in matching}, {"Prog Fund SE", "Prog Fund CS"})
        self.assertEqual(len(result.dataset.sections), 2)

    def test_pdf_import_error_on_corrupt_missing_and_empty_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            with self.assertRaises(PDFImportError):
                self.adapter.import_pdf(base / "missing.pdf")

            with self.assertRaises(PDFImportError):
                self.adapter.import_pdf(base)

            corrupt = base / "corrupt.pdf"
            corrupt.write_bytes(b"%PDF-1.4\n%%corrupted truncated payload")
            with self.assertRaises(PDFImportError):
                self.adapter.import_pdf(corrupt)

            non_pdf = base / "plain.txt"
            non_pdf.write_text("not a pdf", encoding="utf-8")
            with self.assertRaises(PDFImportError):
                self.adapter.import_pdf(non_pdf)

            only_rnf = base / "only_rnf.pdf"
            _build_edusmartz_pdf(only_rnf, [{"records_not_found": True}])
            with self.assertRaises(PDFImportError):
                self.adapter.import_pdf(only_rnf)

            empty_dir = base / "empty_dir"
            empty_dir.mkdir()
            with self.assertRaises(PDFImportError):
                self.adapter.import_directory(empty_dir)

            with self.assertRaises(PDFImportError):
                self.adapter.import_directory(base / "nonexistent_dir")


if __name__ == "__main__":
    unittest.main()
