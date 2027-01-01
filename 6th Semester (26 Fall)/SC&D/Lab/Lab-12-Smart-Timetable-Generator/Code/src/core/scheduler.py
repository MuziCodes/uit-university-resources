"""Automatic timetable generation strategies and soft-constraint optimizer.

Implements the Strategy Pattern scheduling engine specified in ``PROJECT.md``
Section 2 (FR-05):

- ``GenerationResult``: Immutable result envelope with diagnostics and metrics.
- ``SchedulingStrategy``: Abstract scheduling strategy interface.
- ``CSPBacktrackingStrategy``: MRV + Degree + Forward Checking solver with
  deterministic seeded tie-breaking, day spreading, and Jummah avoidance.
- ``GreedyHeuristicStrategy``: Fast single-pass MRV greedy scheduler.
- ``SimulatedAnnealingOptimizer``: Hard-conflict-safe simulated annealing
  optimizer improving ``SoftMetrics.total_score`` without caller mutation.

Zero GUI, network, or ``assert`` statements are permitted in this module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
import math
import time

from src.models.config import WEEKDAYS_ORDER
from src.models.entities import (
    AIEditProposal,
    Classroom,
    Conflict,
    Course,
    Instructor,
    ScheduleDataset,
    SoftMetrics,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)

from .validator import ConstraintValidator

_DEFAULT_BACKTRACK_LIMIT: int = 30000


class _DeterministicRNG:
    """Self-contained SplitMix64 PRNG for reproducible seeded tie-breaking."""

    def __init__(self, seed: int | None) -> None:
        if seed is None:
            self._state: int = 0x9E3779B97F4A7C15
        else:
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise TypeError(f"seed must be an int or None, got {type(seed).__name__}.")
            self._state = (seed ^ 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return z ^ (z >> 31)

    def random(self) -> float:
        return (self.next_u64() >> 11) / float(1 << 53)

    def randrange(self, stop: int) -> int:
        if stop <= 0:
            raise ValueError("stop must be positive.")
        return self.next_u64() % stop


@dataclass(frozen=True)
class GenerationResult:
    """Immutable result returned by any ``SchedulingStrategy.generate`` run."""

    success: bool
    timetable: Timetable
    conflicts: tuple[Conflict, ...]
    unscheduled_course_ids: tuple[str, ...]
    diagnostics: tuple[str, ...]
    metrics: SoftMetrics | None
    strategy_name: str
    elapsed_ms: float


class SchedulingStrategy(ABC):
    """Abstract Strategy interface for automatic timetable generation."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable identifier for this scheduling strategy."""

    @abstractmethod
    def generate(
        self,
        dataset: ScheduleDataset,
        seed: int | None = None,
    ) -> GenerationResult:
        """Generate a timetable for ``dataset`` using optional deterministic ``seed``."""


@dataclass(frozen=True)
class _SessionVar:
    """Internal scheduling variable representing one weekly session of a course."""

    var_index: int
    course: Course
    instructor: Instructor
    section: StudentSection
    session_num: int
    valid_slots: tuple[TimeSlot, ...]
    valid_rooms: tuple[Classroom, ...]
    domain: tuple[tuple[str, str], ...]


def _validate_dataset_arg(dataset: ScheduleDataset) -> None:
    if not isinstance(dataset, ScheduleDataset):
        raise TypeError(
            f"dataset must be a ScheduleDataset instance, got {type(dataset).__name__}."
        )


def _eligible_slots_for_course(
    course: Course,
    instructor: Instructor,
    dataset: ScheduleDataset,
) -> tuple[list[TimeSlot], str | None]:
    """Return compatible ``TimeSlot`` objects for ``course`` or a blocking diagnostic."""
    working_days = frozenset(dataset.working_days)
    avail_set = frozenset(instructor.available_slot_ids)
    all_working_slots = [
        slot
        for slot in dataset.sorted_time_slots()
        if slot.day in working_days
    ]
    if not all_working_slots:
        return [], (
            f"Course {course.course_id!r} cannot be scheduled: "
            "no time slots configured within working_days."
        )

    avail_slots = [slot for slot in all_working_slots if slot.slot_id in avail_set]
    if not avail_slots:
        return [], (
            f"Course {course.course_id!r} blocked by C-04: instructor "
            f"{instructor.instructor_id!r} has no available slots on working_days."
        )

    if course.requires_lab:
        dataset_has_lab_slots = any(slot.is_lab_slot for slot in all_working_slots)
        if dataset_has_lab_slots:
            matching = [
                slot
                for slot in avail_slots
                if slot.is_lab_slot
                and slot.duration_minutes >= course.session_duration_minutes
            ]
            if not matching:
                return [], (
                    f"Course {course.course_id!r} requires a lab slot of at least "
                    f"{course.session_duration_minutes} min, but none are available "
                    f"for instructor {instructor.instructor_id!r}."
                )
            return matching, None
        matching = [
            slot
            for slot in avail_slots
            if slot.duration_minutes >= course.session_duration_minutes
        ]
        if not matching:
            return [], (
                f"Course {course.course_id!r} requires >= "
                f"{course.session_duration_minutes} min slot; none available."
            )
        return matching, None

    # Lecture course: prefer non-lab slots with sufficient duration.
    non_lab_duration = [
        slot
        for slot in avail_slots
        if not slot.is_lab_slot
        and slot.duration_minutes >= course.session_duration_minutes
    ]
    if non_lab_duration:
        return non_lab_duration, None

    non_lab_any = [slot for slot in avail_slots if not slot.is_lab_slot]
    if non_lab_any:
        return non_lab_any, None

    dataset_has_lecture_slots = any(not slot.is_lab_slot for slot in all_working_slots)
    if dataset_has_lecture_slots:
        return [], (
            f"Course {course.course_id!r} blocked by C-04: instructor "
            f"{instructor.instructor_id!r} has no lecture-compatible available slots."
        )
    return avail_slots, None


def _eligible_rooms_for_course(
    course: Course,
    section: StudentSection,
    dataset: ScheduleDataset,
) -> tuple[list[Classroom], str | None]:
    """Return compatible ``Classroom`` objects for ``course`` or a blocking diagnostic."""
    all_rooms = sorted(
        dataset.classrooms.values(),
        key=lambda room: (
            1 if (not course.requires_lab and room.room_type.is_lab) else 0,
            room.capacity,
            room.room_id,
        ),
    )
    if not all_rooms:
        return [], (
            f"Course {course.course_id!r} cannot be scheduled: no classrooms exist."
        )

    strict_sep = dataset.policy.strict_lecture_room_separation
    if course.requires_lab:
        type_ok = [room for room in all_rooms if room.room_type.is_lab]
        if not type_ok:
            return [], (
                f"Course {course.course_id!r} blocked by C-06: requires a lab room, "
                "but no lab classrooms exist in dataset."
            )
    elif strict_sep:
        type_ok = [room for room in all_rooms if not room.room_type.is_lab]
        if not type_ok:
            return [], (
                f"Course {course.course_id!r} blocked by C-06: "
                "strict_lecture_room_separation enabled, but no lecture rooms exist."
            )
    else:
        type_ok = all_rooms

    cap_ok = [room for room in type_ok if room.fits_section(section.size)]
    if not cap_ok:
        max_cap = max(room.capacity for room in type_ok)
        return [], (
            f"Course {course.course_id!r} blocked by C-05: section "
            f"{section.section_id!r} size ({section.size}) exceeds max suitable "
            f"room capacity ({max_cap})."
        )
    return cap_ok, None


def _build_session_variables(
    dataset: ScheduleDataset,
) -> tuple[list[_SessionVar], list[str], list[str]]:
    """Expand each course into ``course.weekly_sessions`` variables directly."""
    variables: list[_SessionVar] = []
    unschedulable_courses: list[str] = []
    diagnostics: list[str] = []

    for course in sorted(dataset.courses.values(), key=lambda c: c.course_id):
        instructor = dataset.instructors.get(course.instructor_id)
        if instructor is None:
            unschedulable_courses.append(course.course_id)
            diagnostics.append(
                f"Course {course.course_id!r} blocked by C-REF: unknown instructor "
                f"{course.instructor_id!r}."
            )
            continue
        section = dataset.sections.get(course.section_id)
        if section is None:
            unschedulable_courses.append(course.course_id)
            diagnostics.append(
                f"Course {course.course_id!r} blocked by C-REF: unknown section "
                f"{course.section_id!r}."
            )
            continue

        slots, slot_err = _eligible_slots_for_course(course, instructor, dataset)
        if slot_err is not None:
            unschedulable_courses.append(course.course_id)
            diagnostics.append(slot_err)
            continue

        rooms, room_err = _eligible_rooms_for_course(course, section, dataset)
        if room_err is not None:
            unschedulable_courses.append(course.course_id)
            diagnostics.append(room_err)
            continue

        if len(slots) < course.weekly_sessions:
            unschedulable_courses.append(course.course_id)
            diagnostics.append(
                f"Course {course.course_id!r} requires {course.weekly_sessions} "
                f"weekly sessions, but only {len(slots)} compatible slot(s) exist."
            )
            continue

        domain = tuple(
            (slot.slot_id, room.room_id)
            for slot in slots
            for room in rooms
        )
        for sess_idx in range(course.weekly_sessions):
            var_idx = len(variables)
            variables.append(
                _SessionVar(
                    var_index=var_idx,
                    course=course,
                    instructor=instructor,
                    section=section,
                    session_num=sess_idx,
                    valid_slots=tuple(slots),
                    valid_rooms=tuple(rooms),
                    domain=domain,
                )
            )

    return variables, unschedulable_courses, diagnostics


def _build_overlap_map(dataset: ScheduleDataset) -> dict[str, frozenset[str]]:
    """Precompute slot-to-overlapping-slot-IDs mapping for O(1) conflict checks."""
    slots = list(dataset.time_slots.values())
    overlap_map: dict[str, frozenset[str]] = {}
    for slot_a in slots:
        overlapping = frozenset(
            slot_b.slot_id for slot_b in slots if slot_a.overlaps(slot_b)
        )
        overlap_map[slot_a.slot_id] = overlapping
    return overlap_map


def _slot_chronological_rank(dataset: ScheduleDataset) -> dict[str, int]:
    """Map ``slot_id`` to its canonical chronological index."""
    return {
        slot.slot_id: idx for idx, slot in enumerate(dataset.sorted_time_slots())
    }


def _make_entry_id(course_id: str, session_num: int, counter: int) -> str:
    """Create a unique deterministic entry ID for a generated session."""
    return f"GEN-{course_id}-{session_num + 1}-{counter}"


class _SolverState:
    """Mutable occupancy state used internally during CSP/Greedy solving."""

    def __init__(
        self,
        variables: list[_SessionVar],
        dataset: ScheduleDataset,
        seed: int | None,
    ) -> None:
        self.variables = variables
        self.dataset = dataset
        self.rng = _DeterministicRNG(seed)
        self.overlap_map = _build_overlap_map(dataset)
        self.slot_rank = _slot_chronological_rank(dataset)
        self.day_rank = {day: idx for idx, day in enumerate(WEEKDAYS_ORDER)}

        # Occupancy maps store lists of assigned slot_ids for fast overlap checks.
        self.inst_slots: dict[str, list[str]] = {}
        self.room_slots: dict[str, list[str]] = {}
        self.sec_slots: dict[str, list[str]] = {}
        self.course_day_counts: dict[str, Counter[str]] = {}
        self.course_assigned_ranks: dict[str, list[int]] = {}
        self.assignments: dict[int, tuple[str, str]] = {}

        # Precompute conflict degree per variable (shared instructor, section, or rooms).
        room_sets = [frozenset(r.room_id for r in v.valid_rooms) for v in variables]
        self.degrees: list[int] = [0] * len(variables)
        for idx, var_a in enumerate(variables):
            deg = 0
            for jdx, var_b in enumerate(variables):
                if idx == jdx:
                    continue
                if (
                    var_a.course.instructor_id == var_b.course.instructor_id
                    or var_a.course.section_id == var_b.course.section_id
                    or bool(room_sets[idx] & room_sets[jdx])
                ):
                    deg += 1
            self.degrees[idx] = deg

        # Randomize tie-break salt per (var, slot, room) deterministically up front.
        self.tie_salts: dict[tuple[str, str], float] = {
            (slot_id, room_id): self.rng.random()
            for slot_id in dataset.time_slots
            for room_id in dataset.classrooms
        }

    def is_pair_consistent(
        self,
        var: _SessionVar,
        slot_id: str,
        room_id: str,
    ) -> bool:
        """Return ``True`` iff assigning ``(slot_id, room_id)`` causes 0 conflicts."""
        overlapping = self.overlap_map[slot_id]
        for used_slot in self.inst_slots.get(var.course.instructor_id, ()):
            if used_slot in overlapping:
                return False
        for used_slot in self.room_slots.get(room_id, ()):
            if used_slot in overlapping:
                return False
        for used_slot in self.sec_slots.get(var.course.section_id, ()):
            if used_slot in overlapping:
                return False
        return True

    def valid_candidates(
        self,
        var: _SessionVar,
        *,
        enforce_symmetry: bool = True,
    ) -> list[tuple[str, str]]:
        """Return all currently conflict-free ``(slot_id, room_id)`` pairs for ``var``."""
        min_rank = -1
        if enforce_symmetry and var.session_num > 0:
            prev_ranks = self.course_assigned_ranks.get(var.course.course_id)
            if prev_ranks:
                min_rank = prev_ranks[-1]

        candidates: list[tuple[str, str]] = []
        for slot_id, room_id in var.domain:
            if min_rank >= 0 and self.slot_rank[slot_id] <= min_rank:
                continue
            if self.is_pair_consistent(var, slot_id, room_id):
                candidates.append((slot_id, room_id))
        return candidates

    def order_candidates(
        self,
        var: _SessionVar,
        candidates: list[tuple[str, str]],
    ) -> list[tuple[str, str]]:
        """Sort candidates by day spread, Jummah avoidance, preference, best-fit, seed."""
        policy = self.dataset.policy
        slots = self.dataset.time_slots
        rooms = self.dataset.classrooms
        day_counts = self.course_day_counts.get(var.course.course_id, Counter())
        sec_size = var.section.size

        def _key(pair: tuple[str, str]) -> tuple[int, int, int, int, int, float]:
            slot_id, room_id = pair
            slot = slots[slot_id]
            room = rooms[room_id]
            same_day_penalty = day_counts[slot.day]
            jummah_penalty = (
                1
                if (policy.avoid_friday_jummah and policy.overlaps_jummah(slot))
                else 0
            )
            pref_penalty = 0 if var.instructor.prefers_slot(slot_id) else 1
            room_kind_penalty = (
                1 if (not var.course.requires_lab and room.room_type.is_lab) else 0
            )
            waste = room.capacity - sec_size
            salt = self.tie_salts.get((slot_id, room_id), 0.0)
            return (
                same_day_penalty,
                jummah_penalty,
                pref_penalty,
                room_kind_penalty,
                waste,
                salt,
            )

        return sorted(candidates, key=_key)

    def assign(self, var: _SessionVar, slot_id: str, room_id: str) -> None:
        slot = self.dataset.time_slots[slot_id]
        self.assignments[var.var_index] = (slot_id, room_id)
        self.inst_slots.setdefault(var.course.instructor_id, []).append(slot_id)
        self.room_slots.setdefault(room_id, []).append(slot_id)
        self.sec_slots.setdefault(var.course.section_id, []).append(slot_id)
        self.course_day_counts.setdefault(var.course.course_id, Counter())[slot.day] += 1
        self.course_assigned_ranks.setdefault(var.course.course_id, []).append(
            self.slot_rank[slot_id]
        )

    def unassign(self, var: _SessionVar, slot_id: str, room_id: str) -> None:
        slot = self.dataset.time_slots[slot_id]
        self.assignments.pop(var.var_index, None)
        self.inst_slots[var.course.instructor_id].pop()
        self.room_slots[room_id].pop()
        self.sec_slots[var.course.section_id].pop()
        self.course_day_counts[var.course.course_id][slot.day] -= 1
        self.course_assigned_ranks[var.course.course_id].pop()


def _materialize_timetable(
    variables: list[_SessionVar],
    assignments: dict[int, tuple[str, str]],
    dataset: ScheduleDataset,
    *,
    timetable_id: str,
    status: TimetableStatus,
) -> Timetable:
    entries: list[TimetableEntry] = []
    for idx, var in enumerate(variables):
        pair = assignments.get(var.var_index)
        if pair is None:
            continue
        slot_id, room_id = pair
        entries.append(
            TimetableEntry(
                entry_id=_make_entry_id(var.course.course_id, var.session_num, idx + 1),
                course_id=var.course.course_id,
                instructor_id=var.course.instructor_id,
                room_id=room_id,
                section_id=var.course.section_id,
                slot_id=slot_id,
            )
        )
    return Timetable(
        timetable_id=timetable_id,
        entries=entries,
        status=status,
        term=f"{dataset.policy.term_type.value} Schedule",
    )


class CSPBacktrackingStrategy(SchedulingStrategy):
    """CSP solver using MRV + Degree heuristic + Forward Checking + Backtracking."""

    def __init__(
        self,
        validator: ConstraintValidator | None = None,
        max_backtracks: int = _DEFAULT_BACKTRACK_LIMIT,
    ) -> None:
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        if isinstance(max_backtracks, bool) or not isinstance(max_backtracks, int):
            raise TypeError("max_backtracks must be an int.")
        if max_backtracks < 1:
            raise ValueError("max_backtracks must be >= 1.")
        self._validator = validator or ConstraintValidator()
        self._max_backtracks = max_backtracks

    @property
    def name(self) -> str:
        return "csp_backtracking"

    def generate(
        self,
        dataset: ScheduleDataset,
        seed: int | None = None,
    ) -> GenerationResult:
        _validate_dataset_arg(dataset)
        started = time.perf_counter()

        if not dataset.courses:
            empty_tt = Timetable(
                timetable_id="tt-csp-empty",
                entries=[],
                status=TimetableStatus.DRAFT,
            )
            metrics = self._validator.score_soft_constraints(empty_tt, dataset)
            elapsed = (time.perf_counter() - started) * 1000.0
            return GenerationResult(
                success=True,
                timetable=empty_tt,
                conflicts=(),
                unscheduled_course_ids=(),
                diagnostics=("No courses in dataset; generated empty timetable.",),
                metrics=metrics,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        variables, blocked_courses, diagnostics = _build_session_variables(dataset)
        if blocked_courses:
            empty_invalid = Timetable(
                timetable_id="tt-csp-invalid",
                entries=[],
                status=TimetableStatus.INVALID,
            )
            elapsed = (time.perf_counter() - started) * 1000.0
            return GenerationResult(
                success=False,
                timetable=empty_invalid,
                conflicts=(),
                unscheduled_course_ids=tuple(sorted(set(blocked_courses))),
                diagnostics=tuple(diagnostics),
                metrics=None,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        state = _SolverState(variables, dataset, seed)
        backtracks = 0
        best_partial: dict[int, tuple[str, str]] = {}

        # Group variable indices by course so session_num ordering stays canonical.
        course_next_session: dict[str, int] = {
            course_id: 0 for course_id in dataset.courses
        }
        vars_by_course: dict[str, list[_SessionVar]] = {}
        for var in variables:
            vars_by_course.setdefault(var.course.course_id, []).append(var)

        def _select_next_mrv() -> tuple[_SessionVar, list[tuple[str, str]]] | None:
            best_var: _SessionVar | None = None
            best_domain: list[tuple[str, str]] = []
            best_key: tuple[int, int, str, int] | None = None

            for var in variables:
                if var.var_index in state.assignments:
                    continue
                # Enforce canonical session order within a course to avoid permutations.
                if var.session_num != course_next_session[var.course.course_id]:
                    continue
                dom = state.valid_candidates(var, enforce_symmetry=True)
                if not dom:
                    return (var, [])
                key = (
                    len(dom),
                    -state.degrees[var.var_index],
                    var.course.course_id,
                    var.session_num,
                )
                if best_key is None or key < best_key:
                    best_key = key
                    best_var = var
                    best_domain = dom
            if best_var is None:
                return None
            return (best_var, best_domain)

        def _forward_check_ok(assigned_var: _SessionVar) -> bool:
            """Verify every remaining unassigned frontier variable has >= 1 option."""
            for other in variables:
                if other.var_index in state.assignments:
                    continue
                if other.session_num != course_next_session[other.course.course_id]:
                    continue
                if (
                    other.course.instructor_id != assigned_var.course.instructor_id
                    and other.course.section_id != assigned_var.course.section_id
                    and other.course.course_id != assigned_var.course.course_id
                ):
                    # Also check if they might share rooms when rooms are scarce.
                    if len(other.valid_rooms) > 2:
                        continue
                if not state.valid_candidates(other, enforce_symmetry=True):
                    return False
            return True

        def _backtrack() -> bool:
            nonlocal backtracks, best_partial
            if len(state.assignments) > len(best_partial):
                best_partial = dict(state.assignments)

            if len(state.assignments) == len(variables):
                return True

            picked = _select_next_mrv()
            if picked is None:
                return True
            var, raw_domain = picked
            if not raw_domain:
                return False

            ordered_domain = state.order_candidates(var, raw_domain)
            cid = var.course.course_id
            for slot_id, room_id in ordered_domain:
                if backtracks >= self._max_backtracks:
                    return False
                state.assign(var, slot_id, room_id)
                course_next_session[cid] += 1
                if _forward_check_ok(var):
                    if _backtrack():
                        return True
                course_next_session[cid] -= 1
                state.unassign(var, slot_id, room_id)
                backtracks += 1
            return False

        solved = _backtrack()
        elapsed = (time.perf_counter() - started) * 1000.0

        if solved:
            tt = _materialize_timetable(
                variables,
                state.assignments,
                dataset,
                timetable_id="tt-csp-generated",
                status=TimetableStatus.DRAFT,
            )
            conflicts = tuple(self._validator.validate_timetable(tt, dataset))
            errors = [c for c in conflicts if c.is_error]
            if not errors:
                metrics = self._validator.score_soft_constraints(tt, dataset)
                return GenerationResult(
                    success=True,
                    timetable=tt,
                    conflicts=conflicts,
                    unscheduled_course_ids=(),
                    diagnostics=(
                        f"CSP Backtracking scheduled all {len(tt.entries)} sessions "
                        f"with {backtracks} backtrack(s).",
                    ),
                    metrics=metrics,
                    strategy_name=self.name,
                    elapsed_ms=elapsed,
                )
            tt.status = TimetableStatus.INVALID
            return GenerationResult(
                success=False,
                timetable=tt,
                conflicts=conflicts,
                unscheduled_course_ids=tuple(sorted(dataset.courses.keys())),
                diagnostics=("Validation failed on generated candidate timetable.",),
                metrics=None,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        unscheduled = sorted(
            {
                var.course.course_id
                for var in variables
                if var.var_index not in best_partial
            }
        )
        partial_tt = _materialize_timetable(
            variables,
            best_partial,
            dataset,
            timetable_id="tt-csp-invalid",
            status=TimetableStatus.INVALID,
        )
        partial_conflicts = tuple(self._validator.validate_timetable(partial_tt, dataset))
        fail_diag = [
            (
                f"CSP Backtracking could not schedule all courses "
                f"(unscheduled: {', '.join(unscheduled)}; backtracks={backtracks})."
            )
        ]
        if backtracks >= self._max_backtracks:
            fail_diag.append(
                f"Backtrack budget ({self._max_backtracks}) exhausted due to "
                "tight resource contention."
            )
        return GenerationResult(
            success=False,
            timetable=partial_tt,
            conflicts=partial_conflicts,
            unscheduled_course_ids=tuple(unscheduled),
            diagnostics=tuple(fail_diag),
            metrics=None,
            strategy_name=self.name,
            elapsed_ms=elapsed,
        )


class GreedyHeuristicStrategy(SchedulingStrategy):
    """Fast single-pass MRV greedy scheduling strategy without backtracking."""

    def __init__(self, validator: ConstraintValidator | None = None) -> None:
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        self._validator = validator or ConstraintValidator()

    @property
    def name(self) -> str:
        return "greedy_heuristic"

    def generate(
        self,
        dataset: ScheduleDataset,
        seed: int | None = None,
    ) -> GenerationResult:
        _validate_dataset_arg(dataset)
        started = time.perf_counter()

        if not dataset.courses:
            empty_tt = Timetable(
                timetable_id="tt-greedy-empty",
                entries=[],
                status=TimetableStatus.DRAFT,
            )
            metrics = self._validator.score_soft_constraints(empty_tt, dataset)
            elapsed = (time.perf_counter() - started) * 1000.0
            return GenerationResult(
                success=True,
                timetable=empty_tt,
                conflicts=(),
                unscheduled_course_ids=(),
                diagnostics=("No courses in dataset; generated empty timetable.",),
                metrics=metrics,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        variables, blocked_courses, diagnostics = _build_session_variables(dataset)
        state = _SolverState(variables, dataset, seed)
        unscheduled_set: set[str] = set(blocked_courses)
        fail_diags: list[str] = list(diagnostics)

        remaining = set(range(len(variables)))
        while remaining:
            best_var: _SessionVar | None = None
            best_domain: list[tuple[str, str]] = []
            best_key: tuple[int, int, str, int] | None = None

            for idx in remaining:
                var = variables[idx]
                dom = state.valid_candidates(var, enforce_symmetry=False)
                if not dom:
                    best_var = var
                    best_domain = []
                    break
                key = (
                    len(dom),
                    -state.degrees[idx],
                    var.course.course_id,
                    var.session_num,
                )
                if best_key is None or key < best_key:
                    best_key = key
                    best_var = var
                    best_domain = dom

            if best_var is None:
                break
            remaining.remove(best_var.var_index)
            if not best_domain:
                unscheduled_set.add(best_var.course.course_id)
                fail_diags.append(
                    f"Greedy Heuristic found no conflict-free slot/room for "
                    f"{best_var.course.course_id!r} (session {best_var.session_num + 1})."
                )
                continue

            ordered = state.order_candidates(best_var, best_domain)
            chosen_slot, chosen_room = ordered[0]
            state.assign(best_var, chosen_slot, chosen_room)

        elapsed = (time.perf_counter() - started) * 1000.0
        if unscheduled_set:
            partial_tt = _materialize_timetable(
                variables,
                state.assignments,
                dataset,
                timetable_id="tt-greedy-invalid",
                status=TimetableStatus.INVALID,
            )
            conflicts = tuple(self._validator.validate_timetable(partial_tt, dataset))
            return GenerationResult(
                success=False,
                timetable=partial_tt,
                conflicts=conflicts,
                unscheduled_course_ids=tuple(sorted(unscheduled_set)),
                diagnostics=tuple(fail_diags),
                metrics=None,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        tt = _materialize_timetable(
            variables,
            state.assignments,
            dataset,
            timetable_id="tt-greedy-generated",
            status=TimetableStatus.DRAFT,
        )
        conflicts = tuple(self._validator.validate_timetable(tt, dataset))
        errors = [c for c in conflicts if c.is_error]
        if errors:
            tt.status = TimetableStatus.INVALID
            return GenerationResult(
                success=False,
                timetable=tt,
                conflicts=conflicts,
                unscheduled_course_ids=tuple(sorted(dataset.courses.keys())),
                diagnostics=("Validation failed on greedy candidate timetable.",),
                metrics=None,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        metrics = self._validator.score_soft_constraints(tt, dataset)
        return GenerationResult(
            success=True,
            timetable=tt,
            conflicts=conflicts,
            unscheduled_course_ids=(),
            diagnostics=(
                f"Greedy Heuristic scheduled all {len(tt.entries)} sessions.",
            ),
            metrics=metrics,
            strategy_name=self.name,
            elapsed_ms=elapsed,
        )


class SimulatedAnnealingOptimizer(SchedulingStrategy):
    """Hard-conflict-safe Simulated Annealing optimizer for soft constraints."""

    def __init__(self, validator: ConstraintValidator | None = None) -> None:
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        self._validator = validator or ConstraintValidator()

    @property
    def name(self) -> str:
        return "simulated_annealing"

    def generate(
        self,
        dataset: ScheduleDataset,
        seed: int | None = None,
    ) -> GenerationResult:
        _validate_dataset_arg(dataset)
        started = time.perf_counter()
        csp_result = CSPBacktrackingStrategy(validator=self._validator).generate(
            dataset, seed=seed
        )
        if not csp_result.success:
            elapsed = (time.perf_counter() - started) * 1000.0
            return GenerationResult(
                success=False,
                timetable=csp_result.timetable,
                conflicts=csp_result.conflicts,
                unscheduled_course_ids=csp_result.unscheduled_course_ids,
                diagnostics=csp_result.diagnostics,
                metrics=None,
                strategy_name=self.name,
                elapsed_ms=elapsed,
            )

        opt_tt, proposals, before_m, after_m = self.optimize(
            csp_result.timetable, dataset, max_iterations=500, seed=seed
        )
        elapsed = (time.perf_counter() - started) * 1000.0
        conflicts = tuple(self._validator.validate_timetable(opt_tt, dataset))
        return GenerationResult(
            success=True,
            timetable=opt_tt,
            conflicts=conflicts,
            unscheduled_course_ids=(),
            diagnostics=(
                f"CSP + Simulated Annealing completed ({len(proposals)} move(s); "
                f"score {before_m.total_score:.2f} -> {after_m.total_score:.2f}).",
            ),
            metrics=after_m,
            strategy_name=self.name,
            elapsed_ms=elapsed,
        )

    def optimize(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
        max_iterations: int = 500,
        seed: int | None = None,
    ) -> tuple[Timetable, list[AIEditProposal], SoftMetrics, SoftMetrics]:
        """Optimize ``timetable`` for soft constraints without mutating caller input."""
        if not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable instance, got {type(timetable).__name__}."
            )
        _validate_dataset_arg(dataset)
        if isinstance(max_iterations, bool) or not isinstance(max_iterations, int):
            raise TypeError(
                f"max_iterations must be an int, got {type(max_iterations).__name__}."
            )
        if max_iterations < 0:
            raise ValueError("max_iterations must be >= 0.")

        working = timetable.clone()
        before_metrics = self._validator.score_soft_constraints(working, dataset)

        if (
            max_iterations == 0
            or len(working.entries) <= 1
            or not self._validator.is_valid(working, dataset)
        ):
            return (working, [], before_metrics, before_metrics)

        rng = _DeterministicRNG(seed)

        # Precompute eligible (slot_ids, room_ids) for each entry index.
        entry_options: dict[int, tuple[list[str], list[str]]] = {}
        for idx, entry in enumerate(working.entries):
            course = dataset.courses.get(entry.course_id)
            instructor = dataset.instructors.get(entry.instructor_id)
            section = dataset.sections.get(entry.section_id)
            if course is None or instructor is None or section is None:
                continue
            slots, _ = _eligible_slots_for_course(course, instructor, dataset)
            rooms, _ = _eligible_rooms_for_course(course, section, dataset)
            slot_ids = [s.slot_id for s in slots]
            room_ids = [r.room_id for r in rooms]
            if slot_ids and room_ids:
                entry_options[idx] = (slot_ids, room_ids)

        movable_indices = [
            idx
            for idx, (s_ids, r_ids) in entry_options.items()
            if len(s_ids) > 1 or len(r_ids) > 1
        ]
        if not movable_indices:
            return (working, [], before_metrics, before_metrics)

        current_tt = working.clone()
        current_metrics = before_metrics
        best_tt = working.clone()
        best_metrics = before_metrics

        temperature = 50.0
        cooling_rate = 0.985

        for _ in range(max_iterations):
            idx = movable_indices[rng.randrange(len(movable_indices))]
            old_entry = current_tt.entries[idx]
            slot_ids, room_ids = entry_options[idx]

            new_slot_id = slot_ids[rng.randrange(len(slot_ids))]
            new_room_id = room_ids[rng.randrange(len(room_ids))]
            if new_slot_id == old_entry.slot_id and new_room_id == old_entry.room_id:
                temperature = max(0.05, temperature * cooling_rate)
                continue

            candidate = TimetableEntry(
                entry_id=old_entry.entry_id,
                course_id=old_entry.course_id,
                instructor_id=old_entry.instructor_id,
                room_id=new_room_id,
                section_id=old_entry.section_id,
                slot_id=new_slot_id,
            )
            cand_conflicts = self._validator.validate_candidate_entry(
                candidate,
                current_tt,
                dataset,
                exclude_entry_id=old_entry.entry_id,
            )
            if any(conflict.is_error for conflict in cand_conflicts):
                temperature = max(0.05, temperature * cooling_rate)
                continue

            current_tt.entries[idx] = candidate
            trial_metrics = self._validator.score_soft_constraints(current_tt, dataset)
            delta = trial_metrics.total_score - current_metrics.total_score
            accept = delta >= 0.0 or (
                rng.random() < math.exp(max(-50.0, delta / temperature))
            )
            if accept:
                current_metrics = trial_metrics
                if trial_metrics.total_score > best_metrics.total_score:
                    best_tt = current_tt.clone()
                    best_metrics = trial_metrics
            else:
                current_tt.entries[idx] = old_entry

            temperature = max(0.05, temperature * cooling_rate)

        proposals: list[AIEditProposal] = []
        for idx, (orig_entry, best_entry) in enumerate(
            zip(working.entries, best_tt.entries), start=1
        ):
            slot_changed = orig_entry.slot_id != best_entry.slot_id
            room_changed = orig_entry.room_id != best_entry.room_id
            if not slot_changed and not room_changed:
                continue
            action = "move" if slot_changed else "reassign_room"
            proposals.append(
                AIEditProposal(
                    proposal_id=f"SA-OPT-{idx}",
                    action=action,
                    entry_id=orig_entry.entry_id,
                    target_slot_id=best_entry.slot_id if slot_changed else None,
                    target_room_id=best_entry.room_id if room_changed else None,
                    course_id=orig_entry.course_id,
                    rationale=(
                        f"Soft-constraint optimization improved score from "
                        f"{before_metrics.total_score:.2f} to {best_metrics.total_score:.2f}."
                    ),
                    source="simulated_annealing",
                )
            )

        after_metrics = self._validator.score_soft_constraints(best_tt, dataset)
        return (best_tt, proposals, before_metrics, after_metrics)


__all__ = [
    "CSPBacktrackingStrategy",
    "GenerationResult",
    "GreedyHeuristicStrategy",
    "SchedulingStrategy",
    "SimulatedAnnealingOptimizer",
]
