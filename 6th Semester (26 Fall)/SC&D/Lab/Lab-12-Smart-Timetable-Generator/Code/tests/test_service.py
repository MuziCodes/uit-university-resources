"""Black-box acceptance and regression tests for ``src.core.service``.

Covers ``SchedulerService`` Facade, ``TimetableObserver``, concrete
``TimetableCommand`` classes, clone-and-validate rejection invariance across
``ConflictError``, ``AvailabilityError``, ``CapacityError``, ``RoomTypeError``,
and ``ReferentialIntegrityError`` (preserving ``APPROVED`` status and undo/redo
stacks 100% untouched), ``approve_timetable``, ``undo``/``redo``, chronological
``filter_entries``, and observer notification guarantees.
"""

from __future__ import annotations

import unittest

from src.core.service import (
    AddEntryCommand,
    EditEntryCommand,
    RemoveEntryCommand,
    ReplaceTimetableCommand,
    SchedulerService,
    TimetableObserver,
)
from src.core.validator import ConstraintValidator
from src.models import (
    AvailabilityError,
    CapacityError,
    Classroom,
    ConflictError,
    Course,
    EntityNotFoundError,
    Instructor,
    ReferentialIntegrityError,
    RoomType,
    RoomTypeError,
    ScheduleDataset,
    SchedulePolicy,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableCommand,
    TimetableEntry,
    TimetableStatus,
    TimetableUndoRedo,
    ValidationError,
    WEEKDAYS_ORDER,
)


class _RecordingObserver(TimetableObserver):
    """Test observer capturing ``(status, entry_count, event)`` notifications."""

    def __init__(self) -> None:
        self.events: list[tuple[TimetableStatus, int, str]] = []

    def on_timetable_changed(self, timetable: Timetable, event: str) -> None:
        self.events.append((timetable.status, len(timetable.entries), event))


def _build_service_dataset(*, strict_lecture_room_separation: bool = True) -> ScheduleDataset:
    """Create a rich dataset supporting generate, edit, add, remove, and error tests."""
    slots = {
        "MON_0830": TimeSlot("MON_0830", "Monday", "08:30", "09:25", is_lab_slot=False),
        "MON_0930": TimeSlot("MON_0930", "Monday", "09:30", "10:25", is_lab_slot=False),
        "TUE_0830": TimeSlot("TUE_0830", "Tuesday", "08:30", "09:25", is_lab_slot=False),
        "WED_0830": TimeSlot("WED_0830", "Wednesday", "08:30", "09:25", is_lab_slot=False),
        "THU_0830": TimeSlot("THU_0830", "Thursday", "08:30", "09:25", is_lab_slot=False),
        "FRI_0830": TimeSlot("FRI_0830", "Friday", "08:30", "09:25", is_lab_slot=False),
        "TUE_LAB_1330": TimeSlot(
            "TUE_LAB_1330", "Tuesday", "13:30", "16:25", is_lab_slot=True
        ),
        "SAT_0900": TimeSlot("SAT_0900", "Saturday", "09:00", "10:00", is_lab_slot=False),
    }
    regular_slots = [sid for sid in slots if sid != "SAT_0900"]
    instructors = {
        "I-1": Instructor("I-1", "Dr. Ayesha Khan", available_slot_ids=list(regular_slots)),
        "I-2": Instructor("I-2", "Engr. Bilal Ahmed", available_slot_ids=list(regular_slots)),
        "I-LIMITED": Instructor(
            "I-LIMITED",
            "Visiting Faculty",
            available_slot_ids=["MON_0830"],
        ),
    }
    classrooms = {
        "R-201": Classroom("R-201", capacity=50, room_type=RoomType.LECTURE),
        "R-SMALL": Classroom("R-SMALL", capacity=25, room_type=RoomType.LECTURE),
        "CL-I": Classroom("CL-I", capacity=72, room_type=RoomType.COMPUTER_LAB),
    }
    sections = {
        "SEC-A": StudentSection("SEC-A", "BSSE-5A", size=40),
        "SEC-B": StudentSection("SEC-B", "BSSE-5B", size=20),
    }
    courses = {
        "CSE-301": Course(
            "CSE-301",
            "Software Construction",
            instructor_id="I-1",
            section_id="SEC-A",
            weekly_sessions=2,
            requires_lab=False,
        ),
        "CSE-301L": Course(
            "CSE-301L",
            "Software Construction Lab",
            instructor_id="I-2",
            section_id="SEC-A",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        ),
        "CSC-101": Course(
            "CSC-101",
            "Programming Fundamentals",
            instructor_id="I-2",
            section_id="SEC-B",
            weekly_sessions=2,
            requires_lab=False,
        ),
    }
    return ScheduleDataset(
        courses=courses,
        instructors=instructors,
        classrooms=classrooms,
        sections=sections,
        time_slots=slots,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        policy=SchedulePolicy(
            strict_lecture_room_separation=strict_lecture_room_separation,
            avoid_friday_jummah=True,
        ),
    )


def _build_valid_timetable() -> Timetable:
    return Timetable(
        "TT-SRV",
        status=TimetableStatus.DRAFT,
        entries=[
            TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
            TimetableEntry("E-2", "CSC-101", "I-2", "R-SMALL", "SEC-B", "FRI_0830"),
            TimetableEntry("E-3", "CSE-301L", "I-2", "CL-I", "SEC-A", "TUE_LAB_1330"),
        ],
    )


class TestSchedulerServiceLifecycleAndGenerate(unittest.TestCase):
    """Verify Facade initialization, generation strategies, and approval gates."""

    def test_service_initial_attributes_and_commands_abc(self) -> None:
        ds = _build_service_dataset()
        tt = _build_valid_timetable()
        svc = SchedulerService(ds, tt)
        self.assertIs(svc.dataset, ds)
        self.assertIs(svc.timetable, tt)
        self.assertIsInstance(svc.validator, ConstraintValidator)
        self.assertIsInstance(svc.undo_redo, TimetableUndoRedo)
        self.assertIsInstance(svc.observers, list)

        # Concrete command classes inherit TimetableCommand
        self.assertTrue(issubclass(EditEntryCommand, TimetableCommand))
        self.assertTrue(issubclass(AddEntryCommand, TimetableCommand))
        self.assertTrue(issubclass(RemoveEntryCommand, TimetableCommand))
        self.assertTrue(issubclass(ReplaceTimetableCommand, TimetableCommand))

    def test_generate_strategies_and_undo_redo_with_observer(self) -> None:
        ds = _build_service_dataset()
        svc = SchedulerService(ds)
        obs = _RecordingObserver()
        svc.add_observer(obs)

        for strategy in ("csp", "greedy", "csp_opt", "sa"):
            res = svc.generate(strategy=strategy, seed=42)
            self.assertTrue(res.success, f"strategy={strategy} failed: {res.diagnostics}")
            self.assertTrue(svc.validator.is_valid(svc.timetable, ds))
            self.assertNotEqual(svc.timetable.status, TimetableStatus.APPROVED)

        # Also test optimize=True flag on csp and greedy
        res_opt = svc.generate(strategy="greedy", optimize=True, seed=7)
        self.assertTrue(res_opt.success)
        self.assertEqual(len(obs.events), 5)

        # Undo restores previous timetable; redo reapplies
        self.assertTrue(svc.undo())
        self.assertEqual(len(obs.events), 6)
        self.assertTrue(svc.redo())
        self.assertEqual(len(obs.events), 7)

    def test_generate_unsolvable_never_marks_approved_and_notifies(self) -> None:
        ds = _build_service_dataset()
        ds.remove_classroom("CL-I")
        svc = SchedulerService(ds)
        obs = _RecordingObserver()
        svc.add_observer(obs)

        res = svc.generate(strategy="csp", seed=1)
        self.assertFalse(res.success)
        self.assertEqual(svc.timetable.status, TimetableStatus.INVALID)
        self.assertEqual(len(obs.events), 1)

    def test_approve_timetable_valid_vs_invalid(self) -> None:
        ds = _build_service_dataset()
        valid_tt = _build_valid_timetable()
        svc = SchedulerService(ds, valid_tt)
        obs = _RecordingObserver()
        svc.add_observer(obs)

        approved = svc.approve_timetable()
        self.assertEqual(approved.status, TimetableStatus.APPROVED)
        self.assertEqual(svc.timetable.status, TimetableStatus.APPROVED)
        self.assertEqual(len(obs.events), 1)

        # Conflicted timetable cannot be approved
        bad_tt = Timetable(
            "TT-BAD",
            status=TimetableStatus.DRAFT,
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSC-101", "I-1", "R-SMALL", "SEC-B", "MON_0830"),
            ],
        )
        bad_svc = SchedulerService(ds, bad_tt)
        bad_obs = _RecordingObserver()
        bad_svc.add_observer(bad_obs)
        with self.assertRaises(ValidationError) as ctx:
            bad_svc.approve_timetable()
        self.assertTrue(len(ctx.exception.conflicts) >= 1)
        self.assertNotEqual(bad_svc.timetable.status, TimetableStatus.APPROVED)
        self.assertEqual(bad_obs.events, [])


class TestSchedulerServiceEditAddRemoveAndRejectionInvariance(unittest.TestCase):
    """Verify clone-and-validate rejection invariance across all ValidationError subclasses."""

    def setUp(self) -> None:
        self.ds = _build_service_dataset(strict_lecture_room_separation=True)
        self.svc = SchedulerService(self.ds, _build_valid_timetable())
        self.svc.approve_timetable()
        self.obs = _RecordingObserver()
        self.svc.add_observer(self.obs)

    def _assert_untouched(self, snap: dict[str, object], undo_c: int, redo_c: int) -> None:
        self.assertEqual(self.svc.timetable.to_dict(), snap)
        self.assertEqual(self.svc.timetable.status, TimetableStatus.APPROVED)
        self.assertEqual(self.svc.undo_redo.undo_count, undo_c)
        self.assertEqual(self.svc.undo_redo.redo_count, redo_c)
        self.assertEqual(self.obs.events, [])

    def test_edit_entry_rejects_conflict_error_leaving_approved_state_untouched(self) -> None:
        snap = self.svc.timetable.to_dict()
        undo_c = self.svc.undo_redo.undo_count
        redo_c = self.svc.undo_redo.redo_count

        # Move E-1 to FRI_0830 in R-SMALL? Use R-201? Wait: E-2 is I-2, SEC-B, R-SMALL at FRI_0830.
        # Moving E-2's instructor to I-1 and slot to MON_0830 triggers C-01 ConflictError.
        with self.assertRaises(ConflictError) as ctx:
            self.svc.edit_entry("E-2", new_slot_id="MON_0830", new_instructor_id="I-1")
        self.assertTrue(len(ctx.exception.conflicts) >= 1)
        self._assert_untouched(snap, undo_c, redo_c)

    def test_edit_entry_rejects_availability_error_leaving_approved_state_untouched(self) -> None:
        snap = self.svc.timetable.to_dict()
        undo_c = self.svc.undo_redo.undo_count
        redo_c = self.svc.undo_redo.redo_count

        # Reassign E-2 (at FRI_0830) to I-LIMITED (only available at MON_0830) -> AvailabilityError.
        with self.assertRaises(AvailabilityError) as ctx:
            self.svc.edit_entry("E-2", new_instructor_id="I-LIMITED")
        self.assertTrue(len(ctx.exception.conflicts) >= 1)
        self._assert_untouched(snap, undo_c, redo_c)

    def test_edit_entry_rejects_capacity_error_leaving_approved_state_untouched(self) -> None:
        snap = self.svc.timetable.to_dict()
        undo_c = self.svc.undo_redo.undo_count
        redo_c = self.svc.undo_redo.redo_count

        # Move E-1 (SEC-A size 40) to R-SMALL (capacity 25) -> CapacityError (C-05).
        with self.assertRaises(CapacityError) as ctx:
            self.svc.edit_entry("E-1", new_room_id="R-SMALL")
        self.assertTrue(len(ctx.exception.conflicts) >= 1)
        self._assert_untouched(snap, undo_c, redo_c)

    def test_edit_entry_rejects_room_type_error_leaving_approved_state_untouched(self) -> None:
        snap = self.svc.timetable.to_dict()
        undo_c = self.svc.undo_redo.undo_count
        redo_c = self.svc.undo_redo.redo_count

        # Move E-1 (lecture CSE-301) into CL-I (computer lab) with strict separation.
        with self.assertRaises(RoomTypeError) as ctx:
            self.svc.edit_entry("E-1", new_room_id="CL-I")
        self.assertTrue(len(ctx.exception.conflicts) >= 1)
        self._assert_untouched(snap, undo_c, redo_c)

    def test_edit_entry_rejects_referential_integrity_error_untouched(self) -> None:
        snap = self.svc.timetable.to_dict()
        undo_c = self.svc.undo_redo.undo_count
        redo_c = self.svc.undo_redo.redo_count

        # Missing room ID OR off-working-day slot SAT_0900 -> ReferentialIntegrityError.
        with self.assertRaises(ReferentialIntegrityError):
            self.svc.edit_entry("E-1", new_room_id="ROOM-DOES-NOT-EXIST")
        self._assert_untouched(snap, undo_c, redo_c)

        with self.assertRaises(ReferentialIntegrityError):
            self.svc.edit_entry("E-1", new_slot_id="SAT_0900")
        self._assert_untouched(snap, undo_c, redo_c)

    def test_add_entry_rejection_invariance_across_errors(self) -> None:
        snap = self.svc.timetable.to_dict()
        undo_c = self.svc.undo_redo.undo_count
        redo_c = self.svc.undo_redo.redo_count

        # Duplicate entry_id -> ValidationError
        with self.assertRaises(ValidationError):
            self.svc.add_entry(
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "WED_0830")
            )
        self._assert_untouched(snap, undo_c, redo_c)

        # C-02 room overlap -> ConflictError
        with self.assertRaises(ConflictError):
            self.svc.add_entry(
                TimetableEntry("E-NEW", "CSC-101", "I-2", "R-201", "SEC-B", "MON_0830")
            )
        self._assert_untouched(snap, undo_c, redo_c)

        # C-05 capacity -> CapacityError
        with self.assertRaises(CapacityError):
            self.svc.add_entry(
                TimetableEntry("E-NEW", "CSE-301", "I-1", "R-SMALL", "SEC-A", "WED_0830")
            )
        self._assert_untouched(snap, undo_c, redo_c)

    def test_missing_entry_id_raises_entity_not_found_without_notification(self) -> None:
        snap = self.svc.timetable.to_dict()
        with self.assertRaises(EntityNotFoundError):
            self.svc.edit_entry("NO-SUCH-ENTRY", new_slot_id="WED_0830")
        with self.assertRaises(EntityNotFoundError):
            self.svc.remove_entry("NO-SUCH-ENTRY")
        self.assertEqual(self.svc.timetable.to_dict(), snap)
        self.assertEqual(self.obs.events, [])

    def test_valid_edit_add_remove_and_undo_redo_notifications(self) -> None:
        # 1. Valid edit
        edited = self.svc.edit_entry("E-1", new_slot_id="WED_0830")
        self.assertEqual(edited.slot_id, "WED_0830")
        self.assertEqual(len(self.obs.events), 1)

        # 2. Valid add
        added = self.svc.add_entry(
            TimetableEntry("E-4", "CSE-301", "I-1", "R-201", "SEC-A", "THU_0830")
        )
        self.assertEqual(added.entry_id, "E-4")
        self.assertIsNotNone(self.svc.timetable.get_entry("E-4"))
        self.assertEqual(len(self.obs.events), 2)

        # 3. Valid remove
        removed = self.svc.remove_entry("E-4")
        self.assertEqual(removed.entry_id, "E-4")
        self.assertIsNone(self.svc.timetable.get_entry("E-4"))
        self.assertEqual(len(self.obs.events), 3)

        # 4. Undo remove, undo add, undo edit (restoring APPROVED status & MON_0830)
        self.assertTrue(self.svc.undo())
        self.assertIsNotNone(self.svc.timetable.get_entry("E-4"))
        self.assertTrue(self.svc.undo())
        self.assertIsNone(self.svc.timetable.get_entry("E-4"))
        self.assertTrue(self.svc.undo())
        restored = self.svc.timetable.get_entry("E-1")
        self.assertIsNotNone(restored)
        if restored is not None:
            self.assertEqual(restored.slot_id, "MON_0830")
        self.assertEqual(self.svc.timetable.status, TimetableStatus.APPROVED)
        self.assertEqual(len(self.obs.events), 6)

        # Empty undo returns False without notifying
        self.assertFalse(self.svc.undo())
        self.assertEqual(len(self.obs.events), 6)

        # Redo applies edit again & notifies
        self.assertTrue(self.svc.redo())
        reapplied = self.svc.timetable.get_entry("E-1")
        self.assertIsNotNone(reapplied)
        if reapplied is not None:
            self.assertEqual(reapplied.slot_id, "WED_0830")
        self.assertEqual(len(self.obs.events), 7)

        # Remove observer stops future notifications
        self.svc.remove_observer(self.obs)
        self.assertTrue(self.svc.redo())
        self.assertEqual(len(self.obs.events), 7)


class TestSchedulerServiceFilterEntries(unittest.TestCase):
    """Verify chronological sorting and AND intersection in ``filter_entries``."""

    def setUp(self) -> None:
        self.ds = _build_service_dataset()
        # Deliberately unsorted order: Friday -> Tuesday -> Monday 09:30 -> Monday 08:30
        self.tt = Timetable(
            "TT-FILTER",
            entries=[
                TimetableEntry("E-FRI", "CSC-101", "I-2", "R-SMALL", "SEC-B", "FRI_0830"),
                TimetableEntry("E-TUE", "CSE-301L", "I-2", "CL-I", "SEC-A", "TUE_LAB_1330"),
                TimetableEntry("E-MON2", "CSC-101", "I-2", "R-SMALL", "SEC-B", "MON_0930"),
                TimetableEntry("E-MON1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
            ],
        )
        self.svc = SchedulerService(self.ds, self.tt)

    def test_chronological_weekday_and_time_order(self) -> None:
        all_entries = self.svc.filter_entries()
        self.assertEqual(
            [e.entry_id for e in all_entries],
            ["E-MON1", "E-MON2", "E-TUE", "E-FRI"],
        )
        # Confirm chronological weekday order (never alphabetical Fri -> Mon -> Tue)
        days = [self.ds.time_slots[e.slot_id].day for e in all_entries]
        indices = [WEEKDAYS_ORDER.index(d) for d in days]
        self.assertEqual(indices, sorted(indices))

    def test_single_and_multi_filter_intersection(self) -> None:
        sec_a = self.svc.filter_entries(section_id="SEC-A")
        self.assertEqual([e.entry_id for e in sec_a], ["E-MON1", "E-TUE"])

        i2_mon = self.svc.filter_entries(instructor_id="I-2", day="Monday")
        self.assertEqual([e.entry_id for e in i2_mon], ["E-MON2"])

        room_cli_tue = self.svc.filter_entries(room_id="CL-I", day="Tuesday")
        self.assertEqual([e.entry_id for e in room_cli_tue], ["E-TUE"])

        no_match = self.svc.filter_entries(section_id="SEC-A", day="Friday")
        self.assertEqual(no_match, [])


if __name__ == "__main__":
    unittest.main()
