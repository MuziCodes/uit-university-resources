"""Black-box acceptance and regression tests for ``src.core.scheduler``.

Covers ``CSPBacktrackingStrategy``, ``GreedyHeuristicStrategy``, and
``SimulatedAnnealingOptimizer``: deterministic seeded generation, lab/lecture
slot and room separation, day-spreading, dynamic elective swap & faculty
onboarding, Summer term exact ``weekly_sessions`` semantics, unsolvable
diagnostic invariants, SA monotonicity, clone isolation, and <= 1 / invalid
timetable handling.
"""

from __future__ import annotations

import unittest

from src.core.scheduler import (
    CSPBacktrackingStrategy,
    GenerationResult,
    GreedyHeuristicStrategy,
    SchedulingStrategy,
    SimulatedAnnealingOptimizer,
)
from src.core.validator import ConstraintValidator
from src.models import (
    Classroom,
    Course,
    Instructor,
    RoomType,
    ScheduleDataset,
    SchedulePolicy,
    SoftMetrics,
    StudentSection,
    TermType,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)


def _build_schedulable_dataset(
    *,
    strict_lecture_room_separation: bool = True,
    term_type: TermType = TermType.FALL,
) -> ScheduleDataset:
    """Create a multi-section, multi-day dataset with lecture and 3-hr lab courses."""
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    slots: dict[str, TimeSlot] = {}
    for day in days:
        prefix = day[:3].upper()
        slots[f"{prefix}_0830"] = TimeSlot(
            f"{prefix}_0830", day, "08:30", "09:25", is_lab_slot=False
        )
        slots[f"{prefix}_0930"] = TimeSlot(
            f"{prefix}_0930", day, "09:30", "10:25", is_lab_slot=False
        )
        slots[f"{prefix}_1030"] = TimeSlot(
            f"{prefix}_1030", day, "10:30", "11:25", is_lab_slot=False
        )
        slots[f"{prefix}_1130"] = TimeSlot(
            f"{prefix}_1130", day, "11:30", "12:25", is_lab_slot=False
        )
        if day != "Friday":
            slots[f"{prefix}_LAB_1330"] = TimeSlot(
                f"{prefix}_LAB_1330", day, "13:30", "16:25", is_lab_slot=True
            )
        else:
            slots["FRI_1230"] = TimeSlot(
                "FRI_1230", "Friday", "12:30", "13:25", is_lab_slot=False
            )
            slots["FRI_1430"] = TimeSlot(
                "FRI_1430", "Friday", "14:30", "15:25", is_lab_slot=False
            )

    all_slot_ids = list(slots.keys())
    instructors = {
        "I-1": Instructor(
            "I-1",
            "Dr. Ayesha Khan",
            available_slot_ids=list(all_slot_ids),
            preferred_slot_ids=["MON_0830", "TUE_0830", "WED_0830"],
        ),
        "I-2": Instructor(
            "I-2",
            "Engr. Bilal Ahmed",
            available_slot_ids=list(all_slot_ids),
            preferred_slot_ids=["MON_0930", "THU_0930"],
        ),
        "I-3": Instructor(
            "I-3",
            "Prof. Sana Tariq",
            available_slot_ids=list(all_slot_ids),
            preferred_slot_ids=["MON_LAB_1330", "TUE_LAB_1330"],
        ),
        "I-4": Instructor(
            "I-4",
            "Dr. Kamran Siddiqui",
            available_slot_ids=list(all_slot_ids),
        ),
    }
    classrooms = {
        "R-201": Classroom("R-201", capacity=55, room_type=RoomType.LECTURE),
        "R-202": Classroom("R-202", capacity=50, room_type=RoomType.LECTURE),
        "CL-I": Classroom("CL-I", capacity=72, room_type=RoomType.COMPUTER_LAB),
        "CL-II": Classroom("CL-II", capacity=50, room_type=RoomType.COMPUTER_LAB),
    }
    sections = {
        "SEC-A": StudentSection("SEC-A", "BSSE-5A", size=45),
        "SEC-B": StudentSection("SEC-B", "BSSE-5B", size=40),
    }
    courses = {
        "CSE-301": Course(
            "CSE-301",
            "Software Construction",
            instructor_id="I-1",
            section_id="SEC-A",
            weekly_sessions=3,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
        "CSE-301L": Course(
            "CSE-301L",
            "Software Construction Lab",
            instructor_id="I-3",
            section_id="SEC-A",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        ),
        "CSC-201": Course(
            "CSC-201",
            "Data Structures",
            instructor_id="I-2",
            section_id="SEC-A",
            weekly_sessions=3,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
        "CSC-201L": Course(
            "CSC-201L",
            "Data Structures Lab",
            instructor_id="I-3",
            section_id="SEC-B",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        ),
        "SEN-305": Course(
            "SEN-305",
            "Software Requirements",
            instructor_id="I-4",
            section_id="SEC-B",
            weekly_sessions=2,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
        "ELC-401": Course(
            "ELC-401",
            "Cloud Computing",
            instructor_id="I-1",
            section_id="SEC-B",
            weekly_sessions=2,
            requires_lab=False,
            theory_credits=3,
            lab_credits=0,
            session_duration_minutes=55,
        ),
    }
    return ScheduleDataset(
        courses=courses,
        instructors=instructors,
        classrooms=classrooms,
        sections=sections,
        time_slots=slots,
        working_days=days,
        policy=SchedulePolicy(
            strict_lecture_room_separation=strict_lecture_room_separation,
            avoid_friday_jummah=True,
            term_type=term_type,
        ),
    )


class TestCSPBacktrackingStrategy(unittest.TestCase):
    """Verify deterministic CSP backtracking solver behavior and invariants."""

    def setUp(self) -> None:
        self.validator = ConstraintValidator()
        self.csp = CSPBacktrackingStrategy()

    def test_implements_scheduling_strategy_abc(self) -> None:
        self.assertIsInstance(self.csp, SchedulingStrategy)
        self.assertTrue(bool(self.csp.name))

    def test_deterministic_seeded_generation_and_zero_conflicts(self) -> None:
        ds = _build_schedulable_dataset()
        res1 = self.csp.generate(ds, seed=42)
        res2 = self.csp.generate(ds, seed=42)

        self.assertIsInstance(res1, GenerationResult)
        self.assertTrue(res1.success)
        self.assertEqual(res1.conflicts, ())
        self.assertEqual(res1.unscheduled_course_ids, ())
        self.assertNotEqual(res1.timetable.status, TimetableStatus.INVALID)
        self.assertNotEqual(res1.timetable.status, TimetableStatus.APPROVED)
        self.assertTrue(self.validator.is_valid(res1.timetable, ds))
        self.assertEqual(
            self.validator.validate_timetable(res1.timetable, ds), []
        )
        self.assertIsNotNone(res1.metrics)
        self.assertGreaterEqual(res1.elapsed_ms, 0.0)

        expected_total = sum(c.weekly_sessions for c in ds.courses.values())
        self.assertEqual(len(res1.timetable.entries), expected_total)

        sig1 = sorted(
            (e.course_id, e.instructor_id, e.room_id, e.section_id, e.slot_id)
            for e in res1.timetable.entries
        )
        sig2 = sorted(
            (e.course_id, e.instructor_id, e.room_id, e.section_id, e.slot_id)
            for e in res2.timetable.entries
        )
        self.assertEqual(sig1, sig2)

    def test_lab_vs_lecture_separation_and_day_spreading(self) -> None:
        ds = _build_schedulable_dataset(strict_lecture_room_separation=True)
        result = self.csp.generate(ds, seed=7)
        self.assertTrue(result.success)

        for entry in result.timetable.entries:
            course = ds.courses[entry.course_id]
            room = ds.classrooms[entry.room_id]
            slot = ds.time_slots[entry.slot_id]
            if course.requires_lab:
                self.assertTrue(room.is_lab)
                self.assertTrue(slot.is_lab_slot)
                self.assertGreaterEqual(slot.duration_minutes, course.session_duration_minutes)
            else:
                self.assertFalse(room.is_lab)
                self.assertFalse(slot.is_lab_slot)

        # Multi-session course (CSE-301 has 3 sessions across 5 days) spreads across distinct days.
        cse301_days = [
            ds.time_slots[e.slot_id].day
            for e in result.timetable.entries
            if e.course_id == "CSE-301"
        ]
        self.assertEqual(len(cse301_days), 3)
        self.assertEqual(len(set(cse301_days)), 3)

    def test_dynamic_elective_swap_and_new_faculty_onboarding(self) -> None:
        ds = _build_schedulable_dataset()
        all_slot_ids = list(ds.time_slots.keys())

        # Swap out ELC-401, onboard new faculty I-NEW, add new elective ELC-499
        ds.remove_course("ELC-401")
        ds.add_instructor(
            Instructor(
                "I-NEW",
                "Dr. Zara Malik",
                available_slot_ids=all_slot_ids,
                initials="ZM",
            ),
            validate_refs=True,
        )
        ds.add_course(
            Course(
                "ELC-499",
                "Applied AI Systems",
                instructor_id="I-NEW",
                section_id="SEC-B",
                weekly_sessions=2,
                requires_lab=False,
                theory_credits=3,
                lab_credits=0,
            ),
            validate_refs=True,
        )

        result = self.csp.generate(ds, seed=11)
        self.assertTrue(result.success)
        course_ids = {e.course_id for e in result.timetable.entries}
        self.assertNotIn("ELC-401", course_ids)
        self.assertIn("ELC-499", course_ids)
        elc_entries = [e for e in result.timetable.entries if e.course_id == "ELC-499"]
        self.assertEqual(len(elc_entries), 2)
        self.assertTrue(all(e.instructor_id == "I-NEW" for e in elc_entries))
        self.assertTrue(self.validator.is_valid(result.timetable, ds))

    def test_summer_term_schedules_exact_weekly_sessions_not_doubled(self) -> None:
        ds = _build_schedulable_dataset(term_type=TermType.SUMMER)
        result = self.csp.generate(ds, seed=42)
        self.assertTrue(result.success)
        for cid, course in ds.courses.items():
            count = sum(1 for e in result.timetable.entries if e.course_id == cid)
            self.assertEqual(
                count,
                course.weekly_sessions,
                f"Expected exact weekly_sessions={course.weekly_sessions} for {cid}, got {count}",
            )

    def test_unsolvable_oversized_section_for_lab(self) -> None:
        ds = _build_schedulable_dataset()
        ds.add_section(StudentSection("SEC-HUGE", "BSCS-1A", size=75))
        ds.add_course(
            Course(
                "CSC-101L",
                "Intro Lab",
                instructor_id="I-4",
                section_id="SEC-HUGE",
                weekly_sessions=1,
                requires_lab=True,
                theory_credits=0,
                lab_credits=1,
                session_duration_minutes=175,
            )
        )
        result = self.csp.generate(ds, seed=1)
        self.assertFalse(result.success)
        self.assertEqual(result.timetable.status, TimetableStatus.INVALID)
        self.assertIn("CSC-101L", result.unscheduled_course_ids)
        self.assertTrue(len(result.diagnostics) >= 1)

    def test_unsolvable_zero_lab_rooms(self) -> None:
        ds = _build_schedulable_dataset()
        ds.remove_classroom("CL-I")
        ds.remove_classroom("CL-II")
        result = self.csp.generate(ds, seed=1)
        self.assertFalse(result.success)
        self.assertEqual(result.timetable.status, TimetableStatus.INVALID)
        self.assertTrue(
            any(cid in result.unscheduled_course_ids for cid in ("CSE-301L", "CSC-201L"))
        )
        self.assertTrue(len(result.diagnostics) >= 1)

    def test_unsolvable_conflicting_fixed_availability(self) -> None:
        slots = {
            "MON_0900": TimeSlot("MON_0900", "Monday", "09:00", "10:00"),
        }
        instructors = {
            "I-1": Instructor("I-1", "Dr. One", available_slot_ids=["MON_0900"]),
        }
        classrooms = {
            "R-1": Classroom("R-1", capacity=40, room_type=RoomType.LECTURE),
            "R-2": Classroom("R-2", capacity=40, room_type=RoomType.LECTURE),
        }
        sections = {
            "SEC-A": StudentSection("SEC-A", "A", size=30),
            "SEC-B": StudentSection("SEC-B", "B", size=30),
        }
        courses = {
            "C-1": Course("C-1", "Course 1", "I-1", "SEC-A", weekly_sessions=1),
            "C-2": Course("C-2", "Course 2", "I-1", "SEC-B", weekly_sessions=1),
        }
        ds = ScheduleDataset(courses, instructors, classrooms, sections, slots)
        result = self.csp.generate(ds, seed=5)
        self.assertFalse(result.success)
        self.assertEqual(result.timetable.status, TimetableStatus.INVALID)
        self.assertTrue(len(result.unscheduled_course_ids) >= 1)
        self.assertTrue(len(result.diagnostics) >= 1)


class TestGreedyHeuristicStrategy(unittest.TestCase):
    """Verify fast greedy heuristic solver on solvable and unsolvable datasets."""

    def setUp(self) -> None:
        self.validator = ConstraintValidator()
        self.greedy = GreedyHeuristicStrategy()

    def test_greedy_solves_baseline_with_zero_conflicts_and_exact_sessions(self) -> None:
        ds = _build_schedulable_dataset()
        res = self.greedy.generate(ds, seed=42)
        self.assertIsInstance(self.greedy, SchedulingStrategy)
        self.assertTrue(res.success)
        self.assertEqual(res.conflicts, ())
        self.assertEqual(res.unscheduled_course_ids, ())
        self.assertTrue(self.validator.is_valid(res.timetable, ds))
        self.assertEqual(
            len(res.timetable.entries),
            sum(c.weekly_sessions for c in ds.courses.values()),
        )

    def test_greedy_unsolvable_returns_invalid_with_diagnostics(self) -> None:
        ds = _build_schedulable_dataset()
        ds.instructors["I-4"].available_slot_ids = []
        res = self.greedy.generate(ds, seed=42)
        self.assertFalse(res.success)
        self.assertEqual(res.timetable.status, TimetableStatus.INVALID)
        self.assertIn("SEN-305", res.unscheduled_course_ids)
        self.assertTrue(len(res.diagnostics) >= 1)


class TestSimulatedAnnealingOptimizer(unittest.TestCase):
    """Verify SimulatedAnnealingOptimizer monotonicity, isolation, and edge cases."""

    def setUp(self) -> None:
        self.validator = ConstraintValidator()
        self.sa = SimulatedAnnealingOptimizer()

    def test_generate_produces_valid_optimized_result(self) -> None:
        ds = _build_schedulable_dataset()
        res = self.sa.generate(ds, seed=42)
        self.assertTrue(res.success)
        self.assertEqual(res.conflicts, ())
        self.assertTrue(self.validator.is_valid(res.timetable, ds))
        self.assertIsNotNone(res.metrics)

    def test_optimize_monotonicity_and_clone_isolation(self) -> None:
        ds = _build_schedulable_dataset()
        # Suboptimal valid timetable: big Monday gap (08:30 and 11:30), Friday Jummah slot,
        # and non-preferred slots where preferred alternatives exist.
        suboptimal = Timetable(
            "TT-SUBOPT",
            status=TimetableStatus.DRAFT,
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_1130"),
                TimetableEntry("E-2", "CSE-301", "I-1", "R-201", "SEC-A", "FRI_1230"),
                TimetableEntry("E-3", "CSC-201", "I-2", "R-202", "SEC-A", "MON_0830"),
                TimetableEntry("E-4", "SEN-305", "I-4", "R-202", "SEC-B", "TUE_1130"),
                TimetableEntry("E-5", "ELC-401", "I-1", "R-201", "SEC-B", "THU_1130"),
            ],
        )
        self.assertTrue(self.validator.is_valid(suboptimal, ds))
        caller_snapshot = suboptimal.to_dict()

        optimized, proposals, before_metrics, after_metrics = self.sa.optimize(
            suboptimal, ds, max_iterations=250, seed=42
        )

        # Caller input must never be mutated.
        self.assertEqual(suboptimal.to_dict(), caller_snapshot)
        self.assertIsNot(optimized, suboptimal)

        # Metrics monotonicity and consistency.
        self.assertIsInstance(before_metrics, SoftMetrics)
        self.assertIsInstance(after_metrics, SoftMetrics)
        self.assertGreaterEqual(after_metrics.total_score, before_metrics.total_score)
        self.assertEqual(
            after_metrics, self.validator.score_soft_constraints(optimized, ds)
        )
        self.assertTrue(self.validator.is_valid(optimized, ds))
        self.assertIsInstance(proposals, list)

    def test_optimize_single_entry_and_empty_timetable_safe(self) -> None:
        ds = _build_schedulable_dataset()
        for entries in (
            [],
            [TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830")],
        ):
            tt = Timetable("TT-SMALL", entries=entries)
            snap = tt.to_dict()
            opt, proposals, before_m, after_m = self.sa.optimize(tt, ds, max_iterations=50, seed=1)
            self.assertEqual(tt.to_dict(), snap)
            self.assertEqual(proposals, [])
            self.assertEqual(before_m, after_m)
            self.assertEqual(opt.to_dict(), snap)

    def test_optimize_invalid_timetable_returns_unmodified_clone_without_corrupting(self) -> None:
        ds = _build_schedulable_dataset()
        # C-02 room overlap on R-201 at MON_0830
        invalid_tt = Timetable(
            "TT-INV",
            status=TimetableStatus.INVALID,
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-2", "SEN-305", "I-4", "R-201", "SEC-B", "MON_0830"),
            ],
        )
        snap = invalid_tt.to_dict()
        opt, proposals, before_m, after_m = self.sa.optimize(
            invalid_tt, ds, max_iterations=50, seed=1
        )
        self.assertEqual(invalid_tt.to_dict(), snap)
        self.assertIsNot(opt, invalid_tt)
        self.assertEqual(proposals, [])
        self.assertEqual(before_m, after_m)
        self.assertEqual(opt.to_dict(), snap)


if __name__ == "__main__":
    unittest.main()
