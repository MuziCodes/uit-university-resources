"""JSON and SQLite persistence repositories with atomic writes and validation guards.

Implements the Persistence Layer specified in ``PROJECT.md`` Section 3 and
``SPEC.md`` Section 6.1 (FR-09 / F10):

- ``JSONTimetableRepository``: Atomic JSON v1.0 persistence via temp file +
  ``flush()`` + ``os.fsync()`` + ``os.replace()``, plus checkpoint helpers.
- ``SQLiteTimetableRepository``: Transactional normalized SQLite persistence
  preserving every domain field (``preferred_slot_ids``, ``is_placeholder``,
  ``RoomType``, ``SchedulePolicy``, ``TermType``, ``Timetable.metadata``).

Both repositories enforce the non-negotiable invariant: a ``Timetable`` with
``status == TimetableStatus.APPROVED`` MUST pass deterministic validation
before disk is touched, raising ``ValidationError`` if any ``ERROR`` conflict
exists.

Zero GUI, network, or ``assert`` statements are permitted in this module.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from src.core.validator import ConstraintValidator
from src.models.config import SCHEMA_VERSION
from src.models.entities import (
    Classroom,
    Course,
    Instructor,
    ScheduleDataset,
    SchedulePolicy,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)
from src.models.errors import StorageError, TimetableError, ValidationError

_REQUIRED_SQLITE_TABLES: frozenset[str] = frozenset(
    {
        "metadata",
        "sections",
        "classrooms",
        "instructors",
        "time_slots",
        "courses",
        "timetable_entries",
    }
)
_SQLITE_MAGIC_HEADER: bytes = b"SQLite format 3\x00"


def _validate_repository_inputs(
    dataset: ScheduleDataset,
    timetable: Timetable,
    validator: ConstraintValidator | None,
) -> None:
    """Validate repository inputs and enforce the APPROVED-conflict guard."""
    if not isinstance(dataset, ScheduleDataset):
        raise TypeError(
            f"dataset must be a ScheduleDataset, got {type(dataset).__name__}."
        )
    if not isinstance(timetable, Timetable):
        raise TypeError(
            f"timetable must be a Timetable, got {type(timetable).__name__}."
        )
    if validator is not None and not isinstance(validator, ConstraintValidator):
        raise TypeError(
            "validator must be a ConstraintValidator or None, "
            f"got {type(validator).__name__}."
        )

    if timetable.status is TimetableStatus.APPROVED:
        active_validator = (
            validator if validator is not None else ConstraintValidator()
        )
        conflicts = active_validator.validate_timetable(timetable, dataset)
        errors = [conflict for conflict in conflicts if conflict.is_error]
        if errors:
            raise ValidationError(conflicts=errors)


def _coerce_path(path: Path | str, label: str = "path") -> Path:
    """Convert ``path`` to ``Path`` cleanly without using ``assert``."""
    if isinstance(path, Path):
        return path
    if isinstance(path, str):
        stripped = path.strip()
        if not stripped:
            raise StorageError(f"{label} must not be empty.")
        return Path(stripped)
    raise StorageError(
        f"{label} must be a Path or str, got {type(path).__name__}."
    )


class JSONTimetableRepository:
    """Atomic JSON v1.0 repository for ``ScheduleDataset`` and ``Timetable``."""

    def save(
        self,
        path: Path | str,
        dataset: ScheduleDataset,
        timetable: Timetable,
        validator: ConstraintValidator | None = None,
    ) -> None:
        """Atomically save ``(dataset, timetable)`` as JSON v1.0.

        Writes to a temporary sibling file, calls ``flush()`` and ``os.fsync()``,
        and atomically swaps into place via ``os.replace()``. Never touches the
        target file if ``timetable.status == APPROVED`` has hard conflicts.
        """
        _validate_repository_inputs(dataset, timetable, validator)
        target = _coerce_path(path, "path")
        if target.exists() and target.is_dir():
            raise StorageError(f"Target JSON path is a directory: {target}")

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "dataset": dataset.to_dict(),
                "timetable": timetable.to_dict(),
            }
            serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        except (OSError, TypeError, ValueError) as exc:
            raise StorageError(
                f"Failed to prepare JSON payload for {target}: {exc}"
            ) from exc

        tmp_path: Path | None = None
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=str(target.parent),
            )
            tmp_path = Path(raw_tmp)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
            tmp_path = None
        except OSError as exc:
            raise StorageError(
                f"Failed to write JSON timetable file {target}: {exc}"
            ) from exc
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def load(self, path: Path | str) -> tuple[ScheduleDataset, Timetable]:
        """Load and validate ``(ScheduleDataset, Timetable)`` from JSON."""
        target = _coerce_path(path, "path")
        if not target.exists():
            raise StorageError(f"JSON timetable file does not exist: {target}")
        if target.is_dir():
            raise StorageError(f"JSON timetable path is a directory: {target}")

        try:
            raw_text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise StorageError(
                f"Failed to read JSON timetable file {target}: {exc}"
            ) from exc

        if not raw_text.strip():
            raise StorageError(f"JSON timetable file is empty: {target}")

        try:
            parsed: Any = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise StorageError(
                f"Invalid JSON in timetable file {target}: {exc}"
            ) from exc

        if not isinstance(parsed, dict):
            raise StorageError(
                f"Expected top-level JSON object in {target}, "
                f"got {type(parsed).__name__}."
            )

        if "schema_version" in parsed:
            version = parsed["schema_version"]
            if not isinstance(version, str) or version.strip() != SCHEMA_VERSION:
                raise StorageError(
                    f"Unsupported schema_version {version!r} in {target} "
                    f"(expected {SCHEMA_VERSION!r})."
                )

        if "dataset" not in parsed or "timetable" not in parsed:
            raise StorageError(
                f"JSON file {target} missing required 'dataset' and/or "
                "'timetable' keys."
            )

        try:
            dataset = ScheduleDataset.from_dict(parsed["dataset"])
            timetable = Timetable.from_dict(parsed["timetable"])
        except (TimetableError, TypeError, ValueError, KeyError) as exc:
            raise StorageError(
                f"Corrupt or schema-invalid data in {target}: {exc}"
            ) from exc

        return dataset, timetable

    def save_checkpoint(
        self,
        path: Path | str,
        dataset: ScheduleDataset,
        timetable: Timetable,
        validator: ConstraintValidator | None = None,
    ) -> Path:
        """Atomically persist a crash-recovery checkpoint JSON file."""
        target = _coerce_path(path, "checkpoint_path")
        self.save(target, dataset, timetable, validator=validator)
        return target

    def load_checkpoint(
        self,
        path: Path | str,
    ) -> tuple[ScheduleDataset, Timetable]:
        """Load a crash-recovery checkpoint JSON file."""
        return self.load(path)


class SQLiteTimetableRepository:
    """Transactional normalized SQLite repository for schedules."""

    def save(
        self,
        db_path: Path | str,
        dataset: ScheduleDataset,
        timetable: Timetable,
        validator: ConstraintValidator | None = None,
    ) -> None:
        """Persist ``(dataset, timetable)`` transactionally into SQLite."""
        _validate_repository_inputs(dataset, timetable, validator)
        target = _coerce_path(db_path, "db_path")
        if target.exists() and target.is_dir():
            raise StorageError(f"Target SQLite path is a directory: {target}")

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                f"Failed to create parent directory for {target}: {exc}"
            ) from exc

        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(target))
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS metadata (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS sections (
                        section_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        size INTEGER NOT NULL,
                        program TEXT NOT NULL,
                        semester TEXT NOT NULL,
                        batch TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS classrooms (
                        room_id TEXT PRIMARY KEY,
                        capacity INTEGER NOT NULL,
                        room_type TEXT NOT NULL,
                        name TEXT NOT NULL,
                        building TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS instructors (
                        instructor_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        initials TEXT NOT NULL,
                        department TEXT NOT NULL,
                        available_slot_ids_json TEXT NOT NULL,
                        preferred_slot_ids_json TEXT NOT NULL,
                        is_placeholder INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS time_slots (
                        slot_id TEXT PRIMARY KEY,
                        day TEXT NOT NULL,
                        start_time TEXT NOT NULL,
                        end_time TEXT NOT NULL,
                        is_lab_slot INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS courses (
                        course_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        instructor_id TEXT NOT NULL,
                        section_id TEXT NOT NULL,
                        weekly_sessions INTEGER NOT NULL,
                        requires_lab INTEGER NOT NULL,
                        theory_credits INTEGER NOT NULL,
                        lab_credits INTEGER NOT NULL,
                        session_duration_minutes INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS timetable_entries (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        entry_id TEXT NOT NULL,
                        course_id TEXT NOT NULL,
                        instructor_id TEXT NOT NULL,
                        room_id TEXT NOT NULL,
                        section_id TEXT NOT NULL,
                        slot_id TEXT NOT NULL
                    );
                    """
                )

                conn.execute("DELETE FROM timetable_entries")
                conn.execute("DELETE FROM courses")
                conn.execute("DELETE FROM time_slots")
                conn.execute("DELETE FROM instructors")
                conn.execute("DELETE FROM classrooms")
                conn.execute("DELETE FROM sections")
                conn.execute("DELETE FROM metadata")

                tt_dict = timetable.to_dict()
                meta_rows = [
                    ("schema_version", SCHEMA_VERSION),
                    ("timetable_id", timetable.timetable_id),
                    ("status", timetable.status.value),
                    ("term", timetable.term),
                    (
                        "timetable_metadata_json",
                        json.dumps(tt_dict["metadata"], ensure_ascii=False),
                    ),
                    (
                        "working_days_json",
                        json.dumps(list(dataset.working_days), ensure_ascii=False),
                    ),
                    (
                        "policy_json",
                        json.dumps(dataset.policy.to_dict(), ensure_ascii=False),
                    ),
                ]
                conn.executemany(
                    "INSERT INTO metadata (key, value) VALUES (?, ?)",
                    meta_rows,
                )

                conn.executemany(
                    """
                    INSERT INTO sections (
                        section_id, name, size, program, semester, batch
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            sec.section_id,
                            sec.name,
                            sec.size,
                            sec.program,
                            sec.semester,
                            sec.batch,
                        )
                        for sec in dataset.sections.values()
                    ],
                )

                conn.executemany(
                    """
                    INSERT INTO classrooms (
                        room_id, capacity, room_type, name, building
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            room.room_id,
                            room.capacity,
                            room.room_type.value,
                            room.name,
                            room.building,
                        )
                        for room in dataset.classrooms.values()
                    ],
                )

                conn.executemany(
                    """
                    INSERT INTO instructors (
                        instructor_id, name, initials, department,
                        available_slot_ids_json, preferred_slot_ids_json,
                        is_placeholder
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            inst.instructor_id,
                            inst.name,
                            inst.initials,
                            inst.department,
                            json.dumps(list(inst.available_slot_ids), ensure_ascii=False),
                            json.dumps(list(inst.preferred_slot_ids), ensure_ascii=False),
                            1 if inst.is_placeholder else 0,
                        )
                        for inst in dataset.instructors.values()
                    ],
                )

                conn.executemany(
                    """
                    INSERT INTO time_slots (
                        slot_id, day, start_time, end_time, is_lab_slot
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            slot.slot_id,
                            slot.day,
                            slot.start_time,
                            slot.end_time,
                            1 if slot.is_lab_slot else 0,
                        )
                        for slot in dataset.time_slots.values()
                    ],
                )

                conn.executemany(
                    """
                    INSERT INTO courses (
                        course_id, title, instructor_id, section_id,
                        weekly_sessions, requires_lab, theory_credits,
                        lab_credits, session_duration_minutes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            course.course_id,
                            course.title,
                            course.instructor_id,
                            course.section_id,
                            course.weekly_sessions,
                            1 if course.requires_lab else 0,
                            course.theory_credits,
                            course.lab_credits,
                            course.session_duration_minutes,
                        )
                        for course in dataset.courses.values()
                    ],
                )

                conn.executemany(
                    """
                    INSERT INTO timetable_entries (
                        entry_id, course_id, instructor_id, room_id,
                        section_id, slot_id
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            entry.entry_id,
                            entry.course_id,
                            entry.instructor_id,
                            entry.room_id,
                            entry.section_id,
                            entry.slot_id,
                        )
                        for entry in timetable.entries
                    ],
                )
        except (sqlite3.Error, OSError, TypeError, ValueError) as exc:
            raise StorageError(
                f"Failed to save SQLite timetable database {target}: {exc}"
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def load(self, db_path: Path | str) -> tuple[ScheduleDataset, Timetable]:
        """Load ``(ScheduleDataset, Timetable)`` from a SQLite database."""
        target = _coerce_path(db_path, "db_path")
        if not target.exists():
            raise StorageError(f"SQLite database does not exist: {target}")
        if target.is_dir():
            raise StorageError(f"SQLite database path is a directory: {target}")

        try:
            file_size = target.stat().st_size
            if file_size < len(_SQLITE_MAGIC_HEADER):
                raise StorageError(
                    f"SQLite database is empty or truncated: {target}"
                )
            with target.open("rb") as handle:
                header = handle.read(len(_SQLITE_MAGIC_HEADER))
            if header != _SQLITE_MAGIC_HEADER:
                raise StorageError(
                    f"File is not a valid SQLite 3 database: {target}"
                )
        except OSError as exc:
            raise StorageError(
                f"Failed to inspect SQLite database {target}: {exc}"
            ) from exc

        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(target))
            conn.row_factory = sqlite3.Row

            existing_tables = {
                str(row["name"])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing_tables = _REQUIRED_SQLITE_TABLES - existing_tables
            if missing_tables:
                raise StorageError(
                    f"SQLite database {target} missing required table(s): "
                    f"{sorted(missing_tables)}"
                )

            meta_rows = conn.execute("SELECT key, value FROM metadata").fetchall()
            meta = {str(row["key"]): str(row["value"]) for row in meta_rows}
            if "schema_version" not in meta:
                raise StorageError(
                    f"SQLite database {target} missing 'schema_version' metadata."
                )
            if meta["schema_version"].strip() != SCHEMA_VERSION:
                raise StorageError(
                    f"Unsupported SQLite schema_version {meta['schema_version']!r} "
                    f"in {target} (expected {SCHEMA_VERSION!r})."
                )

            sections: dict[str, StudentSection] = {}
            for row in conn.execute("SELECT * FROM sections").fetchall():
                sec = StudentSection(
                    section_id=str(row["section_id"]),
                    name=str(row["name"]),
                    size=int(row["size"]),
                    program=str(row["program"]),
                    semester=str(row["semester"]),
                    batch=str(row["batch"]),
                )
                sections[sec.section_id] = sec

            classrooms: dict[str, Classroom] = {}
            for row in conn.execute("SELECT * FROM classrooms").fetchall():
                room = Classroom(
                    room_id=str(row["room_id"]),
                    capacity=int(row["capacity"]),
                    room_type=str(row["room_type"]),  # type: ignore[arg-type]
                    name=str(row["name"]),
                    building=str(row["building"]),
                )
                classrooms[room.room_id] = room

            instructors: dict[str, Instructor] = {}
            for row in conn.execute("SELECT * FROM instructors").fetchall():
                inst = Instructor(
                    instructor_id=str(row["instructor_id"]),
                    name=str(row["name"]),
                    available_slot_ids=json.loads(str(row["available_slot_ids_json"])),
                    initials=str(row["initials"]),
                    department=str(row["department"]),
                    preferred_slot_ids=json.loads(str(row["preferred_slot_ids_json"])),
                    is_placeholder=bool(int(row["is_placeholder"])),
                )
                instructors[inst.instructor_id] = inst

            time_slots: dict[str, TimeSlot] = {}
            for row in conn.execute("SELECT * FROM time_slots").fetchall():
                slot = TimeSlot(
                    slot_id=str(row["slot_id"]),
                    day=str(row["day"]),
                    start_time=str(row["start_time"]),
                    end_time=str(row["end_time"]),
                    is_lab_slot=bool(int(row["is_lab_slot"])),
                )
                time_slots[slot.slot_id] = slot

            courses: dict[str, Course] = {}
            for row in conn.execute("SELECT * FROM courses").fetchall():
                course = Course(
                    course_id=str(row["course_id"]),
                    title=str(row["title"]),
                    instructor_id=str(row["instructor_id"]),
                    section_id=str(row["section_id"]),
                    weekly_sessions=int(row["weekly_sessions"]),
                    requires_lab=bool(int(row["requires_lab"])),
                    theory_credits=int(row["theory_credits"]),
                    lab_credits=int(row["lab_credits"]),
                    session_duration_minutes=int(row["session_duration_minutes"]),
                )
                courses[course.course_id] = course

            working_days = json.loads(meta["working_days_json"])
            policy = SchedulePolicy.from_dict(json.loads(meta["policy_json"]))
            dataset = ScheduleDataset(
                courses=courses,
                instructors=instructors,
                classrooms=classrooms,
                sections=sections,
                time_slots=time_slots,
                working_days=working_days,
                policy=policy,
            )

            entry_rows = conn.execute(
                "SELECT * FROM timetable_entries ORDER BY seq ASC"
            ).fetchall()
            entries = [
                TimetableEntry(
                    entry_id=str(row["entry_id"]),
                    course_id=str(row["course_id"]),
                    instructor_id=str(row["instructor_id"]),
                    room_id=str(row["room_id"]),
                    section_id=str(row["section_id"]),
                    slot_id=str(row["slot_id"]),
                )
                for row in entry_rows
            ]
            tt_metadata = json.loads(meta.get("timetable_metadata_json", "{}"))
            timetable = Timetable(
                timetable_id=meta["timetable_id"],
                entries=entries,
                status=TimetableStatus(meta["status"]),
                term=meta["term"],
                metadata=tt_metadata,
            )
            return dataset, timetable
        except StorageError:
            raise
        except (
            sqlite3.Error,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
            TimetableError,
        ) as exc:
            raise StorageError(
                f"Failed to load SQLite timetable database {target}: {exc}"
            ) from exc
        finally:
            if conn is not None:
                conn.close()


__all__ = [
    "JSONTimetableRepository",
    "SQLiteTimetableRepository",
]
