"""Black-box acceptance and regression tests for ``src.core.validator``.

Covers all hard constraints (C-01..C-06, C-REF, C-DUP), placeholder faculty
warning toggle (C-W-PLACEHOLDER), exact 24-hour partial interval overlaps vs
touching boundaries, ``strict_lecture_room_separation``, candidate validation
with ``exclude_entry_id``, pure functional ``score_soft_constraints``, and
``ConstraintRule`` extensibility.
"""

from __future__ import annotations

import unittest

from src.core.validator import ConstraintRule, ConstraintValidator
from src.models import (
    CONSTRAINT_DUPLICATE_ENTRY,
    CONSTRAINT_INSTRUCTOR_AVAILABILITY,
    CONSTRAINT_INSTRUCTOR_OVERLAP,
    CONSTRAINT_PLACEHOLDER_WARNING,
    CONSTRAINT_REFERENTIAL_INTEGRITY,
    CONSTRAINT_ROOM_CAPACITY,
    CONSTRAINT_ROOM_OVERLAP,
    CONSTRAINT_ROOM_TYPE,
    CONSTRAINT_SECTION_OVERLAP,
    Classroom,
    Conflict,
    ConflictSeverity,
    Course,
    Instructor,
    RoomType,
    ScheduleDataset,
    SchedulePolicy,
    SoftMetrics,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)


def _build_base_dataset(
    *,
    strict_lecture_room_separation: bool = False,
    avoid_friday_jummah: bool = True,
    treat_placeholder_faculty_as_warning: bool = True,
) -> ScheduleDataset:
    """Create a clean, conflict-free baseline dataset for validator tests."""
    slots = {
        "MON_0830": TimeSlot("MON_0830", "Monday", "08:30", "09:25", is_lab_slot=False),
        "MON_0930": TimeSlot("MON_0930", "Monday", "09:30", "10:25", is_lab_slot=False),
        "MON_1030": TimeSlot("MON_1030", "Monday", "10:30", "11:25", is_lab_slot=False),
        "MON_1130": TimeSlot("MON_1130", "Monday", "11:30", "12:25", is_lab_slot=False),
        "MON_LAB_0830": TimeSlot(
            "MON_LAB_0830", "Monday", "08:30", "11:25", is_lab_slot=True
        ),
        "TUE_0900": TimeSlot("TUE_0900", "Tuesday", "09:00", "10:00", is_lab_slot=False),
        "TUE_1000": TimeSlot("TUE_1000", "Tuesday", "10:00", "11:00", is_lab_slot=False),
        "TUE_1030": TimeSlot("TUE_1030", "Tuesday", "10:30", "11:30", is_lab_slot=False),
        "FRI_1230": TimeSlot("FRI_1230", "Friday", "12:30", "13:25", is_lab_slot=False),
        "FRI_1430": TimeSlot("FRI_1430", "Friday", "14:30", "15:25", is_lab_slot=False),
    }
    all_slot_ids = list(slots.keys())
    instructors = {
        "I-1": Instructor(
            "I-1",
            "Dr. Ayesha Khan",
            available_slot_ids=list(all_slot_ids),
            initials="AK",
            preferred_slot_ids=["MON_0830", "TUE_0900"],
        ),
        "I-2": Instructor(
            "I-2",
            "Engr. Bilal Ahmed",
            available_slot_ids=list(all_slot_ids),
            initials="BA",
            preferred_slot_ids=["MON_0930"],
        ),
        "I-DT": Instructor(
            "I-DT",
            "Dummy Test",
            available_slot_ids=list(all_slot_ids),
            initials="DT",
            is_placeholder=True,
        ),
    }
    classrooms = {
        "R-201": Classroom("R-201", capacity=50, room_type=RoomType.LECTURE, name="Room 201"),
        "R-202": Classroom("R-202", capacity=30, room_type=RoomType.LECTURE, name="Room 202"),
        "CL-I": Classroom(
            "CL-I", capacity=72, room_type=RoomType.COMPUTER_LAB, name="Computing Lab 1"
        ),
        "EL-I": Classroom(
            "EL-I", capacity=30, room_type=RoomType.HARDWARE_LAB, name="Electronics Lab 1"
        ),
        "AUDI": Classroom("AUDI", capacity=200, room_type=RoomType.AUDITORIUM, name="Audi"),
    }
    sections = {
        "SEC-A": StudentSection("SEC-A", "BSSE-5A", size=45),
        "SEC-B": StudentSection("SEC-B", "BSSE-5B", size=28),
        "SEC-BIG": StudentSection("SEC-BIG", "BSCS-1A", size=75),
    }
    courses = {
        "CSE-301": Course(
            "CSE-301",
            "Software Construction",
            instructor_id="I-1",
            section_id="SEC-A",
            weekly_sessions=2,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
        "CSE-301L": Course(
            "CSE-301L",
            "Software Construction Lab",
            instructor_id="I-2",
            section_id="SEC-B",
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
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
        "CSE-PH": Course(
            "CSE-PH",
            "Placeholder Elective",
            instructor_id="I-DT",
            section_id="SEC-B",
            weekly_sessions=1,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
    }
    policy = SchedulePolicy(
        strict_lecture_room_separation=strict_lecture_room_separation,
        avoid_friday_jummah=avoid_friday_jummah,
        treat_placeholder_faculty_as_warning=treat_placeholder_faculty_as_warning,
    )
    return ScheduleDataset(
        courses=courses,
        instructors=instructors,
        classrooms=classrooms,
        sections=sections,
        time_slots=slots,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        policy=policy,
    )


class _SampleCustomRule(ConstraintRule):
    """Minimal concrete ConstraintRule verifying pluggable ABC contract."""

    rule_id = "C-CUSTOM-TEST"

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _ = dataset
        return [
            Conflict(
                constraint_id=self.rule_id,
                message=f"Custom rule inspected {len(timetable.entries)} entries",
                severity=ConflictSeverity.WARNING,
            )
        ]


class TestConstraintValidatorHardConstraints(unittest.TestCase):
    """Verify deterministic validation for C-01..C-06, C-REF, C-DUP, and C-W-PLACEHOLDER."""

    def setUp(self) -> None:
        self.validator = ConstraintValidator()
        self.dataset = _build_base_dataset()

    def test_valid_timetable_has_zero_conflicts(self) -> None:
        tt = Timetable(
            "TT-VALID",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSE-301L", "I-2", "CL-I", "SEC-B", "MON_LAB_0830"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, self.dataset)
        self.assertEqual(conflicts, [])
        self.assertTrue(self.validator.is_valid(tt, self.dataset))

    def test_c01_instructor_overlap_detected(self) -> None:
        tt = Timetable(
            "TT-C01",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSC-101", "I-1", "R-202", "SEC-B", "MON_0830"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, self.dataset)
        ids = {c.constraint_id for c in conflicts}
        self.assertIn(CONSTRAINT_INSTRUCTOR_OVERLAP, ids)
        self.assertFalse(self.validator.is_valid(tt, self.dataset))

    def test_c02_room_overlap_detected(self) -> None:
        tt = Timetable(
            "TT-C02",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSC-101", "I-2", "R-201", "SEC-B", "MON_0830"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, self.dataset)
        ids = {c.constraint_id for c in conflicts}
        self.assertIn(CONSTRAINT_ROOM_OVERLAP, ids)
        self.assertFalse(self.validator.is_valid(tt, self.dataset))

    def test_c03_section_overlap_detected(self) -> None:
        tt = Timetable(
            "TT-C03",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSC-101", "I-2", "AUDI", "SEC-A", "MON_0830"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, self.dataset)
        ids = {c.constraint_id for c in conflicts}
        self.assertIn(CONSTRAINT_SECTION_OVERLAP, ids)
        self.assertFalse(self.validator.is_valid(tt, self.dataset))

    def test_c04_instructor_availability_including_empty_list(self) -> None:
        ds = _build_base_dataset()
        ds.instructors["I-1"].available_slot_ids = ["MON_0930"]
        ds.instructors["I-2"].available_slot_ids = []
        tt = Timetable(
            "TT-C04",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSC-101", "I-2", "R-202", "SEC-B", "MON_1030"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, ds)
        c04 = [c for c in conflicts if c.constraint_id == CONSTRAINT_INSTRUCTOR_AVAILABILITY]
        self.assertEqual(len(c04), 2)
        self.assertFalse(self.validator.is_valid(tt, ds))

    def test_c05_room_capacity_insufficient_and_exact_boundary(self) -> None:
        # SEC-A has size 45; R-202 has capacity 30 -> C-05.
        bad_tt = Timetable(
            "TT-C05",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-202", "SEC-A", "MON_0830"),
            ],
        )
        conflicts = self.validator.validate_timetable(bad_tt, self.dataset)
        self.assertEqual([c.constraint_id for c in conflicts], [CONSTRAINT_ROOM_CAPACITY])
        self.assertFalse(self.validator.is_valid(bad_tt, self.dataset))

        # Exact capacity boundary: capacity == size must pass.
        ds = _build_base_dataset()
        ds.classrooms["R-EXACT"] = Classroom("R-EXACT", capacity=45, room_type=RoomType.LECTURE)
        exact_tt = Timetable(
            "TT-EXACT",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-EXACT", "SEC-A", "MON_0830"),
            ],
        )
        self.assertEqual(self.validator.validate_timetable(exact_tt, ds), [])

    def test_c06_room_type_lab_and_strict_lecture_separation_toggle(self) -> None:
        # Lab course in lecture room or auditorium is always C-06.
        for bad_room in ("R-202", "AUDI"):
            tt = Timetable(
                "TT-C06-LAB",
                entries=[
                    TimetableEntry("E-1", "CSE-301L", "I-2", bad_room, "SEC-B", "MON_LAB_0830"),
                ],
            )
            conflicts = self.validator.validate_timetable(tt, self.dataset)
            self.assertIn(CONSTRAINT_ROOM_TYPE, {c.constraint_id for c in conflicts})
            self.assertFalse(self.validator.is_valid(tt, self.dataset))

        # Lab course in hardware lab is valid.
        hw_tt = Timetable(
            "TT-HW",
            entries=[
                TimetableEntry("E-1", "CSE-301L", "I-2", "EL-I", "SEC-B", "MON_LAB_0830"),
            ],
        )
        self.assertEqual(self.validator.validate_timetable(hw_tt, self.dataset), [])

        # Lecture course in computer lab: allowed when strict_lecture_room_separation=False.
        lec_in_lab = Timetable(
            "TT-LEC-LAB",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "CL-I", "SEC-A", "MON_0830"),
            ],
        )
        ds_relaxed = _build_base_dataset(strict_lecture_room_separation=False)
        self.assertTrue(self.validator.is_valid(lec_in_lab, ds_relaxed))

        # Rejected with C-06 when strict_lecture_room_separation=True.
        ds_strict = _build_base_dataset(strict_lecture_room_separation=True)
        conflicts = self.validator.validate_timetable(lec_in_lab, ds_strict)
        self.assertIn(CONSTRAINT_ROOM_TYPE, {c.constraint_id for c in conflicts})
        self.assertFalse(self.validator.is_valid(lec_in_lab, ds_strict))

    def test_c_ref_missing_entities_and_off_working_day_slot(self) -> None:
        ds = _build_base_dataset()
        ds.time_slots["SAT_0900"] = TimeSlot("SAT_0900", "Saturday", "09:00", "10:00")
        tt = Timetable(
            "TT-CREF",
            entries=[
                TimetableEntry("E-MISS-ALL", "NO-CRS", "NO-INST", "NO-ROOM", "NO-SEC", "NO-SLOT"),
                TimetableEntry("E-SAT", "CSE-301", "I-1", "R-201", "SEC-A", "SAT_0900"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, ds)
        c_ref = [c for c in conflicts if c.constraint_id == CONSTRAINT_REFERENTIAL_INTEGRITY]
        # 5 missing entities on E-MISS-ALL + 1 off-working-day slot on E-SAT
        self.assertGreaterEqual(len(c_ref), 6)
        self.assertFalse(self.validator.is_valid(tt, ds))

    def test_c_dup_duplicate_entry_id_detected(self) -> None:
        tt = Timetable(
            "TT-CDUP",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-1", "CSC-101", "I-2", "R-202", "SEC-B", "MON_0930"),
            ],
        )
        conflicts = self.validator.validate_timetable(tt, self.dataset)
        self.assertIn(CONSTRAINT_DUPLICATE_ENTRY, {c.constraint_id for c in conflicts})
        self.assertFalse(self.validator.is_valid(tt, self.dataset))

    def test_placeholder_faculty_toggle_warning_vs_error(self) -> None:
        tt = Timetable(
            "TT-PH",
            entries=[
                TimetableEntry("E-1", "CSE-PH", "I-DT", "R-202", "SEC-B", "MON_0830"),
                TimetableEntry("E-2", "CSE-PH", "I-DT", "AUDI", "SEC-A", "MON_0830"),
            ],
        )
        ds_warn = _build_base_dataset(treat_placeholder_faculty_as_warning=True)
        warn_conflicts = self.validator.validate_timetable(tt, ds_warn)
        ph_warnings = [
            c for c in warn_conflicts if c.constraint_id == CONSTRAINT_PLACEHOLDER_WARNING
        ]
        self.assertEqual(len(ph_warnings), 1)
        self.assertTrue(ph_warnings[0].is_warning)
        self.assertNotIn(
            CONSTRAINT_INSTRUCTOR_OVERLAP,
            {c.constraint_id for c in warn_conflicts},
        )
        self.assertTrue(self.validator.is_valid(tt, ds_warn))

        ds_strict = _build_base_dataset(treat_placeholder_faculty_as_warning=False)
        err_conflicts = self.validator.validate_timetable(tt, ds_strict)
        self.assertIn(CONSTRAINT_INSTRUCTOR_OVERLAP, {c.constraint_id for c in err_conflicts})
        self.assertFalse(self.validator.is_valid(tt, ds_strict))

    def test_partial_24hr_overlaps_and_touching_boundaries(self) -> None:
        # 55-min lecture 09:30-10:25 overlaps 175-min lab 08:30-11:25 on Monday.
        partial_tt = Timetable(
            "TT-PARTIAL",
            entries=[
                TimetableEntry("E-LAB", "CSE-301L", "I-2", "CL-I", "SEC-B", "MON_LAB_0830"),
                TimetableEntry("E-LEC", "CSE-301", "I-2", "R-201", "SEC-A", "MON_0930"),
            ],
        )
        conflicts = self.validator.validate_timetable(partial_tt, self.dataset)
        self.assertIn(CONSTRAINT_INSTRUCTOR_OVERLAP, {c.constraint_id for c in conflicts})

        # Partial overlap 09:00-10:00 vs 10:00-11:00 (touching boundary -> NO overlap)
        # and 08:30-09:25 vs 09:30-10:25 (5-min UIT gap -> NO overlap)
        touching_tt = Timetable(
            "TT-TOUCH",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "TUE_0900"),
                TimetableEntry("E-2", "CSE-301", "I-1", "R-201", "SEC-A", "TUE_1000"),
                TimetableEntry("E-3", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-4", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0930"),
            ],
        )
        self.assertEqual(self.validator.validate_timetable(touching_tt, self.dataset), [])

        # Partial overlap 10:00-11:00 vs 10:30-11:30 on Tuesday -> overlap.
        tue_partial = Timetable(
            "TT-TUE-PARTIAL",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "TUE_1000"),
                TimetableEntry("E-2", "CSC-101", "I-1", "R-202", "SEC-B", "TUE_1030"),
            ],
        )
        self.assertIn(
            CONSTRAINT_INSTRUCTOR_OVERLAP,
            {c.constraint_id for c in self.validator.validate_timetable(tue_partial, self.dataset)},
        )

    def test_non_short_circuiting_reports_multiple_constraints_in_single_pass(self) -> None:
        ds = _build_base_dataset(strict_lecture_room_separation=True)
        ds.instructors["I-1"].available_slot_ids = ["MON_0930"]
        tt = Timetable(
            "TT-MULTI",
            entries=[
                # Triggers C-04 (I-1 not avail at MON_0830), C-05 (R-202 cap 30 < SEC-A 45),
                # C-06 (lab course in lecture room R-202)
                TimetableEntry("E-1", "CSE-301L", "I-1", "R-202", "SEC-A", "MON_0830"),
                # Duplicate ID + overlaps E-1 on I-1, R-202, SEC-A -> C-DUP, C-01, C-02, C-03
                TimetableEntry("E-1", "CSE-301", "I-1", "R-202", "SEC-A", "MON_LAB_0830"),
            ],
        )
        ids = {c.constraint_id for c in self.validator.validate_timetable(tt, ds)}
        for expected in (
            CONSTRAINT_DUPLICATE_ENTRY,
            CONSTRAINT_INSTRUCTOR_OVERLAP,
            CONSTRAINT_ROOM_OVERLAP,
            CONSTRAINT_SECTION_OVERLAP,
            CONSTRAINT_INSTRUCTOR_AVAILABILITY,
            CONSTRAINT_ROOM_CAPACITY,
            CONSTRAINT_ROOM_TYPE,
        ):
            self.assertIn(expected, ids)

    def test_validate_candidate_entry_with_exclude_entry_id(self) -> None:
        tt = Timetable(
            "TT-CAND",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSC-101", "I-2", "R-202", "SEC-B", "MON_0930"),
            ],
        )
        # Moving E-1 from MON_0830 to MON_LAB_0830 overlaps MON_0830 unless E-1 is excluded.
        candidate_self_overlap = TimetableEntry(
            "E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_LAB_0830"
        )
        without_exclude = self.validator.validate_candidate_entry(
            candidate_self_overlap, tt, self.dataset
        )
        self.assertTrue(len(without_exclude) >= 1)

        with_exclude = self.validator.validate_candidate_entry(
            candidate_self_overlap, tt, self.dataset, exclude_entry_id="E-1"
        )
        self.assertEqual(with_exclude, [])

        # Moving E-1 to MON_0930 with R-202 still collides with E-2 (C-02) even with exclude.
        collide_e2 = TimetableEntry("E-1", "CSE-301", "I-1", "R-202", "SEC-A", "MON_0930")
        c_ids = {
            c.constraint_id
            for c in self.validator.validate_candidate_entry(
                collide_e2, tt, self.dataset, exclude_entry_id="E-1"
            )
        }
        self.assertIn(CONSTRAINT_ROOM_OVERLAP, c_ids)
        self.assertIn(CONSTRAINT_ROOM_CAPACITY, c_ids)

    def test_constraint_rule_abc_subclasses_callable(self) -> None:
        rule = _SampleCustomRule()
        self.assertIsInstance(rule, ConstraintRule)
        tt = Timetable("TT-RULE")
        out = rule.check(tt, self.dataset)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].constraint_id, "C-CUSTOM-TEST")


class TestSoftConstraintScoring(unittest.TestCase):
    """Verify pure functional ``score_soft_constraints`` metrics and immutability."""

    def setUp(self) -> None:
        self.validator = ConstraintValidator()

    def test_empty_timetable_metrics(self) -> None:
        ds = _build_base_dataset()
        tt = Timetable("TT-EMPTY")
        metrics = self.validator.score_soft_constraints(tt, ds)
        self.assertIsInstance(metrics, SoftMetrics)
        self.assertEqual(metrics.student_gap_minutes, 0)
        self.assertEqual(metrics.instructor_gap_minutes, 0)
        self.assertEqual(metrics.jummah_violations, 0)
        self.assertEqual(metrics.preference_matches, 0)
        self.assertEqual(metrics.max_consecutive_hours, 0)
        self.assertEqual(metrics.room_utilization_ratio, 0.0)

    def test_gaps_jummah_preferences_consecutive_utilization_and_immutability(self) -> None:
        ds = _build_base_dataset(avoid_friday_jummah=True)
        # SEC-A / I-1 on Monday: MON_0830 (08:30-09:25) + MON_1130 (11:30-12:25) -> 125 min gap
        # Plus FRI_1230 (12:30-13:25) -> 1 Jummah violation
        # I-1 prefers MON_0830 (1 preference match)
        # SEC-B / I-2 on Monday: MON_0930 (09:30-10:25) + MON_1030 (10:30-11:25) -> 5 min gap,
        # 2 consecutive classes (max_consecutive_hours >= 1), I-2 prefers MON_0930 (1 match)
        tt = Timetable(
            "TT-SOFT",
            status=TimetableStatus.DRAFT,
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "CSE-301", "I-1", "R-201", "SEC-A", "MON_1130"),
                TimetableEntry("E-3", "CSE-301", "I-1", "R-201", "SEC-A", "FRI_1230"),
                TimetableEntry("E-4", "CSC-101", "I-2", "R-202", "SEC-B", "MON_0930"),
                TimetableEntry("E-5", "CSC-101", "I-2", "R-202", "SEC-B", "MON_1030"),
            ],
        )
        snapshot = tt.to_dict()

        metrics = self.validator.score_soft_constraints(tt, ds)
        # Immutability check
        self.assertEqual(tt.to_dict(), snapshot)

        # Gaps: I-1 / SEC-A have 09:25 -> 11:30 = 125 mins; I-2 / SEC-B have 10:25 -> 10:30 = 5 mins
        self.assertEqual(metrics.student_gap_minutes, 130)
        self.assertEqual(metrics.instructor_gap_minutes, 130)
        self.assertEqual(metrics.jummah_violations, 1)
        self.assertEqual(metrics.preference_matches, 2)
        self.assertGreaterEqual(metrics.max_consecutive_hours, 2)

        expected_util = 5 / (len(ds.classrooms) * len(ds.time_slots))
        self.assertAlmostEqual(metrics.room_utilization_ratio, expected_util, places=6)
        self.assertGreaterEqual(metrics.room_utilization_ratio, 0.0)
        self.assertLessEqual(metrics.room_utilization_ratio, 1.0)

        # Disabling avoid_friday_jummah removes the Jummah penalty & violation count.
        ds_no_jummah = _build_base_dataset(avoid_friday_jummah=False)
        metrics_no_jummah = self.validator.score_soft_constraints(tt, ds_no_jummah)
        self.assertEqual(metrics_no_jummah.jummah_violations, 0)
        self.assertGreater(metrics_no_jummah.total_score, metrics.total_score)


if __name__ == "__main__":
    unittest.main()
