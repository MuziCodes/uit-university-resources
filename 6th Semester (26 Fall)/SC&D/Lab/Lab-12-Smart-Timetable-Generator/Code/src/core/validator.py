"""Deterministic constraint validation rules and pure soft-constraint scoring.

Implements the Application Layer validation engine specified in ``PROJECT.md``
Section 2 (FR-08 / C-01..C-06 / C-REF / C-DUP / C-W-PLACEHOLDER) using
pluggable ``ConstraintRule`` strategies, exact 24-hour minute interval overlap
detection, ``SparseOccupancyMatrix`` occupancy indexing, and pure functional
soft-constraint scoring (SDC Lab 04).

Zero GUI, network, or ``assert`` statements are permitted in this module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from functools import reduce

from src.models.adts import SparseOccupancyMatrix
from src.models.config import (
    CONSTRAINT_DUPLICATE_ENTRY,
    CONSTRAINT_INSTRUCTOR_AVAILABILITY,
    CONSTRAINT_INSTRUCTOR_OVERLAP,
    CONSTRAINT_PLACEHOLDER_WARNING,
    CONSTRAINT_REFERENTIAL_INTEGRITY,
    CONSTRAINT_ROOM_CAPACITY,
    CONSTRAINT_ROOM_OVERLAP,
    CONSTRAINT_ROOM_TYPE,
    CONSTRAINT_SECTION_OVERLAP,
)
from src.models.entities import (
    Conflict,
    ConflictSeverity,
    ScheduleDataset,
    SoftMetrics,
    TimeSlot,
    Timetable,
    TimetableEntry,
)

_MAX_CONSECUTIVE_TRANSITION_MINUTES: int = 15


def _require_timetable_and_dataset(
    timetable: Timetable,
    dataset: ScheduleDataset,
) -> None:
    """Validate input types without using ``assert``."""
    if not isinstance(timetable, Timetable):
        raise TypeError(
            f"timetable must be a Timetable instance, got {type(timetable).__name__}."
        )
    if not isinstance(dataset, ScheduleDataset):
        raise TypeError(
            f"dataset must be a ScheduleDataset instance, got {type(dataset).__name__}."
        )


def _slots_overlap(
    entry_a: TimetableEntry,
    entry_b: TimetableEntry,
    slots: dict[str, TimeSlot],
) -> bool:
    """Check exact 24-hour interval overlap between two entries' slots."""
    slot_a = slots.get(entry_a.slot_id)
    slot_b = slots.get(entry_b.slot_id)
    if slot_a is None or slot_b is None:
        return False
    return slot_a.overlaps(slot_b)


class ConstraintRule(ABC):
    """Abstract pluggable constraint validation rule (Strategy / Composite)."""

    @property
    @abstractmethod
    def rule_id(self) -> str:
        """Canonical constraint identifier (e.g., ``'C-01'``)."""

    @abstractmethod
    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        """Evaluate ``timetable`` against ``dataset`` and return all conflicts."""


class DuplicateEntryRule(ConstraintRule):
    """C-DUP: Detect duplicate ``entry_id`` values in a timetable."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_DUPLICATE_ENTRY

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        counts = Counter(entry.entry_id for entry in timetable.entries)
        conflicts: list[Conflict] = []
        for entry_id, count in counts.items():
            if count > 1:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Duplicate timetable entry ID {entry_id!r} "
                            f"appears {count} times."
                        ),
                        entry_ids=(entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("entry_id", entry_id),
                            ("occurrences", str(count)),
                        ),
                    )
                )
        return conflicts


class ReferentialIntegrityRule(ConstraintRule):
    """C-REF: Detect missing foreign keys or slots outside ``working_days``."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_REFERENTIAL_INTEGRITY

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        working_days = frozenset(dataset.working_days)
        conflicts: list[Conflict] = []
        for entry in timetable.entries:
            if entry.course_id not in dataset.courses:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Entry {entry.entry_id!r} references unknown "
                            f"course {entry.course_id!r}."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("field", "course_id"),
                            ("missing_id", entry.course_id),
                        ),
                    )
                )
            if entry.instructor_id not in dataset.instructors:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Entry {entry.entry_id!r} references unknown "
                            f"instructor {entry.instructor_id!r}."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("field", "instructor_id"),
                            ("missing_id", entry.instructor_id),
                        ),
                    )
                )
            if entry.room_id not in dataset.classrooms:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Entry {entry.entry_id!r} references unknown "
                            f"classroom {entry.room_id!r}."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("field", "room_id"),
                            ("missing_id", entry.room_id),
                        ),
                    )
                )
            if entry.section_id not in dataset.sections:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Entry {entry.entry_id!r} references unknown "
                            f"section {entry.section_id!r}."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("field", "section_id"),
                            ("missing_id", entry.section_id),
                        ),
                    )
                )
            slot = dataset.time_slots.get(entry.slot_id)
            if slot is None:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Entry {entry.entry_id!r} references unknown "
                            f"time slot {entry.slot_id!r}."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("field", "slot_id"),
                            ("missing_id", entry.slot_id),
                        ),
                    )
                )
            elif slot.day not in working_days:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Entry {entry.entry_id!r} uses slot {slot.slot_id!r} "
                            f"on {slot.day!r}, which is outside configured working_days."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("field", "working_days"),
                            ("day", slot.day),
                            ("slot_id", slot.slot_id),
                        ),
                    )
                )
        return conflicts


class InstructorOverlapRule(ConstraintRule):
    """C-01: An instructor cannot teach two overlapping sessions simultaneously."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_INSTRUCTOR_OVERLAP

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        by_instructor: dict[str, list[TimetableEntry]] = defaultdict(list)
        for entry in timetable.entries:
            by_instructor[entry.instructor_id].append(entry)

        conflicts: list[Conflict] = []
        for instructor_id, entries in by_instructor.items():
            if len(entries) < 2:
                continue
            instructor = dataset.instructors.get(instructor_id)
            is_placeholder_warning = (
                instructor is not None
                and instructor.is_placeholder
                and dataset.policy.treat_placeholder_faculty_as_warning
            )
            for idx in range(len(entries)):
                entry_a = entries[idx]
                for jdx in range(idx + 1, len(entries)):
                    entry_b = entries[jdx]
                    if not _slots_overlap(entry_a, entry_b, dataset.time_slots):
                        continue
                    slot_a = dataset.time_slots[entry_a.slot_id]
                    slot_b = dataset.time_slots[entry_b.slot_id]
                    if is_placeholder_warning:
                        conflicts.append(
                            Conflict(
                                constraint_id=CONSTRAINT_PLACEHOLDER_WARNING,
                                message=(
                                    f"Placeholder instructor {instructor_id!r} has "
                                    f"overlapping assignments ({entry_a.entry_id} at "
                                    f"{slot_a.label}, {entry_b.entry_id} at {slot_b.label})."
                                ),
                                entry_ids=(entry_a.entry_id, entry_b.entry_id),
                                severity=ConflictSeverity.WARNING,
                                details=(
                                    ("instructor_id", instructor_id),
                                    ("slot_a", slot_a.slot_id),
                                    ("slot_b", slot_b.slot_id),
                                ),
                            )
                        )
                    else:
                        conflicts.append(
                            Conflict(
                                constraint_id=self.rule_id,
                                message=(
                                    f"Instructor {instructor_id!r} overlap between "
                                    f"{entry_a.entry_id} ({slot_a.label}) and "
                                    f"{entry_b.entry_id} ({slot_b.label})."
                                ),
                                entry_ids=(entry_a.entry_id, entry_b.entry_id),
                                severity=ConflictSeverity.ERROR,
                                details=(
                                    ("instructor_id", instructor_id),
                                    ("slot_a", slot_a.slot_id),
                                    ("slot_b", slot_b.slot_id),
                                ),
                            )
                        )
        return conflicts


class RoomOverlapRule(ConstraintRule):
    """C-02: A classroom cannot host two overlapping sessions simultaneously."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_ROOM_OVERLAP

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        by_room: dict[str, list[TimetableEntry]] = defaultdict(list)
        for entry in timetable.entries:
            by_room[entry.room_id].append(entry)

        conflicts: list[Conflict] = []
        for room_id, entries in by_room.items():
            if len(entries) < 2:
                continue
            for idx in range(len(entries)):
                entry_a = entries[idx]
                for jdx in range(idx + 1, len(entries)):
                    entry_b = entries[jdx]
                    if not _slots_overlap(entry_a, entry_b, dataset.time_slots):
                        continue
                    slot_a = dataset.time_slots[entry_a.slot_id]
                    slot_b = dataset.time_slots[entry_b.slot_id]
                    conflicts.append(
                        Conflict(
                            constraint_id=self.rule_id,
                            message=(
                                f"Classroom {room_id!r} overlap between "
                                f"{entry_a.entry_id} ({slot_a.label}) and "
                                f"{entry_b.entry_id} ({slot_b.label})."
                            ),
                            entry_ids=(entry_a.entry_id, entry_b.entry_id),
                            severity=ConflictSeverity.ERROR,
                            details=(
                                ("room_id", room_id),
                                ("slot_a", slot_a.slot_id),
                                ("slot_b", slot_b.slot_id),
                            ),
                        )
                    )
        return conflicts


class SectionOverlapRule(ConstraintRule):
    """C-03: A student section cannot attend two overlapping sessions simultaneously."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_SECTION_OVERLAP

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        by_section: dict[str, list[TimetableEntry]] = defaultdict(list)
        for entry in timetable.entries:
            by_section[entry.section_id].append(entry)

        conflicts: list[Conflict] = []
        for section_id, entries in by_section.items():
            if len(entries) < 2:
                continue
            for idx in range(len(entries)):
                entry_a = entries[idx]
                for jdx in range(idx + 1, len(entries)):
                    entry_b = entries[jdx]
                    if not _slots_overlap(entry_a, entry_b, dataset.time_slots):
                        continue
                    slot_a = dataset.time_slots[entry_a.slot_id]
                    slot_b = dataset.time_slots[entry_b.slot_id]
                    conflicts.append(
                        Conflict(
                            constraint_id=self.rule_id,
                            message=(
                                f"Section {section_id!r} overlap between "
                                f"{entry_a.entry_id} ({slot_a.label}) and "
                                f"{entry_b.entry_id} ({slot_b.label})."
                            ),
                            entry_ids=(entry_a.entry_id, entry_b.entry_id),
                            severity=ConflictSeverity.ERROR,
                            details=(
                                ("section_id", section_id),
                                ("slot_a", slot_a.slot_id),
                                ("slot_b", slot_b.slot_id),
                            ),
                        )
                    )
        return conflicts


class InstructorAvailabilityRule(ConstraintRule):
    """C-04: Instructor must be available during the assigned time slot."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_INSTRUCTOR_AVAILABILITY

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        conflicts: list[Conflict] = []
        for entry in timetable.entries:
            instructor = dataset.instructors.get(entry.instructor_id)
            if instructor is None:
                continue
            if not instructor.is_available_at(entry.slot_id):
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Instructor {instructor.instructor_id!r} is unavailable "
                            f"at slot {entry.slot_id!r} (entry {entry.entry_id!r})."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("instructor_id", instructor.instructor_id),
                            ("slot_id", entry.slot_id),
                        ),
                    )
                )
        return conflicts


class RoomCapacityRule(ConstraintRule):
    """C-05: Classroom capacity must be greater than or equal to section size."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_ROOM_CAPACITY

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        conflicts: list[Conflict] = []
        for entry in timetable.entries:
            classroom = dataset.classrooms.get(entry.room_id)
            section = dataset.sections.get(entry.section_id)
            if classroom is None or section is None:
                continue
            if not classroom.fits_section(section.size):
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Room {classroom.room_id!r} capacity ({classroom.capacity}) "
                            f"is less than section {section.section_id!r} size "
                            f"({section.size}) for entry {entry.entry_id!r}."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("room_id", classroom.room_id),
                            ("capacity", str(classroom.capacity)),
                            ("section_id", section.section_id),
                            ("section_size", str(section.size)),
                        ),
                    )
                )
        return conflicts


class RoomTypeRule(ConstraintRule):
    """C-06: Room type must match course lab vs. lecture policy requirements."""

    @property
    def rule_id(self) -> str:
        return CONSTRAINT_ROOM_TYPE

    def check(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        _require_timetable_and_dataset(timetable, dataset)
        strict_sep = dataset.policy.strict_lecture_room_separation
        conflicts: list[Conflict] = []
        for entry in timetable.entries:
            course = dataset.courses.get(entry.course_id)
            classroom = dataset.classrooms.get(entry.room_id)
            if course is None or classroom is None:
                continue
            if course.requires_lab and not classroom.room_type.is_lab:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Lab course {course.course_id!r} cannot be assigned to "
                            f"non-lab room {classroom.room_id!r} ({classroom.room_type.value})."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("course_id", course.course_id),
                            ("room_id", classroom.room_id),
                            ("room_type", classroom.room_type.value),
                            ("requires_lab", "true"),
                        ),
                    )
                )
            elif strict_sep and not course.requires_lab and classroom.room_type.is_lab:
                conflicts.append(
                    Conflict(
                        constraint_id=self.rule_id,
                        message=(
                            f"Lecture course {course.course_id!r} cannot use lab room "
                            f"{classroom.room_id!r} ({classroom.room_type.value}) "
                            f"under strict_lecture_room_separation policy."
                        ),
                        entry_ids=(entry.entry_id,),
                        severity=ConflictSeverity.ERROR,
                        details=(
                            ("course_id", course.course_id),
                            ("room_id", classroom.room_id),
                            ("room_type", classroom.room_type.value),
                            ("strict_lecture_room_separation", "true"),
                        ),
                    )
                )
        return conflicts


def _default_rules() -> tuple[ConstraintRule, ...]:
    """Return the canonical ordered tuple of deterministic hard/warning rules."""
    return (
        DuplicateEntryRule(),
        ReferentialIntegrityRule(),
        InstructorOverlapRule(),
        RoomOverlapRule(),
        SectionOverlapRule(),
        InstructorAvailabilityRule(),
        RoomCapacityRule(),
        RoomTypeRule(),
    )


def _slot_hour_units(slot: TimeSlot) -> int:
    """Convert slot duration into integer hour units (1 for 55-60m, 3 for 175m lab)."""
    return max(1, round(slot.duration_minutes / 60.0))


def _score_day_slots(slots: Sequence[TimeSlot]) -> tuple[int, int]:
    """Purely compute ``(idle_gap_minutes, max_consecutive_hours)`` for one day group."""
    if not slots:
        return (0, 0)
    ordered = sorted(
        slots,
        key=lambda s: (s.start_minutes, s.end_minutes, s.slot_id),
    )

    def _step(
        state: tuple[int, int, int, int, str],
        slot: TimeSlot,
    ) -> tuple[int, int, int, int, str]:
        gap_total, max_chain, cur_chain, prev_end, prev_slot_id = state
        if prev_end < 0:
            hours = _slot_hour_units(slot)
            return (0, hours, hours, slot.end_minutes, slot.slot_id)
        if slot.slot_id == prev_slot_id:
            return (gap_total, max_chain, cur_chain, prev_end, prev_slot_id)
        gap = max(0, slot.start_minutes - prev_end)
        new_gap = gap_total + gap
        hours = _slot_hour_units(slot)
        if slot.start_minutes >= prev_end and gap <= _MAX_CONSECUTIVE_TRANSITION_MINUTES:
            new_chain = cur_chain + hours
        else:
            new_chain = hours
        new_max = max(max_chain, new_chain)
        new_end = max(prev_end, slot.end_minutes)
        return (new_gap, new_max, new_chain, new_end, slot.slot_id)

    total_gap, max_consec, _, _, _ = reduce(
        _step,
        ordered,
        (0, 0, 0, -1, ""),
    )
    return (total_gap, max_consec)


def _group_slots_by(
    pairs: Iterable[tuple[str, TimeSlot]],
) -> dict[tuple[str, str], list[TimeSlot]]:
    """Purely group ``(entity_id, slot)`` pairs by ``(entity_id, slot.day)``."""
    grouped: dict[tuple[str, str], list[TimeSlot]] = {}
    for entity_id, slot in pairs:
        grouped.setdefault((entity_id, slot.day), []).append(slot)
    return grouped


class ConstraintValidator:
    """Pluggable deterministic constraint validator and soft-constraint scorer."""

    def __init__(self, rules: Sequence[ConstraintRule] | None = None) -> None:
        if rules is None:
            self._rules: tuple[ConstraintRule, ...] = _default_rules()
        else:
            validated: list[ConstraintRule] = []
            for idx, rule in enumerate(rules):
                if not isinstance(rule, ConstraintRule):
                    raise TypeError(
                        f"rules[{idx}] must be a ConstraintRule, "
                        f"got {type(rule).__name__}."
                    )
                validated.append(rule)
            self._rules = tuple(validated)

    @property
    def rules(self) -> tuple[ConstraintRule, ...]:
        """Return the immutable tuple of configured constraint rules."""
        return self._rules

    def validate_timetable(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> list[Conflict]:
        """Evaluate ALL rules against ``timetable`` without short-circuiting."""
        _require_timetable_and_dataset(timetable, dataset)
        conflicts: list[Conflict] = []
        for rule in self._rules:
            conflicts.extend(rule.check(timetable, dataset))
        return conflicts

    def validate_candidate_entry(
        self,
        candidate: TimetableEntry,
        timetable: Timetable,
        dataset: ScheduleDataset,
        exclude_entry_id: str | None = None,
    ) -> list[Conflict]:
        """Validate ``candidate`` against ``timetable`` (optionally excluding an ID)."""
        if not isinstance(candidate, TimetableEntry):
            raise TypeError(
                f"candidate must be a TimetableEntry, got {type(candidate).__name__}."
            )
        _require_timetable_and_dataset(timetable, dataset)
        if exclude_entry_id is not None and not isinstance(exclude_entry_id, str):
            raise TypeError(
                "exclude_entry_id must be a string or None, "
                f"got {type(exclude_entry_id).__name__}."
            )

        filtered_entries = [
            entry
            for entry in timetable.entries
            if exclude_entry_id is None or entry.entry_id != exclude_entry_id
        ]
        filtered_entries.append(candidate)
        trial = Timetable(
            timetable_id=timetable.timetable_id,
            entries=filtered_entries,
            status=timetable.status,
            term=timetable.term,
        )
        all_conflicts = self.validate_timetable(trial, dataset)
        return [
            conflict
            for conflict in all_conflicts
            if not conflict.entry_ids or candidate.entry_id in conflict.entry_ids
        ]

    def build_occupancy_matrix(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> SparseOccupancyMatrix:
        """Build a ``SparseOccupancyMatrix`` ADT snapshot for ``timetable``."""
        _require_timetable_and_dataset(timetable, dataset)
        return SparseOccupancyMatrix.from_timetable(timetable, dataset)

    def is_valid(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> bool:
        """Return ``True`` iff zero ``ConflictSeverity.ERROR`` conflicts exist."""
        _require_timetable_and_dataset(timetable, dataset)
        conflicts = self.validate_timetable(timetable, dataset)
        return not any(conflict.is_error for conflict in conflicts)

    def score_soft_constraints(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> SoftMetrics:
        """Purely compute deterministic soft-constraint quality metrics (Lab 04)."""
        _require_timetable_and_dataset(timetable, dataset)
        slots = dataset.time_slots
        resolved_entries: tuple[tuple[TimetableEntry, TimeSlot], ...] = tuple(
            map(
                lambda e: (e, slots[e.slot_id]),
                filter(lambda e: e.slot_id in slots, timetable.entries),
            )
        )

        section_groups = _group_slots_by(
            map(lambda pair: (pair[0].section_id, pair[1]), resolved_entries)
        )
        instructor_groups = _group_slots_by(
            map(lambda pair: (pair[0].instructor_id, pair[1]), resolved_entries)
        )

        section_scores = tuple(map(_score_day_slots, section_groups.values()))
        instructor_scores = tuple(map(_score_day_slots, instructor_groups.values()))

        student_gap_minutes = reduce(
            lambda acc, item: acc + item[0], section_scores, 0
        )
        instructor_gap_minutes = reduce(
            lambda acc, item: acc + item[0], instructor_scores, 0
        )
        max_consecutive_hours = reduce(
            lambda acc, item: max(acc, item[1]),
            section_scores + instructor_scores,
            0,
        )

        policy = dataset.policy
        jummah_violations = len(
            tuple(
                filter(
                    lambda pair: policy.avoid_friday_jummah
                    and policy.overlaps_jummah(pair[1]),
                    resolved_entries,
                )
            )
        )

        instructors = dataset.instructors
        preference_matches = len(
            tuple(
                filter(
                    lambda pair: pair[0].instructor_id in instructors
                    and instructors[pair[0].instructor_id].prefers_slot(pair[0].slot_id),
                    resolved_entries,
                )
            )
        )

        total_room_slots = len(dataset.classrooms) * len(dataset.time_slots)
        if total_room_slots > 0:
            occupied_pairs = len(
                set(
                    map(
                        lambda e: (e.room_id, e.slot_id),
                        timetable.entries,
                    )
                )
            )
            room_utilization_ratio = min(1.0, occupied_pairs / total_room_slots)
        else:
            room_utilization_ratio = 0.0

        total_score = (
            1000.0
            - (0.5 * float(student_gap_minutes + instructor_gap_minutes))
            - (100.0 * float(jummah_violations))
            + (25.0 * float(preference_matches))
            - (10.0 * float(max(0, max_consecutive_hours - 3)))
            + (50.0 * room_utilization_ratio)
        )

        return SoftMetrics(
            total_score=total_score,
            student_gap_minutes=student_gap_minutes,
            instructor_gap_minutes=instructor_gap_minutes,
            jummah_violations=jummah_violations,
            preference_matches=preference_matches,
            max_consecutive_hours=max_consecutive_hours,
            room_utilization_ratio=room_utilization_ratio,
        )


__all__ = [
    "ConstraintRule",
    "ConstraintValidator",
    "DuplicateEntryRule",
    "InstructorAvailabilityRule",
    "InstructorOverlapRule",
    "ReferentialIntegrityRule",
    "RoomCapacityRule",
    "RoomOverlapRule",
    "RoomTypeRule",
    "SectionOverlapRule",
]
