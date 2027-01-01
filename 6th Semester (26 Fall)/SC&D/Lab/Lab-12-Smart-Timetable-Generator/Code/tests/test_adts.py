"""Comprehensive unit tests for Formal ADTs (SDC Lab 08 / Milestone M1).

Covers ``SparseOccupancyMatrix``, ``TimetableCommand``, and ``TimetableUndoRedo``
including strict ``bool``/non-finite/negative-index guards, multi-entry collision
preservation, partial interval overlaps (3-hr UIT labs vs 55-min lectures),
empty-dataset safety, deep copy/transpose isolation, and exception-safe
dual-stack Undo/Redo invariants.
"""

from __future__ import annotations

from types import MappingProxyType
import unittest
from typing import Any

from src.models import (
    Classroom,
    Conflict,
    ConflictError,
    Instructor,
    RoomType,
    ScheduleDataset,
    SparseOccupancyMatrix,
    StorageError,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableCommand,
    TimetableEntry,
    TimetableUndoRedo,
    UIT_BRAND_COLORS,
    safe_operation,
)


class _RecordingCommand(TimetableCommand):
    """Concrete reversible command recording execution history onto a shared list."""

    def __init__(
        self,
        log: list[str],
        label: str,
        *,
        fail_execute_on_call: int | None = None,
        fail_undo: bool = False,
        return_value: Any = None,
    ) -> None:
        super().__init__(description=label)
        self._log = log
        self._label = label
        self._fail_execute_on_call = fail_execute_on_call
        self._fail_undo = fail_undo
        self._return_value = return_value if return_value is not None else label
        self._exec_calls = 0

    def execute(self) -> Any:
        """Apply command or raise on the configured execution attempt."""
        self._exec_calls += 1
        if self._fail_execute_on_call == self._exec_calls:
            raise ConflictError(
                conflicts=[Conflict("C-01", f"Simulated failure in {self._label}")]
            )
        self._log.append(f"do:{self._label}")
        return self._return_value

    def undo(self) -> None:
        """Revert command or raise if configured to fail on undo."""
        if self._fail_undo:
            raise RuntimeError(f"Simulated undo failure in {self._label}")
        self._log.append(f"undo:{self._label}")


class _DefaultNameCommand(TimetableCommand):
    """Concrete command omitting super().__init__() to test class-name fallback."""

    def execute(self) -> str:
        return "ok"

    def undo(self) -> None:
        return None


class _MoveEntryCommand(TimetableCommand):
    """Domain-integrated command moving a TimetableEntry's slot and/or room."""

    def __init__(
        self,
        timetable: Timetable,
        entry_id: str,
        new_slot_id: str,
        new_room_id: str,
        *,
        reject_with_conflict: bool = False,
    ) -> None:
        super().__init__(description=f"Move {entry_id} -> {new_slot_id}/{new_room_id}")
        self._timetable = timetable
        self._entry_id = entry_id
        self._new_slot_id = new_slot_id
        self._new_room_id = new_room_id
        self._reject = reject_with_conflict
        self._old_slot_id: str | None = None
        self._old_room_id: str | None = None

    def execute(self) -> TimetableEntry:
        """Move target entry or raise ConflictError without mutating timetable."""
        if self._reject:
            raise ConflictError(
                conflicts=[
                    Conflict(
                        "C-02",
                        f"Room {self._new_room_id} occupied at {self._new_slot_id}",
                        entry_ids=(self._entry_id,),
                    )
                ]
            )
        entry = self._timetable.get_entry(self._entry_id)
        if entry is None:
            raise KeyError(self._entry_id)
        self._old_slot_id = entry.slot_id
        self._old_room_id = entry.room_id
        entry.slot_id = self._new_slot_id
        entry.room_id = self._new_room_id
        return entry

    def undo(self) -> None:
        """Restore original slot and room on the target entry."""
        entry = self._timetable.get_entry(self._entry_id)
        if entry is not None and self._old_slot_id and self._old_room_id:
            entry.slot_id = self._old_slot_id
            entry.room_id = self._old_room_id


class TestSparseOccupancyMatrixCore(unittest.TestCase):
    """Test core Creator/Mutator/Observer/Producer semantics on SparseOccupancyMatrix."""

    def test_creator_and_empty_observers(self) -> None:
        """Empty matrix reports exact shape, zero non-zeros, 0.0 density, empty COO."""
        matrix = SparseOccupancyMatrix(3, 4)
        self.assertEqual(matrix.rows, 3)
        self.assertEqual(matrix.cols, 4)
        self.assertEqual(matrix.shape, (3, 4))
        self.assertEqual(matrix.non_zero_count(), 0)
        self.assertAlmostEqual(matrix.density(), 0.0)
        self.assertIsNone(matrix.get(0, 0))
        self.assertIsNone(matrix.get(2, 3))
        self.assertEqual(matrix.to_coo(), ([], [], []))
        self.assertIn("rows=3, cols=4, non_zero=0", repr(matrix))

    def test_creator_dimension_guards(self) -> None:
        """Constructor rejects bool, non-int, zero, and negative dimensions."""
        for bad_rows, bad_cols in (
            (True, 2),
            (2, False),
            (2.5, 2),
            ("3", 2),
            (None, 2),
        ):
            with self.assertRaises(TypeError):
                SparseOccupancyMatrix(bad_rows, bad_cols)  # type: ignore[arg-type]

        for bad_rows, bad_cols in ((0, 2), (2, 0), (0, 0), (-1, 3), (3, -2)):
            with self.assertRaises(ValueError):
                SparseOccupancyMatrix(bad_rows, bad_cols)

    def test_set_get_clear_none_pruning_and_density(self) -> None:
        """set/clear update sparsity cleanly, prune None, and reject NaN/Inf."""
        matrix = SparseOccupancyMatrix(2, 5)
        matrix.set(0, 1, "E-1")
        matrix.set(1, 4, ["E-2"])
        self.assertEqual(matrix.non_zero_count(), 2)
        self.assertAlmostEqual(matrix.density(), 0.2)
        self.assertEqual(matrix.get(0, 1), "E-1")

        # Overwrite does not double-count
        matrix.set(0, 1, "E-1-UPDATED")
        self.assertEqual(matrix.non_zero_count(), 2)
        self.assertEqual(matrix.get(0, 1), "E-1-UPDATED")

        # Reject NaN/Inf without mutating existing cell
        for non_finite in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                matrix.set(0, 1, non_finite)
        self.assertEqual(matrix.get(0, 1), "E-1-UPDATED")

        # Setting None prunes cell
        matrix.set(0, 1, None)
        self.assertIsNone(matrix.get(0, 1))
        self.assertEqual(matrix.non_zero_count(), 1)
        self.assertAlmostEqual(matrix.density(), 0.1)

        # clear() removes cell and is idempotent on empty cell
        matrix.clear(1, 4)
        matrix.clear(1, 4)
        self.assertEqual(matrix.non_zero_count(), 0)
        self.assertAlmostEqual(matrix.density(), 0.0)

    def test_strict_index_guards_block_bool_and_negative_wraparound(self) -> None:
        """get/set/clear raise TypeError on bool/non-int and IndexError on negative/OOB."""
        matrix = SparseOccupancyMatrix(2, 3)
        matrix.set(1, 2, "LAST-CELL")

        for bad_r, bad_c in (
            (True, 0),
            (0, False),
            (0.0, 1),
            ("0", 1),
            (None, 0),
        ):
            with self.assertRaises(TypeError):
                matrix.get(bad_r, bad_c)  # type: ignore[arg-type]
            with self.assertRaises(TypeError):
                matrix.set(bad_r, bad_c, "X")  # type: ignore[arg-type]
            with self.assertRaises(TypeError):
                matrix.clear(bad_r, bad_c)  # type: ignore[arg-type]

        for oob_r, oob_c in ((-1, 0), (0, -1), (-1, -1), (2, 0), (0, 3), (5, 5)):
            with self.assertRaises(IndexError):
                matrix.get(oob_r, oob_c)
            with self.assertRaises(IndexError):
                matrix.set(oob_r, oob_c, "X")
            with self.assertRaises(IndexError):
                matrix.clear(oob_r, oob_c)

        # Original last cell remains intact
        self.assertEqual(matrix.get(1, 2), "LAST-CELL")

    def test_transpose_producer_and_immutability(self) -> None:
        """transpose() swaps dimensions/coords without mutating or aliasing source."""
        matrix = SparseOccupancyMatrix(2, 3)
        matrix.set(0, 2, ["E-1"])
        matrix.set(1, 0, ["E-2"])

        transposed = matrix.transpose()
        self.assertEqual(transposed.shape, (3, 2))
        self.assertEqual(transposed.non_zero_count(), 2)
        self.assertAlmostEqual(transposed.density(), matrix.density())
        self.assertEqual(transposed.get(2, 0), ["E-1"])
        self.assertEqual(transposed.get(0, 1), ["E-2"])

        # Mutating transposed cells/lists must not affect original
        transposed.get(2, 0).append("MUTATED")
        transposed.set(1, 1, ["NEW"])
        self.assertEqual(matrix.get(0, 2), ["E-1"])
        self.assertEqual(matrix.non_zero_count(), 2)

        # Double transpose restores shape & values
        clean_t = matrix.transpose().transpose()
        self.assertEqual(clean_t.shape, (2, 3))
        self.assertEqual(clean_t.to_coo(), matrix.to_coo())

    def test_copy_producer_deep_independence(self) -> None:
        """copy() deeply clones both raw matrices and domain-backed matrices."""
        raw = SparseOccupancyMatrix(2, 2)
        raw.set(0, 1, {"entries": ["E-1"]})
        raw_copy = raw.copy()
        raw_copy.get(0, 1)["entries"].append("X")
        raw_copy.set(1, 0, ["EXTRA"])
        self.assertEqual(raw.get(0, 1), {"entries": ["E-1"]})
        self.assertEqual(raw.non_zero_count(), 1)

        # Also verify to_coo deep-copies payloads
        rows, cols, vals = raw.to_coo()
        self.assertEqual((rows, cols), ([0], [1]))
        vals[0]["entries"].append("COO-MUTATED")
        self.assertEqual(raw.get(0, 1), {"entries": ["E-1"]})

        # Domain-backed matrix copy isolation
        ds = ScheduleDataset()
        s_mon = TimeSlot("MON-1", "Monday", "08:30", "09:25")
        ds.add_time_slot(s_mon)
        ds.add_section(StudentSection("SEC-1", "BSSE-5A", 40))
        ds.add_classroom(Classroom("R-201", 50))
        ds.add_instructor(Instructor("I-1", "Engr. Usman", ["MON-1"]))
        tt = Timetable(
            "TT-1",
            entries=[TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-1", "MON-1")],
        )
        domain_m = SparseOccupancyMatrix.from_timetable(tt, ds)
        domain_copy = domain_m.copy()

        r_idx = domain_copy.row_index("room:R-201")
        c_idx = domain_copy.col_index("MON-1")
        self.assertIsNotNone(r_idx)
        self.assertIsNotNone(c_idx)
        assert r_idx is not None and c_idx is not None  # narrow Optional for test

        domain_copy.get(r_idx, c_idx).append("E-MUTATED")
        self.assertEqual(domain_m.has_conflict("room:R-201", s_mon), ["E-1"])
        self.assertEqual(
            domain_copy.has_conflict("room:R-201", s_mon), ["E-1", "E-MUTATED"]
        )

        domain_copy.clear(r_idx, c_idx)
        self.assertEqual(domain_copy.has_conflict("room:R-201", s_mon), [])
        self.assertEqual(domain_m.has_conflict("room:R-201", s_mon), ["E-1"])

    def test_sparse_matrix_with_mapping_proxy_cell_in_safe_operation_fallback(self) -> None:
        """SparseOccupancyMatrix with MappingProxyType cells clones cleanly in @safe_operation."""
        matrix = SparseOccupancyMatrix(2, 2)
        mutable_tags = ["slot-a"]
        backing_meta: dict[str, Any] = {"tags": mutable_tags, "brand": UIT_BRAND_COLORS}
        cell_proxy: MappingProxyType[str, Any] = MappingProxyType(backing_meta)
        matrix.set(0, 0, UIT_BRAND_COLORS)
        matrix.set(1, 1, cell_proxy)

        @safe_operation(fallback=matrix, reraise_domain=False)
        def compute_matrix(domain_err: bool) -> SparseOccupancyMatrix:
            if domain_err:
                raise StorageError("matrix load failed")
            raise RuntimeError("matrix compute failed")

        # Mutate original matrix and backing dict after decoration
        mutable_tags.append("external_mutation")
        backing_meta["added"] = True
        matrix.clear(0, 0)

        res_1 = compute_matrix(False)
        self.assertIsInstance(res_1, SparseOccupancyMatrix)
        self.assertIsNot(res_1, matrix)
        self.assertEqual(res_1.non_zero_count(), 2)
        self.assertIsInstance(res_1.get(0, 0), MappingProxyType)
        self.assertIsNot(res_1.get(0, 0), UIT_BRAND_COLORS)
        self.assertEqual(res_1.get(0, 0), UIT_BRAND_COLORS)
        self.assertIsInstance(res_1.get(1, 1), MappingProxyType)
        self.assertEqual(res_1.get(1, 1)["tags"], ["slot-a"])
        self.assertNotIn("added", res_1.get(1, 1))
        with self.assertRaises(TypeError):
            res_1.get(0, 0)["injected"] = "bad"

        # Mutating returned clone does not affect subsequent fallback invocations
        res_1.get(1, 1)["tags"].append("caller_mutation")
        res_1.clear(1, 1)

        res_2 = compute_matrix(True)
        self.assertEqual(res_2.non_zero_count(), 2)
        self.assertEqual(res_2.get(1, 1)["tags"], ["slot-a"])


class TestSparseOccupancyMatrixDomain(unittest.TestCase):
    """Test domain-backed SparseOccupancyMatrix.from_timetable & has_conflict."""

    def test_make_resource_key_and_guards(self) -> None:
        """make_resource_key validates kind and non-empty resource_id."""
        self.assertEqual(
            SparseOccupancyMatrix.make_resource_key("room", "CL-I"), "room:CL-I"
        )
        self.assertEqual(
            SparseOccupancyMatrix.make_resource_key("instructor", "UW"),
            "instructor:UW",
        )
        self.assertEqual(
            SparseOccupancyMatrix.make_resource_key("section", "BSSE-5A"),
            "section:BSSE-5A",
        )
        with self.assertRaises(ValueError):
            SparseOccupancyMatrix.make_resource_key("course", "CSE-301")
        with self.assertRaises(ValueError):
            SparseOccupancyMatrix.make_resource_key("room", "   ")
        with self.assertRaises(TypeError):
            SparseOccupancyMatrix.make_resource_key(123, "R1")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            SparseOccupancyMatrix.make_resource_key("room", 123)  # type: ignore[arg-type]

    def test_from_timetable_empty_timetable_and_empty_dataset(self) -> None:
        """from_timetable safely handles completely empty and populated-empty inputs."""
        slot = TimeSlot("MON-1", "Monday", "08:30", "09:25")

        empty_m = SparseOccupancyMatrix.from_timetable(Timetable("EMPTY"), ScheduleDataset())
        self.assertEqual(empty_m.shape, (1, 1))
        self.assertEqual(empty_m.non_zero_count(), 0)
        self.assertAlmostEqual(empty_m.density(), 0.0)
        self.assertEqual(empty_m.has_conflict("room:R-101", slot), [])
        self.assertEqual(empty_m.occupied_entries("room:R-101"), [])
        self.assertEqual(empty_m.transpose().shape, (1, 1))
        self.assertEqual(empty_m.copy().shape, (1, 1))

        ds = ScheduleDataset()
        ds.add_time_slot(slot)
        ds.add_classroom(Classroom("R-101", 50))
        pop_empty_m = SparseOccupancyMatrix.from_timetable(Timetable("EMPTY-2"), ds)
        self.assertGreaterEqual(pop_empty_m.rows, 1)
        self.assertGreaterEqual(pop_empty_m.cols, 1)
        self.assertEqual(pop_empty_m.non_zero_count(), 0)
        self.assertEqual(pop_empty_m.has_conflict("room:R-101", slot), [])

    def test_from_timetable_rejects_invalid_types(self) -> None:
        """from_timetable enforces strict Timetable and ScheduleDataset types."""
        with self.assertRaises(TypeError):
            SparseOccupancyMatrix.from_timetable(None, ScheduleDataset())  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            SparseOccupancyMatrix.from_timetable(Timetable("T1"), {})  # type: ignore[arg-type]

    def test_from_timetable_prefixed_resource_key_isolation(self) -> None:
        """Identical raw IDs across room, instructor, and section never collide."""
        s1 = TimeSlot("S1", "Monday", "08:30", "09:25")
        s2 = TimeSlot("S2", "Monday", "09:30", "10:25")
        s3 = TimeSlot("S3", "Monday", "10:30", "11:25")
        ds = ScheduleDataset()
        for slot in (s1, s2, s3):
            ds.add_time_slot(slot)
        ds.add_classroom(Classroom("ID-1", 50))
        ds.add_classroom(Classroom("R-OTHER", 50))
        ds.add_instructor(Instructor("ID-1", "Shared Inst", ["S1", "S2", "S3"]))
        ds.add_instructor(Instructor("I-OTHER", "Other Inst", ["S1", "S2", "S3"]))
        ds.add_section(StudentSection("ID-1", "Shared Sec", 30))
        ds.add_section(StudentSection("S-OTHER", "Other Sec", 30))

        tt = Timetable(
            "TT-ISO",
            entries=[
                TimetableEntry("E-ROOM", "C1", "I-OTHER", "ID-1", "S-OTHER", "S1"),
                TimetableEntry("E-INST", "C2", "ID-1", "R-OTHER", "S-OTHER", "S2"),
                TimetableEntry("E-SEC", "C3", "I-OTHER", "R-OTHER", "ID-1", "S3"),
            ],
        )
        matrix = SparseOccupancyMatrix.from_timetable(tt, ds)

        self.assertEqual(matrix.has_conflict("room:ID-1", s1), ["E-ROOM"])
        self.assertEqual(matrix.has_conflict("room:ID-1", s2), [])
        self.assertEqual(matrix.has_conflict("instructor:ID-1", s2), ["E-INST"])
        self.assertEqual(matrix.has_conflict("instructor:ID-1", s1), [])
        self.assertEqual(matrix.has_conflict("section:ID-1", s3), ["E-SEC"])
        self.assertEqual(matrix.has_conflict("section:ID-1", s1), [])
        # Unprefixed key never ambiguously matches
        self.assertEqual(matrix.has_conflict("ID-1", s1), [])

    def test_from_timetable_preserves_multi_entry_same_cell_collisions(self) -> None:
        """Two entries booked in the exact same room and slot both persist."""
        slot = TimeSlot("MON-1", "Monday", "08:30", "09:25")
        ds = ScheduleDataset()
        ds.add_time_slot(slot)
        ds.add_classroom(Classroom("R-101", 50))
        ds.add_instructor(Instructor("I-1", "Inst 1", ["MON-1"]))
        ds.add_instructor(Instructor("I-2", "Inst 2", ["MON-1"]))
        ds.add_section(StudentSection("S-1", "Sec 1", 30))
        ds.add_section(StudentSection("S-2", "Sec 2", 30))

        tt = Timetable(
            "TT-COLLIDE",
            entries=[
                TimetableEntry("E-1", "C-1", "I-1", "R-101", "S-1", "MON-1"),
                TimetableEntry("E-2", "C-2", "I-2", "R-101", "S-2", "MON-1"),
            ],
        )
        matrix = SparseOccupancyMatrix.from_timetable(tt, ds)
        self.assertEqual(matrix.has_conflict("room:R-101", slot), ["E-1", "E-2"])
        self.assertEqual(
            matrix.has_conflict("room:R-101", slot, exclude_entry_id="E-1"),
            ["E-2"],
        )
        self.assertEqual(matrix.occupied_entries("room:R-101"), ["E-1", "E-2"])

    def test_has_conflict_partial_overlaps_3hr_lab_vs_55min_lectures(self) -> None:
        """Detects partial overlaps for 3-hr UIT labs vs 55-min lectures & staggered labs."""
        lab_mon = TimeSlot("LAB-MON", "Monday", "08:30", "11:25", is_lab_slot=True)
        stag_wed = TimeSlot("LAB-WED", "Wednesday", "11:30", "14:25", is_lab_slot=True)
        ds = ScheduleDataset()
        ds.add_time_slot(lab_mon)
        ds.add_time_slot(stag_wed)
        ds.add_classroom(Classroom("CL-IV", 50, RoomType.COMPUTER_LAB))
        ds.add_instructor(Instructor("TA", "Mr. Talha", ["LAB-MON", "LAB-WED"]))
        ds.add_section(StudentSection("BSSE-5A", "BS-SE 5A", 45))

        tt = Timetable(
            "TT-UIT",
            entries=[
                TimetableEntry("E-LAB1", "CSE-301L", "TA", "CL-IV", "BSSE-5A", "LAB-MON"),
                TimetableEntry("E-LAB2", "CSC-201L", "TA", "CL-IV", "BSSE-5A", "LAB-WED"),
            ],
        )
        matrix = SparseOccupancyMatrix.from_timetable(tt, ds)

        # Partial overlaps against Monday 08:30-11:25
        for probe in (
            TimeSlot("P1", "Monday", "08:30", "09:25"),
            TimeSlot("P2", "Monday", "09:30", "10:25"),
            TimeSlot("P3", "Monday", "10:30", "11:25"),
            TimeSlot("P4", "Monday", "11:00", "12:00"),
        ):
            self.assertEqual(matrix.has_conflict("room:CL-IV", probe), ["E-LAB1"])
            self.assertEqual(matrix.has_conflict("instructor:TA", probe), ["E-LAB1"])
            self.assertEqual(matrix.has_conflict("section:BSSE-5A", probe), ["E-LAB1"])

        # Non-overlapping: touching, 5-min gap, and different day
        for safe_probe in (
            TimeSlot("SAFE-1", "Monday", "11:25", "12:20"),
            TimeSlot("SAFE-2", "Monday", "11:30", "12:25"),
            TimeSlot("SAFE-3", "Tuesday", "09:30", "10:25"),
        ):
            self.assertEqual(matrix.has_conflict("room:CL-IV", safe_probe), [])

        # Staggered lab collision on Wednesday (11:30-14:25 vs 12:30-15:25)
        staggered_probe = TimeSlot("WED-STAG", "Wednesday", "12:30", "15:25", is_lab_slot=True)
        self.assertEqual(matrix.has_conflict("room:CL-IV", staggered_probe), ["E-LAB2"])

    def test_from_timetable_orphan_references_and_mutation_sync(self) -> None:
        """Orphan IDs never crash from_timetable; set/clear immediately sync has_conflict."""
        known_slot = TimeSlot("MON-1", "Monday", "08:30", "09:25")
        orphan_probe = TimeSlot("ORPHAN-SLOT", "Thursday", "10:00", "11:00")
        ds = ScheduleDataset()
        ds.add_time_slot(known_slot)

        tt = Timetable(
            "TT-ORPHAN",
            entries=[
                TimetableEntry("E-1", "C-1", "I-ORPHAN", "R-ORPHAN", "S-ORPHAN", "MON-1"),
                TimetableEntry("E-2", "C-2", "I-ORPHAN", "R-ORPHAN", "S-ORPHAN", "ORPHAN-SLOT"),
            ],
        )
        matrix = SparseOccupancyMatrix.from_timetable(tt, ds)
        self.assertEqual(matrix.has_conflict("room:R-ORPHAN", known_slot), ["E-1"])
        self.assertEqual(matrix.has_conflict("room:R-ORPHAN", orphan_probe), ["E-2"])

        # Single-source-of-truth sync after clear()
        r_idx = matrix.row_index("room:R-ORPHAN")
        c_idx = matrix.col_index("MON-1")
        self.assertIsNotNone(r_idx)
        self.assertIsNotNone(c_idx)
        assert r_idx is not None and c_idx is not None
        matrix.clear(r_idx, c_idx)
        self.assertEqual(matrix.has_conflict("room:R-ORPHAN", known_slot), [])

        # Strict guards on observer methods
        with self.assertRaises(TypeError):
            matrix.has_conflict(123, known_slot)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            matrix.has_conflict("   ", known_slot)
        with self.assertRaises(TypeError):
            matrix.has_conflict("room:R-ORPHAN", "MON-1")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            matrix.has_conflict(
                "room:R-ORPHAN",
                known_slot,
                exclude_entry_id=5,  # type: ignore[arg-type]
            )
        with self.assertRaises(TypeError):
            matrix.row_index(123)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            matrix.col_index(123)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            matrix.occupied_entries(123)  # type: ignore[arg-type]

    def test_has_conflict_strips_whitespace_padded_resource_key(self) -> None:
        """has_conflict normalizes leading/trailing whitespace on resource_key."""
        lab_mon = TimeSlot("LAB-MON", "Monday", "08:30", "11:25", is_lab_slot=True)
        probe_overlap = TimeSlot("P-1", "Monday", "09:30", "10:25")
        probe_safe = TimeSlot("P-2", "Tuesday", "09:30", "10:25")
        ds = ScheduleDataset()
        ds.add_time_slot(lab_mon)
        ds.add_classroom(Classroom("CL-IV", 50, RoomType.COMPUTER_LAB))
        ds.add_instructor(Instructor("TA", "Mr. Talha", ["LAB-MON"]))
        ds.add_section(StudentSection("BSSE-5A", "BS-SE 5A", 45))

        tt = Timetable(
            "TT-STRIP",
            entries=[
                TimetableEntry("E-1", "CSE-301L", "TA", "CL-IV", "BSSE-5A", "LAB-MON"),
            ],
        )
        matrix = SparseOccupancyMatrix.from_timetable(tt, ds)

        self.assertEqual(matrix.has_conflict("  room:CL-IV  ", probe_overlap), ["E-1"])
        self.assertEqual(matrix.has_conflict("\tinstructor:TA\n", probe_overlap), ["E-1"])
        self.assertEqual(matrix.has_conflict(" section:BSSE-5A ", probe_overlap), ["E-1"])
        self.assertEqual(
            matrix.has_conflict("  room:CL-IV  ", probe_overlap, exclude_entry_id="E-1"),
            [],
        )
        self.assertEqual(matrix.has_conflict("  room:CL-IV  ", probe_safe), [])
        self.assertEqual(matrix.has_conflict("  room:MISSING  ", probe_overlap), [])


class TestTimetableUndoRedoADT(unittest.TestCase):
    """Test TimetableCommand ABC and exception-safe dual-stack TimetableUndoRedo ADT."""

    def test_abstract_command_contract_and_description(self) -> None:
        """TimetableCommand cannot be instantiated directly; description validates str."""
        with self.assertRaises(TypeError):
            TimetableCommand()  # type: ignore[abstract]

        class _IncompleteCommand(TimetableCommand):
            def execute(self) -> None:
                return None

        with self.assertRaises(TypeError):
            _IncompleteCommand()  # type: ignore[abstract]

        default_cmd = _DefaultNameCommand()
        self.assertEqual(default_cmd.description, "_DefaultNameCommand")
        default_cmd.description = "Custom Rename"
        self.assertEqual(default_cmd.description, "Custom Rename")

        with self.assertRaises(TypeError):
            default_cmd.description = 123  # type: ignore[assignment]
        with self.assertRaises(TypeError):
            _RecordingCommand([], 123)  # type: ignore[arg-type]

    def test_empty_undo_redo_state_and_noops(self) -> None:
        """Fresh TimetableUndoRedo starts empty and returns False on undo/redo."""
        mgr = TimetableUndoRedo()
        self.assertFalse(mgr.can_undo)
        self.assertFalse(mgr.can_redo)
        self.assertEqual(mgr.undo_count, 0)
        self.assertEqual(mgr.redo_count, 0)
        self.assertIsNone(mgr.last_undo_description)
        self.assertIsNone(mgr.last_redo_description)
        self.assertFalse(mgr.undo())
        self.assertFalse(mgr.redo())
        self.assertIn("undo_count=0, redo_count=0", repr(mgr))

    def test_execute_type_guard(self) -> None:
        """execute() rejects non-TimetableCommand objects leaving stacks untouched."""
        mgr = TimetableUndoRedo()

        class _DuckCommand:
            def execute(self) -> str:
                return "duck"

            def undo(self) -> None:
                return None

        for invalid in (None, "cmd", 123, _DuckCommand()):
            with self.assertRaises(TypeError):
                mgr.execute(invalid)  # type: ignore[arg-type]
        self.assertEqual(mgr.undo_count, 0)
        self.assertEqual(mgr.redo_count, 0)

    def test_execute_undo_redo_lifo_and_clear_redo_on_new_edit(self) -> None:
        """Dual-stack LIFO ordering and redo-stack clearing on new execution."""
        log: list[str] = []
        mgr = TimetableUndoRedo()
        cmd_a = _RecordingCommand(log, "A", return_value=1)
        cmd_b = _RecordingCommand(log, "B", return_value=2)
        cmd_c = _RecordingCommand(log, "C", return_value=3)
        cmd_d = _RecordingCommand(log, "D", return_value=4)

        self.assertEqual(mgr.execute(cmd_a), 1)
        self.assertEqual(mgr.execute(cmd_b), 2)
        self.assertEqual(mgr.execute(cmd_c), 3)
        self.assertTrue(mgr.can_undo)
        self.assertFalse(mgr.can_redo)
        self.assertEqual(mgr.undo_count, 3)
        self.assertEqual(mgr.last_undo_description, "C")

        # Undo C then B
        self.assertTrue(mgr.undo())
        self.assertTrue(mgr.undo())
        self.assertEqual(mgr.undo_count, 1)
        self.assertEqual(mgr.redo_count, 2)
        self.assertEqual(mgr.last_undo_description, "A")
        self.assertEqual(mgr.last_redo_description, "B")

        # Redo B
        self.assertTrue(mgr.redo())
        self.assertEqual(mgr.undo_count, 2)
        self.assertEqual(mgr.redo_count, 1)
        self.assertEqual(mgr.last_redo_description, "C")

        # Execute D clears redo stack (C is discarded)
        self.assertEqual(mgr.execute(cmd_d), 4)
        self.assertFalse(mgr.can_redo)
        self.assertEqual(mgr.redo_count, 0)
        self.assertFalse(mgr.redo())
        self.assertEqual(mgr.undo_count, 3)

        # Undo all: D, B, A
        self.assertTrue(mgr.undo())
        self.assertTrue(mgr.undo())
        self.assertTrue(mgr.undo())
        self.assertFalse(mgr.undo())

        # Redo all: A, B, D
        self.assertTrue(mgr.redo())
        self.assertTrue(mgr.redo())
        self.assertTrue(mgr.redo())
        self.assertFalse(mgr.redo())

        self.assertEqual(
            log,
            [
                "do:A",
                "do:B",
                "do:C",
                "undo:C",
                "undo:B",
                "do:B",
                "do:D",
                "undo:D",
                "undo:B",
                "undo:A",
                "do:A",
                "do:B",
                "do:D",
            ],
        )

    def test_failed_execute_preserves_both_undo_and_redo_stacks(self) -> None:
        """If command.execute() raises, NEITHER undo NOR redo stack changes."""
        log: list[str] = []
        mgr = TimetableUndoRedo()
        cmd_a = _RecordingCommand(log, "A")
        cmd_b = _RecordingCommand(log, "B")
        failing = _RecordingCommand(log, "FAIL", fail_execute_on_call=1)

        mgr.execute(cmd_a)
        mgr.execute(cmd_b)
        self.assertTrue(mgr.undo())
        # State: undo=[A], redo=[B]
        self.assertEqual(mgr.undo_count, 1)
        self.assertEqual(mgr.redo_count, 1)

        with self.assertRaises(ConflictError):
            mgr.execute(failing)

        # Both stacks must remain 100% intact
        self.assertEqual(mgr.undo_count, 1)
        self.assertEqual(mgr.redo_count, 1)
        self.assertTrue(mgr.can_redo)
        self.assertEqual(mgr.last_undo_description, "A")
        self.assertEqual(mgr.last_redo_description, "B")

        # Subsequent redo still re-applies B cleanly
        self.assertTrue(mgr.redo())
        self.assertEqual(log[-1], "do:B")

    def test_failed_undo_and_failed_redo_preserve_stack_invariants(self) -> None:
        """Peek-before-pop guarantees failed undo() and failed redo() leave stacks unchanged."""
        log: list[str] = []
        mgr = TimetableUndoRedo()
        bad_undo = _RecordingCommand(log, "BAD_UNDO", fail_undo=True)
        mgr.execute(bad_undo)

        with self.assertRaises(RuntimeError):
            mgr.undo()
        self.assertEqual(mgr.undo_count, 1)
        self.assertEqual(mgr.redo_count, 0)
        self.assertEqual(mgr.last_undo_description, "BAD_UNDO")

        # Failed redo (2nd execute raises)
        mgr2 = TimetableUndoRedo()
        bad_redo = _RecordingCommand(log, "BAD_REDO", fail_execute_on_call=2)
        mgr2.execute(bad_redo)
        self.assertTrue(mgr2.undo())
        self.assertEqual(mgr2.undo_count, 0)
        self.assertEqual(mgr2.redo_count, 1)

        with self.assertRaises(ConflictError):
            mgr2.redo()
        self.assertEqual(mgr2.undo_count, 0)
        self.assertEqual(mgr2.redo_count, 1)
        self.assertEqual(mgr2.last_redo_description, "BAD_REDO")

    def test_clear_resets_both_stacks(self) -> None:
        """clear() empties both undo and redo stacks."""
        log: list[str] = []
        mgr = TimetableUndoRedo()
        mgr.execute(_RecordingCommand(log, "A"))
        mgr.execute(_RecordingCommand(log, "B"))
        mgr.undo()
        self.assertTrue(mgr.can_undo)
        self.assertTrue(mgr.can_redo)

        mgr.clear()
        self.assertFalse(mgr.can_undo)
        self.assertFalse(mgr.can_redo)
        self.assertEqual(mgr.undo_count, 0)
        self.assertEqual(mgr.redo_count, 0)

    def test_domain_timetable_move_command_integration(self) -> None:
        """Concrete TimetableCommand moves entries, undoes/redoes, and isolates errors."""
        entry = TimetableEntry("E-1", "CSE-301", "UW", "R-201", "BSSE-5A", "MON-1")
        timetable = Timetable("TT-FA26", entries=[entry])
        mgr = TimetableUndoRedo()

        valid_move = _MoveEntryCommand(timetable, "E-1", "TUE-1", "R-202")
        mgr.execute(valid_move)
        self.assertEqual(entry.slot_id, "TUE-1")
        self.assertEqual(entry.room_id, "R-202")

        rejected_move = _MoveEntryCommand(
            timetable,
            "E-1",
            "WED-1",
            "CL-I",
            reject_with_conflict=True,
        )
        with self.assertRaises(ConflictError):
            mgr.execute(rejected_move)
        self.assertEqual(entry.slot_id, "TUE-1")
        self.assertEqual(entry.room_id, "R-202")
        self.assertEqual(mgr.undo_count, 1)

        self.assertTrue(mgr.undo())
        self.assertEqual(entry.slot_id, "MON-1")
        self.assertEqual(entry.room_id, "R-201")

        self.assertTrue(mgr.redo())
        self.assertEqual(entry.slot_id, "TUE-1")
        self.assertEqual(entry.room_id, "R-202")


if __name__ == "__main__":
    unittest.main()
