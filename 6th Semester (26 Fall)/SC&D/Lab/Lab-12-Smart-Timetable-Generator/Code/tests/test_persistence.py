"""Black-box acceptance and regression tests for ``src.services.persistence``.

Covers ``JSONTimetableRepository`` and ``SQLiteTimetableRepository``:
- Full save/load roundtrips (custom electives, new faculty, ``SchedulePolicy``,
  ``TermType.SUMMER``, ``RoomType`` variants, and nested ``Timetable.metadata``)
- Atomic replacement preserving prior file bytes on failure with zero stray temps
- ``APPROVED`` conflict guard raising ``ValidationError`` before touching disk
- ``StorageError`` on missing, directory, empty, corrupt, or unsupported files
- Crash-recovery ``save_checkpoint`` / ``load_checkpoint`` roundtrip & errors
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from src.core.validator import ConstraintValidator
from src.models import (
    Classroom,
    Course,
    Instructor,
    RoomType,
    SCHEMA_VERSION,
    ScheduleDataset,
    SchedulePolicy,
    StorageError,
    StudentSection,
    TermType,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
    ValidationError,
)
from src.services.persistence import JSONTimetableRepository, SQLiteTimetableRepository


def _build_rich_dataset_and_timetable(
    *,
    status: TimetableStatus = TimetableStatus.APPROVED,
    conflicted: bool = False,
) -> tuple[ScheduleDataset, Timetable]:
    """Build a diverse dataset covering custom electives, new faculty, and Summer policy."""
    slots = {
        "MON_0830": TimeSlot("MON_0830", "Monday", "08:30", "09:25", is_lab_slot=False),
        "TUE_0930": TimeSlot("TUE_0930", "Tuesday", "09:30", "10:25", is_lab_slot=False),
        "WED_LAB_1330": TimeSlot(
            "WED_LAB_1330", "Wednesday", "13:30", "16:25", is_lab_slot=True
        ),
        "SAT_1030": TimeSlot("SAT_1030", "Saturday", "10:30", "11:25", is_lab_slot=False),
    }
    all_slot_ids = list(slots.keys())
    instructors = {
        "I-NEW": Instructor(
            instructor_id="I-NEW",
            name="Dr. Zara Qureshi",
            available_slot_ids=all_slot_ids,
            initials="ZQ",
            department="Software Engineering",
            preferred_slot_ids=["MON_0830", "SAT_1030"],
            is_placeholder=False,
        ),
        "I-LAB": Instructor(
            instructor_id="I-LAB",
            name="Engr. Hamza Raza",
            available_slot_ids=all_slot_ids,
            initials="HR",
            department="Computer Science",
            preferred_slot_ids=["WED_LAB_1330"],
            is_placeholder=False,
        ),
        "I-TBC": Instructor(
            instructor_id="I-TBC",
            name="To Be Confirmed",
            available_slot_ids=all_slot_ids,
            initials="TBC",
            department="Visiting",
            preferred_slot_ids=[],
            is_placeholder=True,
        ),
    }
    classrooms = {
        "R-301": Classroom(
            room_id="R-301",
            capacity=55,
            room_type=RoomType.LECTURE,
            name="Room 301",
            building="Main Academic Block",
        ),
        "CL-I": Classroom(
            room_id="CL-I",
            capacity=72,
            room_type=RoomType.COMPUTER_LAB,
            name="Computing Lab-1",
        ),
        "EL-I": Classroom(
            room_id="EL-I",
            capacity=30,
            room_type=RoomType.HARDWARE_LAB,
            name="Electronics Lab-I",
        ),
        "AUDI": Classroom(
            room_id="AUDI",
            capacity=200,
            room_type=RoomType.AUDITORIUM,
            name="Main Auditorium",
        ),
    }
    sections = {
        "SEC-SE5A": StudentSection(
            section_id="SEC-SE5A",
            name="BSSE-5A",
            size=45,
            program="BS-SE",
            semester="5",
            batch="2024",
        ),
        "SEC-SE5B": StudentSection(
            section_id="SEC-SE5B",
            name="BSSE-5B",
            size=25,
            program="BS-SE",
            semester="5",
            batch="2024",
        ),
    }
    courses = {
        "ELEC-499": Course(
            course_id="ELEC-499",
            title="Cloud Native Engineering (Elective)",
            instructor_id="I-NEW",
            section_id="SEC-SE5A",
            weekly_sessions=2,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
        "CSE-301L": Course(
            course_id="CSE-301L",
            title="Software Construction Lab",
            instructor_id="I-LAB",
            section_id="SEC-SE5A",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        ),
        "CSC-102": Course(
            course_id="CSC-102",
            title="Discrete Structures",
            instructor_id="I-TBC",
            section_id="SEC-SE5B",
            weekly_sessions=1,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
    }
    policy = SchedulePolicy(
        strict_lecture_room_separation=True,
        avoid_friday_jummah=False,
        jummah_start="13:00",
        jummah_end="14:30",
        treat_placeholder_faculty_as_warning=True,
        term_type=TermType.SUMMER,
    )
    dataset = ScheduleDataset(
        courses=courses,
        instructors=instructors,
        classrooms=classrooms,
        sections=sections,
        time_slots=slots,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
        policy=policy,
    )

    if conflicted:
        entries = [
            # C-01 instructor overlap + C-02 room overlap + C-05 capacity (EL-I=30 < SEC-SE5A=45)
            TimetableEntry("E-1", "ELEC-499", "I-NEW", "EL-I", "SEC-SE5A", "MON_0830"),
            TimetableEntry("E-2", "ELEC-499", "I-NEW", "EL-I", "SEC-SE5B", "MON_0830"),
        ]
    else:
        entries = [
            TimetableEntry("E-1", "ELEC-499", "I-NEW", "R-301", "SEC-SE5A", "MON_0830"),
            TimetableEntry("E-2", "ELEC-499", "I-NEW", "AUDI", "SEC-SE5A", "SAT_1030"),
            TimetableEntry("E-3", "CSE-301L", "I-LAB", "CL-I", "SEC-SE5A", "WED_LAB_1330"),
            TimetableEntry("E-4", "CSC-102", "I-TBC", "R-301", "SEC-SE5B", "TUE_0930"),
        ]

    timetable = Timetable(
        timetable_id="TT-SUMMER-2027",
        entries=entries,
        status=status,
        term="Summer 2027",
        metadata={
            "generated_by": "qa-suite",
            "revision": 3,
            "tags": ["elective-swap", "summer"],
            "nested": {"approved_by": "dean", "ok": True},
        },
    )
    return dataset, timetable


class TestJSONTimetableRepository(unittest.TestCase):
    """Black-box acceptance tests for ``JSONTimetableRepository``."""

    def setUp(self) -> None:
        self.repo = JSONTimetableRepository()
        self.validator = ConstraintValidator()

    def test_save_and_load_roundtrip_preserves_all_entities_and_policy(self) -> None:
        dataset, timetable = _build_rich_dataset_and_timetable(
            status=TimetableStatus.APPROVED, conflicted=False
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "nested" / "schedule.json"
            self.repo.save(target, dataset, timetable, validator=self.validator)

            self.assertTrue(target.is_file())
            # No stray temp files left behind
            self.assertEqual([p.name for p in target.parent.iterdir()], ["schedule.json"])

            raw = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(raw["schema_version"], SCHEMA_VERSION)

            loaded_ds, loaded_tt = self.repo.load(target)
            self.assertEqual(loaded_ds.to_dict(), dataset.to_dict())
            self.assertEqual(loaded_tt.to_dict(), timetable.to_dict())
            self.assertIs(loaded_ds.policy.term_type, TermType.SUMMER)
            self.assertTrue(loaded_ds.policy.strict_lecture_room_separation)
            self.assertFalse(loaded_ds.policy.avoid_friday_jummah)
            self.assertTrue(loaded_ds.instructors["I-TBC"].is_placeholder)
            self.assertEqual(loaded_tt.status, TimetableStatus.APPROVED)
            self.assertEqual(loaded_tt.metadata["nested"]["approved_by"], "dean")

    def test_approved_conflict_guard_raises_validation_error_without_writing_disk(self) -> None:
        dataset, bad_tt = _build_rich_dataset_and_timetable(
            status=TimetableStatus.APPROVED, conflicted=True
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            new_path = Path(tmpdir) / "should_not_exist.json"
            with self.assertRaises(ValidationError) as ctx:
                self.repo.save(new_path, dataset, bad_tt)
            self.assertGreater(len(ctx.exception.conflicts), 0)
            self.assertFalse(new_path.exists())

            # Existing valid file remains byte-identical on failed APPROVED overwrite
            good_ds, good_tt = _build_rich_dataset_and_timetable(
                status=TimetableStatus.APPROVED, conflicted=False
            )
            existing_path = Path(tmpdir) / "approved.json"
            self.repo.save(existing_path, good_ds, good_tt)
            prior_bytes = existing_path.read_bytes()

            with self.assertRaises(ValidationError):
                self.repo.save(existing_path, dataset, bad_tt)
            self.assertEqual(existing_path.read_bytes(), prior_bytes)

            # Same conflicted schedule saved as DRAFT or INVALID succeeds
            draft_path = Path(tmpdir) / "draft_conflicted.json"
            bad_tt.status = TimetableStatus.DRAFT
            self.repo.save(draft_path, dataset, bad_tt)
            _, loaded_draft = self.repo.load(draft_path)
            self.assertEqual(loaded_draft.status, TimetableStatus.DRAFT)

    def test_atomic_replacement_preserves_prior_file_on_write_error(self) -> None:
        good_ds, good_tt = _build_rich_dataset_and_timetable(
            status=TimetableStatus.DRAFT, conflicted=False
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "atomic.json"
            self.repo.save(target, good_ds, good_tt)
            prior_bytes = target.read_bytes()

            with patch("os.replace", side_effect=OSError("Simulated disk full")):
                with self.assertRaises((StorageError, OSError)):
                    self.repo.save(target, good_ds, good_tt)

            self.assertEqual(target.read_bytes(), prior_bytes)
            self.assertEqual([p.name for p in Path(tmpdir).iterdir()], ["atomic.json"])

    def test_load_raises_storage_error_on_invalid_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            missing = base / "missing.json"
            with self.assertRaises(StorageError):
                self.repo.load(missing)

            with self.assertRaises(StorageError):
                self.repo.load(base)

            corrupt = base / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(StorageError):
                self.repo.load(corrupt)

            non_dict = base / "list.json"
            non_dict.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(StorageError):
                self.repo.load(non_dict)

            missing_keys = base / "missing_keys.json"
            missing_keys.write_text(
                json.dumps({"schema_version": SCHEMA_VERSION}), encoding="utf-8"
            )
            with self.assertRaises(StorageError):
                self.repo.load(missing_keys)

            ds, tt = _build_rich_dataset_and_timetable(status=TimetableStatus.DRAFT)
            bad_ver = base / "bad_version.json"
            bad_ver.write_text(
                json.dumps(
                    {
                        "schema_version": "99.0",
                        "dataset": ds.to_dict(),
                        "timetable": tt.to_dict(),
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(StorageError):
                self.repo.load(bad_ver)

            bad_domain = base / "bad_domain.json"
            bad_ds_dict = ds.to_dict()
            bad_ds_dict["classrooms"][0]["capacity"] = -5
            bad_domain.write_text(
                json.dumps(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "dataset": bad_ds_dict,
                        "timetable": tt.to_dict(),
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(StorageError):
                self.repo.load(bad_domain)

    def test_checkpoint_save_and_load_roundtrip_and_errors(self) -> None:
        dataset, timetable = _build_rich_dataset_and_timetable(
            status=TimetableStatus.DRAFT, conflicted=False
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            ckpt = Path(tmpdir) / "checkpoints" / "recovery.ckpt.json"
            self.repo.save_checkpoint(ckpt, dataset, timetable)
            self.assertTrue(ckpt.is_file())
            self.assertEqual([p.name for p in ckpt.parent.iterdir()], ["recovery.ckpt.json"])

            loaded_ds, loaded_tt = self.repo.load_checkpoint(ckpt)
            self.assertEqual(loaded_ds.to_dict(), dataset.to_dict())
            self.assertEqual(loaded_tt.to_dict(), timetable.to_dict())

            with self.assertRaises(StorageError):
                self.repo.load_checkpoint(Path(tmpdir) / "absent.ckpt.json")

            corrupt_ckpt = Path(tmpdir) / "corrupt.ckpt.json"
            corrupt_ckpt.write_text("corrupt", encoding="utf-8")
            with self.assertRaises(StorageError):
                self.repo.load_checkpoint(corrupt_ckpt)


class TestSQLiteTimetableRepository(unittest.TestCase):
    """Black-box acceptance tests for ``SQLiteTimetableRepository``."""

    def setUp(self) -> None:
        self.repo = SQLiteTimetableRepository()
        self.validator = ConstraintValidator()

    def test_save_and_load_roundtrip(self) -> None:
        dataset, timetable = _build_rich_dataset_and_timetable(
            status=TimetableStatus.APPROVED, conflicted=False
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sub" / "timetable.db"
            self.repo.save(db_path, dataset, timetable, validator=self.validator)
            self.assertTrue(db_path.is_file())

            loaded_ds, loaded_tt = self.repo.load(db_path)
            self.assertEqual(loaded_ds.to_dict(), dataset.to_dict())
            self.assertEqual(loaded_tt.to_dict(), timetable.to_dict())
            self.assertIs(loaded_ds.policy.term_type, TermType.SUMMER)
            self.assertTrue(loaded_ds.instructors["I-TBC"].is_placeholder)
            self.assertEqual(
                loaded_ds.instructors["I-NEW"].preferred_slot_ids,
                ["MON_0830", "SAT_1030"],
            )

    def test_overwrite_replace_stability_leaves_no_stale_rows(self) -> None:
        ds1, tt1 = _build_rich_dataset_and_timetable(
            status=TimetableStatus.APPROVED, conflicted=False
        )
        ds2 = ScheduleDataset(
            courses={
                "CS-101": Course(
                    "CS-101", "Intro CS", "I-1", "S-1", weekly_sessions=1, requires_lab=False
                )
            },
            instructors={
                "I-1": Instructor("I-1", "Prof. Ali", available_slot_ids=["MON_0900"])
            },
            classrooms={"R-101": Classroom("R-101", capacity=40, room_type=RoomType.LECTURE)},
            sections={"S-1": StudentSection("S-1", "BSCS-1A", size=35)},
            time_slots={"MON_0900": TimeSlot("MON_0900", "Monday", "09:00", "10:00")},
            working_days=["Monday"],
            policy=SchedulePolicy(term_type=TermType.SPRING),
        )
        tt2 = Timetable(
            "TT-REPLACED",
            entries=[TimetableEntry("E-99", "CS-101", "I-1", "R-101", "S-1", "MON_0900")],
            status=TimetableStatus.DRAFT,
            term="Spring 2027",
            metadata={"replaced": True},
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "replace.db"
            self.repo.save(db_path, ds1, tt1)
            self.repo.save(db_path, ds2, tt2)
            # Repeat save to verify idempotent replace
            self.repo.save(db_path, ds2, tt2)

            loaded_ds, loaded_tt = self.repo.load(db_path)
            self.assertEqual(loaded_ds.to_dict(), ds2.to_dict())
            self.assertEqual(loaded_tt.to_dict(), tt2.to_dict())
            self.assertEqual(list(loaded_ds.courses.keys()), ["CS-101"])
            self.assertEqual(len(loaded_tt.entries), 1)

    def test_approved_conflict_guard_leaves_db_unmodified(self) -> None:
        good_ds, good_tt = _build_rich_dataset_and_timetable(
            status=TimetableStatus.APPROVED, conflicted=False
        )
        bad_ds, bad_tt = _build_rich_dataset_and_timetable(
            status=TimetableStatus.APPROVED, conflicted=True
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            new_db = Path(tmpdir) / "new_bad.db"
            with self.assertRaises(ValidationError) as ctx:
                self.repo.save(new_db, bad_ds, bad_tt)
            self.assertGreater(len(ctx.exception.conflicts), 0)
            self.assertFalse(new_db.exists())

            existing_db = Path(tmpdir) / "good.db"
            self.repo.save(existing_db, good_ds, good_tt)
            with self.assertRaises(ValidationError):
                self.repo.save(existing_db, bad_ds, bad_tt)

            loaded_ds, loaded_tt = self.repo.load(existing_db)
            self.assertEqual(loaded_ds.to_dict(), good_ds.to_dict())
            self.assertEqual(loaded_tt.to_dict(), good_tt.to_dict())

    def test_load_raises_storage_error_on_missing_empty_and_corrupt_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            with self.assertRaises(StorageError):
                self.repo.load(base / "missing.db")

            with self.assertRaises(StorageError):
                self.repo.load(base)

            empty_db = base / "empty.db"
            empty_db.write_bytes(b"")
            with self.assertRaises(StorageError):
                self.repo.load(empty_db)

            corrupt_db = base / "corrupt.db"
            corrupt_db.write_bytes(b"not a valid sqlite3 database payload" + os.urandom(32))
            with self.assertRaises(StorageError):
                self.repo.load(corrupt_db)

            incomplete_db = base / "incomplete.db"
            conn = sqlite3.connect(str(incomplete_db))
            conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.close()
            with self.assertRaises(StorageError):
                self.repo.load(incomplete_db)


if __name__ == "__main__":
    unittest.main()
