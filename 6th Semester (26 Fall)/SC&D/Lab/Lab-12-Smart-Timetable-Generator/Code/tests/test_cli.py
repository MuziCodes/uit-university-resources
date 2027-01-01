"""Black-box acceptance and regression tests for the headless CLI (``src.cli``).

Tests ``validate``, ``generate``, ``edit``, ``export``, ``import-pdf``,
``ai-propose``, and ``crud`` via both ``subprocess.run`` and ``src.cli.main()``
with ``--json``, verifying exit codes, JSON schemas, byte-invariance on
rejection, and zero secret/traceback leakage.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

from pypdf import PdfReader

from src import cli as cli_mod
from src.models import (
    Course,
    RoomType,
    StudentSection,
    Timetable,
    TimetableStatus,
    WEEKDAYS_ORDER,
)
from src.services import JSONTimetableRepository

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = REPO_ROOT / "data"
SAMPLE_DATA_PATH: Path = DATA_DIR / "sample_data.json"
CONFLICT_DEMO_PATH: Path = DATA_DIR / "conflict_demo.json"
UIT_SEED_PATH: Path = DATA_DIR / "uit_fall2026_bsse_seed.json"
UIT_PDF_PATH: Path = DATA_DIR / "fixtures" / "uit_bsse_fall2026.pdf"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_cli(
    args: list[str],
    *,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)
    existing_pp = env.get("PYTHONPATH", "")
    root_str = str(REPO_ROOT)
    env["PYTHONPATH"] = f"{root_str}{os.pathsep}{existing_pp}" if existing_pp else root_str
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-m", "src.cli", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=45.0,
        shell=False,
    )


def _parse_json_stdout(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    combined = f"{proc.stdout}\n{proc.stderr}"
    if "Traceback (most recent call last):" in combined:
        raise AssertionError(f"CLI emitted Python traceback:\n{combined}")
    raw = proc.stdout.strip()
    if not raw:
        raise AssertionError(
            f"Expected JSON stdout, got empty (rc={proc.returncode}, stderr={proc.stderr!r})"
        )
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise AssertionError(f"Expected JSON dict, got {type(parsed).__name__}: {parsed!r}")
    return parsed


def _invoke_main(args: list[str]) -> tuple[int, dict[str, Any]]:
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        rc = cli_mod.main(args)
    raw = buf_out.getvalue().strip()
    if not raw:
        raise AssertionError(
            f"Expected JSON stdout from main(), got empty (rc={rc}, err={buf_err.getvalue()!r})"
        )
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise AssertionError(f"Expected JSON dict from main(), got {type(parsed).__name__}")
    return rc, parsed


class TestCLIValidateGenerateEdit(unittest.TestCase):
    """Tests for ``validate``, ``generate``, and ``edit`` CLI subcommands."""

    def test_validate_valid_vs_conflicted_and_in_process_main(self) -> None:
        res_ok = _run_cli(["validate", "--input", str(SAMPLE_DATA_PATH), "--json"])
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        payload_ok = _parse_json_stdout(res_ok)
        self.assertTrue(payload_ok.get("valid", payload_ok.get("is_valid")))

        res_seed = _run_cli(["validate", "--input", str(UIT_SEED_PATH), "--json"])
        self.assertEqual(res_seed.returncode, 0, res_seed.stderr)
        payload_seed = _parse_json_stdout(res_seed)
        self.assertTrue(payload_seed.get("valid", payload_seed.get("is_valid")))

        res_bad = _run_cli(["validate", "--input", str(CONFLICT_DEMO_PATH), "--json"])
        self.assertEqual(res_bad.returncode, 2, res_bad.stderr)
        payload_bad = _parse_json_stdout(res_bad)
        self.assertFalse(payload_bad.get("valid", payload_bad.get("is_valid")))
        serialized = json.dumps(payload_bad)
        self.assertIn("C-01", serialized)
        self.assertIn("C-05", serialized)

        rc_ok, main_ok = _invoke_main(["validate", "--input", str(SAMPLE_DATA_PATH), "--json"])
        self.assertEqual(rc_ok, 0)
        self.assertTrue(main_ok.get("valid", main_ok.get("is_valid")))

        rc_bad, main_bad = _invoke_main(["validate", "--input", str(CONFLICT_DEMO_PATH), "--json"])
        self.assertEqual(rc_bad, 2)
        self.assertFalse(main_bad.get("valid", main_bad.get("is_valid")))

    def test_generate_approve_valid_vs_unsolvable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_ok = tmp_dir / "generated.json"
            res_ok = _run_cli(
                [
                    "generate",
                    "--input",
                    str(SAMPLE_DATA_PATH),
                    "--output",
                    str(out_ok),
                    "--strategy",
                    "csp",
                    "--approve",
                    "--seed",
                    "42",
                    "--json",
                ]
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            payload_ok = _parse_json_stdout(res_ok)
            self.assertTrue(payload_ok.get("success", True))
            self.assertTrue(out_ok.is_file())
            _, loaded_tt = JSONTimetableRepository().load(out_ok)
            self.assertEqual(loaded_tt.status, TimetableStatus.APPROVED)
            self.assertEqual(len(loaded_tt.entries), 13)

            # Build an unsolvable dataset: 75-student section requiring a lab when max lab cap=72
            ds, _ = JSONTimetableRepository().load(SAMPLE_DATA_PATH)
            ds.add_section(StudentSection("SEC-HUGE", "Huge Cohort", size=75))
            ds.add_course(
                Course(
                    "CSE-HUGE-L",
                    "Huge Lab",
                    instructor_id="INST-2",
                    section_id="SEC-HUGE",
                    weekly_sessions=1,
                    requires_lab=True,
                    theory_credits=0,
                    lab_credits=1,
                    session_duration_minutes=60,
                )
            )
            unsolvable_in = tmp_dir / "unsolvable.json"
            unsolvable_out = tmp_dir / "unsolvable_out.json"
            JSONTimetableRepository().save(
                unsolvable_in, ds, Timetable("tt-unsolvable", status=TimetableStatus.DRAFT)
            )

            res_fail = _run_cli(
                [
                    "generate",
                    "--input",
                    str(unsolvable_in),
                    "--output",
                    str(unsolvable_out),
                    "--approve",
                    "--json",
                ]
            )
            self.assertEqual(res_fail.returncode, 2, res_fail.stderr)
            _parse_json_stdout(res_fail)
            self.assertFalse(unsolvable_out.exists())

    def test_edit_valid_vs_invalid_byte_invariance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_copy = tmp_dir / "input.json"
            in_copy.write_bytes(SAMPLE_DATA_PATH.read_bytes())
            in_hash = _sha256_file(in_copy)

            # Valid move: GEN-CSE-301-1-8 (MON_0900 -> TUE_1000)
            out_valid = tmp_dir / "edited.json"
            res_ok = _run_cli(
                [
                    "edit",
                    "--input",
                    str(in_copy),
                    "--entry-id",
                    "GEN-CSE-301-1-8",
                    "--slot",
                    "TUE_1000",
                    "--output",
                    str(out_valid),
                    "--json",
                ]
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            _parse_json_stdout(res_ok)
            self.assertEqual(_sha256_file(in_copy), in_hash)
            _, edited_tt = JSONTimetableRepository().load(out_valid)
            moved = edited_tt.get_entry("GEN-CSE-301-1-8")
            self.assertIsNotNone(moved)
            assert moved is not None
            self.assertEqual(moved.slot_id, "TUE_1000")

            # Invalid move: WED_0900 overlaps CNS-302 for SEC-A (C-03)
            protected_out = tmp_dir / "protected.json"
            protected_out.write_bytes(out_valid.read_bytes())
            out_hash = _sha256_file(protected_out)

            res_bad = _run_cli(
                [
                    "edit",
                    "--input",
                    str(in_copy),
                    "--entry-id",
                    "GEN-CSE-301-1-8",
                    "--slot",
                    "WED_0900",
                    "--output",
                    str(protected_out),
                    "--json",
                ]
            )
            self.assertEqual(res_bad.returncode, 2, res_bad.stderr)
            payload_bad = _parse_json_stdout(res_bad)
            self.assertIn("C-03", json.dumps(payload_bad))
            self.assertEqual(_sha256_file(in_copy), in_hash)
            self.assertEqual(_sha256_file(protected_out), out_hash)

            rc_bad, main_bad = _invoke_main(
                [
                    "edit",
                    "--input",
                    str(in_copy),
                    "--entry-id",
                    "GEN-CSE-301-1-8",
                    "--slot",
                    "WED_0900",
                    "--output",
                    str(protected_out),
                    "--json",
                ]
            )
            self.assertEqual(rc_bad, 2)
            self.assertIn("C-03", json.dumps(main_bad))
            self.assertEqual(_sha256_file(protected_out), out_hash)


class TestCLIExportImportAndAI(unittest.TestCase):
    """Tests for ``export``, ``import-pdf``, and ``ai-propose`` CLI subcommands."""

    def test_export_csv_grid_flat_and_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            grid_csv = tmp_dir / "grid.csv"
            flat_csv = tmp_dir / "flat.csv"
            out_pdf = tmp_dir / "sec_a.pdf"

            res_grid = _run_cli(
                [
                    "export",
                    "--input",
                    str(SAMPLE_DATA_PATH),
                    "--format",
                    "csv",
                    "--mode",
                    "grid",
                    "--output",
                    str(grid_csv),
                    "--json",
                ]
            )
            self.assertEqual(res_grid.returncode, 0, res_grid.stderr)
            _parse_json_stdout(res_grid)
            grid_text = grid_csv.read_text(encoding="utf-8")
            self.assertIn("Free", grid_text)
            rows = list(csv.reader(grid_text.splitlines()))
            self.assertGreaterEqual(len(rows), 2)
            day_positions = [grid_text.find(day) for day in WEEKDAYS_ORDER[:5]]
            self.assertTrue(all(p >= 0 for p in day_positions))
            self.assertEqual(day_positions, sorted(day_positions))

            res_flat = _run_cli(
                [
                    "export",
                    "--input",
                    str(SAMPLE_DATA_PATH),
                    "--format",
                    "csv",
                    "--mode",
                    "flat",
                    "--output",
                    str(flat_csv),
                    "--json",
                ]
            )
            self.assertEqual(res_flat.returncode, 0, res_flat.stderr)
            _parse_json_stdout(res_flat)
            flat_rows = list(csv.reader(flat_csv.read_text(encoding="utf-8").splitlines()))
            self.assertGreaterEqual(len(flat_rows), 14)
            self.assertEqual(flat_rows[0][:4], ["entry_id", "day", "start_time", "end_time"])

            res_pdf = _run_cli(
                [
                    "export",
                    "--input",
                    str(SAMPLE_DATA_PATH),
                    "--format",
                    "pdf",
                    "--section",
                    "SEC-A",
                    "--output",
                    str(out_pdf),
                    "--json",
                ]
            )
            self.assertEqual(res_pdf.returncode, 0, res_pdf.stderr)
            _parse_json_stdout(res_pdf)
            raw_pdf = out_pdf.read_bytes()
            self.assertTrue(raw_pdf.startswith(b"%PDF-"))
            pdf_text = "\n".join(
                (p.extract_text() or "") for p in PdfReader(str(out_pdf)).pages
            )
            self.assertIn("CSE-301", pdf_text)
            self.assertNotIn("CSC-302", pdf_text)

    def test_import_pdf_valid_vs_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            imported_json = tmp_dir / "imported.json"
            res_ok = _run_cli(
                [
                    "import-pdf",
                    "--pdf",
                    str(UIT_PDF_PATH),
                    "--output",
                    str(imported_json),
                    "--json",
                ]
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            payload_ok = _parse_json_stdout(res_ok)
            self.assertGreater(int(payload_ok.get("sessions_imported", 0)), 0)
            ds, tt = JSONTimetableRepository().load(imported_json)
            self.assertGreater(len(ds.courses), 0)
            self.assertGreater(len(tt.entries), 0)

            corrupt_pdf = tmp_dir / "corrupt.pdf"
            corrupt_pdf.write_bytes(b"NOT_A_VALID_PDF_STREAM")
            corrupt_out = tmp_dir / "corrupt_out.json"
            res_corrupt = _run_cli(
                [
                    "import-pdf",
                    "--pdf",
                    str(corrupt_pdf),
                    "--output",
                    str(corrupt_out),
                    "--json",
                ]
            )
            self.assertEqual(res_corrupt.returncode, 3, res_corrupt.stderr)
            _parse_json_stdout(res_corrupt)
            self.assertFalse(corrupt_out.exists())

            missing_out = tmp_dir / "missing_out.json"
            res_missing = _run_cli(
                [
                    "import-pdf",
                    "--pdf",
                    str(tmp_dir / "does_not_exist.pdf"),
                    "--output",
                    str(missing_out),
                    "--json",
                ]
            )
            self.assertEqual(res_missing.returncode, 3, res_missing.stderr)
            _parse_json_stdout(res_missing)
            self.assertFalse(missing_out.exists())

    def test_ai_propose_offline_confirmation_and_validation_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_copy = tmp_dir / "ai_input.json"
            in_copy.write_bytes(SAMPLE_DATA_PATH.read_bytes())
            in_hash = _sha256_file(in_copy)

            # 1. --apply without --confirm -> exit 2, no file created
            unconfirmed_out = tmp_dir / "unconfirmed.json"
            res_no_confirm = _run_cli(
                [
                    "ai-propose",
                    "--input",
                    str(in_copy),
                    "--mode",
                    "nl",
                    "--prompt",
                    "Move CSE-301 to Tuesday 10:00",
                    "--offline",
                    "--apply",
                    "--output",
                    str(unconfirmed_out),
                    "--json",
                ]
            )
            self.assertEqual(res_no_confirm.returncode, 2, res_no_confirm.stderr)
            _parse_json_stdout(res_no_confirm)
            self.assertFalse(unconfirmed_out.exists())
            self.assertEqual(_sha256_file(in_copy), in_hash)

            # 2a. Invalid proposal preview (conflicts with CNS-302 at WED_0900)
            res_invalid_preview = _run_cli(
                [
                    "ai-propose",
                    "--input",
                    str(in_copy),
                    "--mode",
                    "nl",
                    "--prompt",
                    "Move GEN-CSE-301-1-8 to Wednesday 09:00",
                    "--offline",
                    "--json",
                ]
            )
            self.assertEqual(res_invalid_preview.returncode, 0, res_invalid_preview.stderr)
            preview_inv = _parse_json_stdout(res_invalid_preview)
            self.assertFalse(preview_inv.get("is_valid", True))
            self.assertIn("C-03", json.dumps(preview_inv))

            # 2b. Invalid proposal --apply --confirm -> exit 2, zero file mutation
            invalid_out = tmp_dir / "invalid_ai.json"
            res_invalid = _run_cli(
                [
                    "ai-propose",
                    "--input",
                    str(in_copy),
                    "--mode",
                    "nl",
                    "--prompt",
                    "Move GEN-CSE-301-1-8 to Wednesday 09:00",
                    "--offline",
                    "--apply",
                    "--confirm",
                    "--output",
                    str(invalid_out),
                    "--json",
                ]
            )
            self.assertEqual(res_invalid.returncode, 2, res_invalid.stderr)
            payload_inv = _parse_json_stdout(res_invalid)
            self.assertFalse(payload_inv.get("success", True))
            self.assertIn("C-03", json.dumps(payload_inv))
            self.assertFalse(invalid_out.exists())
            self.assertEqual(_sha256_file(in_copy), in_hash)

            # 3. Valid --apply --confirm -> exit 0 and writes updated schedule
            valid_out = tmp_dir / "valid_ai.json"
            res_valid = _run_cli(
                [
                    "ai-propose",
                    "--input",
                    str(in_copy),
                    "--mode",
                    "nl",
                    "--prompt",
                    "Move CSE-301 to Tuesday 10:00",
                    "--offline",
                    "--apply",
                    "--confirm",
                    "--output",
                    str(valid_out),
                    "--json",
                ]
            )
            self.assertEqual(res_valid.returncode, 0, res_valid.stderr)
            payload_val = _parse_json_stdout(res_valid)
            self.assertTrue(payload_val.get("is_valid"))
            self.assertTrue(valid_out.is_file())
            self.assertEqual(_sha256_file(in_copy), in_hash)
            _, applied_tt = JSONTimetableRepository().load(valid_out)
            moved = applied_tt.get_entry("GEN-CSE-301-1-8")
            self.assertIsNotNone(moved)
            assert moved is not None
            self.assertEqual(moved.slot_id, "TUE_1000")

            # 4. Offline generate & optimize preview modes
            for mode in ("generate", "optimize"):
                res_mode = _run_cli(
                    [
                        "ai-propose",
                        "--input",
                        str(in_copy),
                        "--mode",
                        mode,
                        "--offline",
                        "--json",
                    ]
                )
                self.assertEqual(res_mode.returncode, 0, res_mode.stderr)
                mode_json = _parse_json_stdout(res_mode)
                self.assertTrue(mode_json.get("is_valid"))


class TestCLICrudAllEntities(unittest.TestCase):
    """Table-driven CRUD tests across all 5 entities plus invalid rejections."""

    def test_crud_add_list_update_remove_all_entities(self) -> None:
        cases: list[dict[str, Any]] = [
            {
                "entity": "course",
                "id_key": "course_id",
                "id_val": "CSE-499",
                "add_payload": {
                    "course_id": "CSE-499",
                    "title": "Cloud Native Systems",
                    "instructor_id": "INST-1",
                    "section_id": "SEC-A",
                    "weekly_sessions": 3,
                    "requires_lab": False,
                    "theory_credits": 3,
                    "lab_credits": 0,
                    "session_duration_minutes": 60,
                },
                "update_payload": {
                    "course_id": "CSE-499",
                    "title": "Cloud Native Architecture",
                    "instructor_id": "INST-1",
                    "section_id": "SEC-A",
                    "weekly_sessions": 2,
                    "requires_lab": False,
                    "theory_credits": 2,
                    "lab_credits": 0,
                    "session_duration_minutes": 60,
                },
                "verify_attr": lambda ds: (
                    ds.courses["CSE-499"].title == "Cloud Native Architecture"
                ),
                "exists_attr": lambda ds: "CSE-499" in ds.courses,
            },
            {
                "entity": "instructor",
                "id_key": "instructor_id",
                "id_val": "INST-NEW",
                "add_payload": {
                    "instructor_id": "INST-NEW",
                    "name": "Dr. Zara Tariq",
                    "available_slot_ids": ["MON_0900", "TUE_0900"],
                    "initials": "ZT",
                    "department": "Computer Science",
                    "preferred_slot_ids": ["MON_0900"],
                    "is_placeholder": False,
                },
                "update_payload": {
                    "instructor_id": "INST-NEW",
                    "name": "Dr. Zara Tariq Updated",
                    "available_slot_ids": ["MON_0900", "WED_0900"],
                    "initials": "ZT",
                    "department": "Software Engineering",
                    "preferred_slot_ids": ["WED_0900"],
                    "is_placeholder": False,
                },
                "verify_attr": lambda ds: (
                    ds.instructors["INST-NEW"].name == "Dr. Zara Tariq Updated"
                ),
                "exists_attr": lambda ds: "INST-NEW" in ds.instructors,
            },
            {
                "entity": "classroom",
                "id_key": "room_id",
                "id_val": "R-305",
                "add_payload": {
                    "room_id": "R-305",
                    "capacity": 60,
                    "room_type": RoomType.LECTURE.value,
                    "name": "Room 305",
                    "building": "UIT City Campus",
                },
                "update_payload": {
                    "room_id": "R-305",
                    "capacity": 65,
                    "room_type": RoomType.AUDITORIUM.value,
                    "name": "Seminar Hall 305",
                    "building": "UIT City Campus",
                },
                "verify_attr": lambda ds: ds.classrooms["R-305"].capacity == 65,
                "exists_attr": lambda ds: "R-305" in ds.classrooms,
            },
            {
                "entity": "section",
                "id_key": "section_id",
                "id_val": "SEC-C",
                "add_payload": {
                    "section_id": "SEC-C",
                    "name": "BS-SE Sem VI C",
                    "size": 32,
                    "program": "BS Software Engineering",
                    "semester": "VI",
                    "batch": "24SP",
                },
                "update_payload": {
                    "section_id": "SEC-C",
                    "name": "BS-SE Sem VI C Honors",
                    "size": 36,
                    "program": "BS Software Engineering",
                    "semester": "VI",
                    "batch": "24SP",
                },
                "verify_attr": lambda ds: ds.sections["SEC-C"].size == 36,
                "exists_attr": lambda ds: "SEC-C" in ds.sections,
            },
            {
                "entity": "slot",
                "id_key": "slot_id",
                "id_val": "SAT_1000",
                "add_payload": {
                    "slot_id": "SAT_1000",
                    "day": "Saturday",
                    "start_time": "10:00",
                    "end_time": "11:00",
                    "is_lab_slot": False,
                },
                "update_payload": {
                    "slot_id": "SAT_1000",
                    "day": "Saturday",
                    "start_time": "10:30",
                    "end_time": "11:30",
                    "is_lab_slot": False,
                },
                "verify_attr": lambda ds: ds.time_slots["SAT_1000"].start_time == "10:30",
                "exists_attr": lambda ds: "SAT_1000" in ds.time_slots,
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            repo = JSONTimetableRepository()
            for case in cases:
                with self.subTest(entity=case["entity"]):
                    added_path = tmp_dir / f"{case['entity']}_added.json"
                    updated_path = tmp_dir / f"{case['entity']}_updated.json"
                    removed_path = tmp_dir / f"{case['entity']}_removed.json"

                    res_add = _run_cli(
                        [
                            "crud",
                            "--input",
                            str(SAMPLE_DATA_PATH),
                            "--entity",
                            case["entity"],
                            "--action",
                            "add",
                            "--payload",
                            json.dumps(case["add_payload"]),
                            "--output",
                            str(added_path),
                            "--json",
                        ]
                    )
                    self.assertEqual(res_add.returncode, 0, res_add.stderr)
                    _parse_json_stdout(res_add)
                    ds_added, _ = repo.load(added_path)
                    self.assertTrue(case["exists_attr"](ds_added))

                    res_list = _run_cli(
                        [
                            "crud",
                            "--input",
                            str(added_path),
                            "--entity",
                            case["entity"],
                            "--action",
                            "list",
                            "--payload",
                            "{}",
                            "--json",
                        ]
                    )
                    self.assertEqual(res_list.returncode, 0, res_list.stderr)
                    list_payload = _parse_json_stdout(res_list)
                    self.assertIn(case["id_val"], json.dumps(list_payload))

                    res_upd = _run_cli(
                        [
                            "crud",
                            "--input",
                            str(added_path),
                            "--entity",
                            case["entity"],
                            "--action",
                            "update",
                            "--payload",
                            json.dumps(case["update_payload"]),
                            "--output",
                            str(updated_path),
                            "--json",
                        ]
                    )
                    self.assertEqual(res_upd.returncode, 0, res_upd.stderr)
                    _parse_json_stdout(res_upd)
                    ds_updated, _ = repo.load(updated_path)
                    self.assertTrue(case["verify_attr"](ds_updated))

                    res_rm = _run_cli(
                        [
                            "crud",
                            "--input",
                            str(updated_path),
                            "--entity",
                            case["entity"],
                            "--action",
                            "remove",
                            "--payload",
                            json.dumps({case["id_key"]: case["id_val"]}),
                            "--output",
                            str(removed_path),
                            "--json",
                        ]
                    )
                    self.assertEqual(res_rm.returncode, 0, res_rm.stderr)
                    _parse_json_stdout(res_rm)
                    ds_removed, _ = repo.load(removed_path)
                    self.assertFalse(case["exists_attr"](ds_removed))

    def test_crud_invalid_requests_exit_2_without_writing_output(self) -> None:
        invalid_cases: list[tuple[str, str, str]] = [
            # Duplicate course_id
            (
                "course",
                "add",
                json.dumps(
                    {
                        "course_id": "CSE-301",
                        "title": "Duplicate",
                        "instructor_id": "INST-1",
                        "section_id": "SEC-A",
                        "weekly_sessions": 3,
                    }
                ),
            ),
            # bool-as-int rejection in classroom capacity
            (
                "classroom",
                "add",
                json.dumps(
                    {
                        "room_id": "R-BOOL",
                        "capacity": True,
                        "room_type": "lecture",
                    }
                ),
            ),
            # Missing entity on remove
            ("section", "remove", json.dumps({"section_id": "SEC-MISSING"})),
            # Referential violation removing in-use instructor
            ("instructor", "remove", json.dumps({"instructor_id": "INST-1"})),
            # Malformed JSON payload
            ("slot", "add", "{not-json"),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for idx, (entity, action, payload_str) in enumerate(invalid_cases):
                with self.subTest(entity=entity, action=action, idx=idx):
                    out_path = tmp_dir / f"invalid_{idx}.json"
                    res = _run_cli(
                        [
                            "crud",
                            "--input",
                            str(SAMPLE_DATA_PATH),
                            "--entity",
                            entity,
                            "--action",
                            action,
                            "--payload",
                            payload_str,
                            "--output",
                            str(out_path),
                            "--json",
                        ]
                    )
                    self.assertEqual(res.returncode, 2, res.stderr)
                    _parse_json_stdout(res)
                    self.assertFalse(out_path.exists())


if __name__ == "__main__":
    unittest.main()
