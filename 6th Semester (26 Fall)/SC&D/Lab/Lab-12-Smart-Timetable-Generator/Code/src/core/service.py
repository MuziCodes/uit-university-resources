"""SchedulerService Facade, Command implementations, and Observer interface.

Implements the Application Layer Facade, SDA Command + Undo/Redo integration,
Observer notifications, and clone-before-commit validation invariance required
by ``PROJECT.md`` Section 2 (FR-05, FR-06, FR-07, FR-08).

Zero GUI, network, or ``assert`` statements are permitted in this module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from src.models.adts import TimetableCommand, TimetableUndoRedo
from src.models.config import (
    CONSTRAINT_INSTRUCTOR_AVAILABILITY,
    CONSTRAINT_INSTRUCTOR_OVERLAP,
    CONSTRAINT_REFERENTIAL_INTEGRITY,
    CONSTRAINT_ROOM_CAPACITY,
    CONSTRAINT_ROOM_OVERLAP,
    CONSTRAINT_ROOM_TYPE,
    CONSTRAINT_SECTION_OVERLAP,
    WEEKDAYS_ORDER,
)
from src.models.entities import (
    Conflict,
    ScheduleDataset,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)
from src.models.errors import (
    AvailabilityError,
    CapacityError,
    ConflictError,
    EntityNotFoundError,
    ReferentialIntegrityError,
    RoomTypeError,
    ValidationError,
)

from .scheduler import (
    CSPBacktrackingStrategy,
    GenerationResult,
    GreedyHeuristicStrategy,
    SchedulingStrategy,
    SimulatedAnnealingOptimizer,
)
from .validator import ConstraintValidator

_DAY_INDEX: dict[str, int] = {day: idx for idx, day in enumerate(WEEKDAYS_ORDER)}


class TimetableObserver(ABC):
    """Abstract Observer notified whenever the active timetable changes."""

    @abstractmethod
    def on_timetable_changed(self, timetable: Timetable, event: str) -> None:
        """Handle a timetable state mutation notification."""


def _raise_specific_validation_error(conflicts: list[Conflict]) -> None:
    """Raise the most specific ``ValidationError`` subclass for ``conflicts``."""
    errors = [conflict for conflict in conflicts if conflict.is_error]
    target = errors if errors else conflicts
    first_code = target[0].constraint_id if target else ""
    if first_code in (
        CONSTRAINT_INSTRUCTOR_OVERLAP,
        CONSTRAINT_ROOM_OVERLAP,
        CONSTRAINT_SECTION_OVERLAP,
    ):
        raise ConflictError(conflicts=target)
    if first_code == CONSTRAINT_INSTRUCTOR_AVAILABILITY:
        raise AvailabilityError(conflicts=target)
    if first_code == CONSTRAINT_ROOM_CAPACITY:
        raise CapacityError(conflicts=target)
    if first_code == CONSTRAINT_ROOM_TYPE:
        raise RoomTypeError(conflicts=target)
    if first_code == CONSTRAINT_REFERENTIAL_INTEGRITY:
        raise ReferentialIntegrityError(conflicts=target)
    raise ValidationError(conflicts=target)


class EditEntryCommand(TimetableCommand):
    """Reversible command updating slot, room, and/or instructor of an entry."""

    def __init__(
        self,
        timetable: Timetable,
        entry_id: str,
        *,
        new_slot_id: str | None = None,
        new_room_id: str | None = None,
        new_instructor_id: str | None = None,
        description: str = "",
    ) -> None:
        if not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable, got {type(timetable).__name__}."
            )
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("entry_id must be a non-empty string.")
        super().__init__(description or f"Edit entry {entry_id}")
        self._timetable = timetable
        self._entry_id = entry_id.strip()
        self._new_slot_id = new_slot_id
        self._new_room_id = new_room_id
        self._new_instructor_id = new_instructor_id
        self._before_entry: TimetableEntry | None = None
        self._before_status: TimetableStatus | None = None

    def execute(self) -> TimetableEntry:
        idx = -1
        current: TimetableEntry | None = None
        for pos, entry in enumerate(self._timetable.entries):
            if entry.entry_id == self._entry_id:
                idx = pos
                current = entry
                break
        if current is None:
            raise EntityNotFoundError(
                f"TimetableEntry {self._entry_id!r} not found.",
                entity_type="TimetableEntry",
                entity_id=self._entry_id,
            )
        if self._before_entry is None:
            self._before_entry = current.clone()
            self._before_status = self._timetable.status

        updated = TimetableEntry(
            entry_id=current.entry_id,
            course_id=current.course_id,
            instructor_id=(
                self._new_instructor_id
                if self._new_instructor_id is not None
                else current.instructor_id
            ),
            room_id=(
                self._new_room_id
                if self._new_room_id is not None
                else current.room_id
            ),
            section_id=current.section_id,
            slot_id=(
                self._new_slot_id
                if self._new_slot_id is not None
                else current.slot_id
            ),
        )
        self._timetable.entries[idx] = updated
        if self._timetable.status == TimetableStatus.INVALID:
            self._timetable.status = TimetableStatus.DRAFT
        return updated

    def undo(self) -> TimetableEntry:
        if self._before_entry is None:
            raise EntityNotFoundError(
                f"No snapshot available to undo edit for {self._entry_id!r}.",
                entity_type="TimetableEntry",
                entity_id=self._entry_id,
            )
        for pos, entry in enumerate(self._timetable.entries):
            if entry.entry_id == self._entry_id:
                restored = self._before_entry.clone()
                self._timetable.entries[pos] = restored
                if self._before_status is not None:
                    self._timetable.status = self._before_status
                return restored
        raise EntityNotFoundError(
            f"TimetableEntry {self._entry_id!r} not found during undo.",
            entity_type="TimetableEntry",
            entity_id=self._entry_id,
        )


class AddEntryCommand(TimetableCommand):
    """Reversible command appending a new ``TimetableEntry``."""

    def __init__(
        self,
        timetable: Timetable,
        entry: TimetableEntry,
        description: str = "",
    ) -> None:
        if not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable, got {type(timetable).__name__}."
            )
        if not isinstance(entry, TimetableEntry):
            raise TypeError(
                f"entry must be a TimetableEntry, got {type(entry).__name__}."
            )
        super().__init__(description or f"Add entry {entry.entry_id}")
        self._timetable = timetable
        self._entry = entry.clone()
        self._before_status: TimetableStatus | None = None

    def execute(self) -> TimetableEntry:
        if self._before_status is None:
            self._before_status = self._timetable.status
        added = self._entry.clone()
        self._timetable.entries.append(added)
        if self._timetable.status == TimetableStatus.INVALID:
            self._timetable.status = TimetableStatus.DRAFT
        return added

    def undo(self) -> TimetableEntry:
        for pos in range(len(self._timetable.entries) - 1, -1, -1):
            if self._timetable.entries[pos].entry_id == self._entry.entry_id:
                removed = self._timetable.entries.pop(pos)
                if self._before_status is not None:
                    self._timetable.status = self._before_status
                return removed
        raise EntityNotFoundError(
            f"TimetableEntry {self._entry.entry_id!r} not found during undo.",
            entity_type="TimetableEntry",
            entity_id=self._entry.entry_id,
        )


class RemoveEntryCommand(TimetableCommand):
    """Reversible command removing an existing ``TimetableEntry``."""

    def __init__(
        self,
        timetable: Timetable,
        entry_id: str,
        description: str = "",
    ) -> None:
        if not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable, got {type(timetable).__name__}."
            )
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("entry_id must be a non-empty string.")
        super().__init__(description or f"Remove entry {entry_id}")
        self._timetable = timetable
        self._entry_id = entry_id.strip()
        self._removed_entry: TimetableEntry | None = None
        self._removed_index: int = -1
        self._before_status: TimetableStatus | None = None

    def execute(self) -> TimetableEntry:
        for pos, entry in enumerate(self._timetable.entries):
            if entry.entry_id == self._entry_id:
                if self._removed_entry is None:
                    self._removed_entry = entry.clone()
                    self._removed_index = pos
                    self._before_status = self._timetable.status
                return self._timetable.entries.pop(pos)
        raise EntityNotFoundError(
            f"TimetableEntry {self._entry_id!r} not found.",
            entity_type="TimetableEntry",
            entity_id=self._entry_id,
        )

    def undo(self) -> TimetableEntry:
        if self._removed_entry is None:
            raise EntityNotFoundError(
                f"No snapshot available to undo removal of {self._entry_id!r}.",
                entity_type="TimetableEntry",
                entity_id=self._entry_id,
            )
        restored = self._removed_entry.clone()
        insert_pos = min(max(0, self._removed_index), len(self._timetable.entries))
        self._timetable.entries.insert(insert_pos, restored)
        if self._before_status is not None:
            self._timetable.status = self._before_status
        return restored


class ReplaceTimetableCommand(TimetableCommand):
    """Reversible command replacing the active timetable on ``SchedulerService``."""

    def __init__(
        self,
        service: SchedulerService,
        new_timetable: Timetable,
        description: str = "",
    ) -> None:
        if not isinstance(service, SchedulerService):
            raise TypeError(
                f"service must be a SchedulerService, got {type(service).__name__}."
            )
        if not isinstance(new_timetable, Timetable):
            raise TypeError(
                f"new_timetable must be a Timetable, got {type(new_timetable).__name__}."
            )
        super().__init__(description or f"Replace timetable ({new_timetable.timetable_id})")
        self._service = service
        self._new_timetable = new_timetable.clone()
        self._previous_timetable: Timetable | None = None

    def execute(self) -> Timetable:
        if self._previous_timetable is None:
            self._previous_timetable = self._service.timetable.clone()
        applied = self._new_timetable.clone()
        self._service.timetable = applied
        return applied

    def undo(self) -> Timetable:
        if self._previous_timetable is None:
            raise EntityNotFoundError(
                "No previous timetable snapshot available for undo.",
                entity_type="Timetable",
                entity_id=self._service.timetable.timetable_id,
            )
        restored = self._previous_timetable.clone()
        self._service.timetable = restored
        return restored


class SchedulerService:
    """Application Layer Facade orchestrating validation, generation, edits, and undo."""

    def __init__(
        self,
        dataset: ScheduleDataset,
        timetable: Timetable | None = None,
        validator: ConstraintValidator | None = None,
        undo_redo: TimetableUndoRedo | None = None,
    ) -> None:
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError(
                f"dataset must be a ScheduleDataset, got {type(dataset).__name__}."
            )
        if timetable is not None and not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable or None, got {type(timetable).__name__}."
            )
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        if undo_redo is not None and not isinstance(undo_redo, TimetableUndoRedo):
            raise TypeError(
                "undo_redo must be a TimetableUndoRedo or None, "
                f"got {type(undo_redo).__name__}."
            )

        self.dataset: ScheduleDataset = dataset
        self.timetable: Timetable = (
            timetable
            if timetable is not None
            else Timetable(
                timetable_id="tt-active",
                entries=[],
                status=TimetableStatus.DRAFT,
            )
        )
        self.validator: ConstraintValidator = (
            validator if validator is not None else ConstraintValidator()
        )
        self.undo_redo: TimetableUndoRedo = (
            undo_redo if undo_redo is not None else TimetableUndoRedo()
        )
        self.observers: list[TimetableObserver] = []

    def add_observer(self, observer: TimetableObserver) -> None:
        """Register a ``TimetableObserver`` if not already subscribed."""
        if not isinstance(observer, TimetableObserver):
            raise TypeError(
                f"observer must be a TimetableObserver, got {type(observer).__name__}."
            )
        if observer not in self.observers:
            self.observers.append(observer)

    def remove_observer(self, observer: TimetableObserver) -> None:
        """Unsubscribe a previously registered ``TimetableObserver``."""
        if observer in self.observers:
            self.observers.remove(observer)

    def notify_observers(self, event: str = "changed") -> None:
        """Notify all registered observers with current timetable and event name."""
        for observer in list(self.observers):
            observer.on_timetable_changed(self.timetable, event)

    def _resolve_strategy(self, strategy: str) -> tuple[SchedulingStrategy, bool]:
        if not isinstance(strategy, str):
            raise TypeError(
                f"strategy must be a string, got {type(strategy).__name__}."
            )
        normalized = strategy.strip().lower()
        if normalized in ("csp", "csp_backtracking"):
            return CSPBacktrackingStrategy(validator=self.validator), False
        if normalized in ("greedy", "greedy_heuristic"):
            return GreedyHeuristicStrategy(validator=self.validator), False
        if normalized in ("csp_opt", "sa", "simulated_annealing"):
            return SimulatedAnnealingOptimizer(validator=self.validator), False
        raise ValueError(
            f"Unknown scheduling strategy {strategy!r}. "
            "Expected one of: 'csp', 'greedy', 'csp_opt', 'sa'."
        )

    def generate(
        self,
        strategy: str = "csp",
        optimize: bool = False,
        seed: int | None = None,
    ) -> GenerationResult:
        """Generate a timetable using the selected strategy and update state."""
        if type(optimize) is not bool:
            raise TypeError(
                f"optimize must be a bool, got {type(optimize).__name__}."
            )
        strat_obj, _ = self._resolve_strategy(strategy)
        result = strat_obj.generate(self.dataset, seed=seed)

        if optimize and result.success and not isinstance(
            strat_obj, SimulatedAnnealingOptimizer
        ):
            sa = SimulatedAnnealingOptimizer(validator=self.validator)
            opt_tt, proposals, before_m, after_m = sa.optimize(
                result.timetable,
                self.dataset,
                max_iterations=500,
                seed=seed,
            )
            opt_conflicts = tuple(
                self.validator.validate_timetable(opt_tt, self.dataset)
            )
            result = GenerationResult(
                success=True,
                timetable=opt_tt,
                conflicts=opt_conflicts,
                unscheduled_course_ids=(),
                diagnostics=result.diagnostics
                + (
                    f"Simulated Annealing optimization applied {len(proposals)} move(s) "
                    f"({before_m.total_score:.2f} -> {after_m.total_score:.2f}).",
                ),
                metrics=after_m,
                strategy_name=f"{result.strategy_name}+sa",
                elapsed_ms=result.elapsed_ms,
            )

        if result.success:
            cmd = ReplaceTimetableCommand(
                self,
                result.timetable,
                description=f"Generate timetable ({result.strategy_name})",
            )
            self.undo_redo.execute(cmd)
            self.notify_observers("generated")
        elif self.timetable.status != TimetableStatus.APPROVED:
            cmd = ReplaceTimetableCommand(
                self,
                result.timetable,
                description=f"Failed generation ({result.strategy_name})",
            )
            self.undo_redo.execute(cmd)
            self.notify_observers("generation_failed")

        return result

    def edit_entry(
        self,
        entry_id: str,
        new_slot_id: str | None = None,
        new_room_id: str | None = None,
        new_instructor_id: str | None = None,
    ) -> TimetableEntry:
        """Validate edit on a cloned timetable and commit atomically via Undo/Redo."""
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("entry_id must be a non-empty string.")
        clean_id = entry_id.strip()

        cloned = self.timetable.clone()
        target = cloned.get_entry(clean_id)
        if target is None:
            raise EntityNotFoundError(
                f"TimetableEntry {clean_id!r} not found.",
                entity_type="TimetableEntry",
                entity_id=clean_id,
            )

        if new_slot_id is not None and (
            not isinstance(new_slot_id, str) or not new_slot_id.strip()
        ):
            raise ValueError("new_slot_id must be a non-empty string or None.")
        if new_room_id is not None and (
            not isinstance(new_room_id, str) or not new_room_id.strip()
        ):
            raise ValueError("new_room_id must be a non-empty string or None.")
        if new_instructor_id is not None and (
            not isinstance(new_instructor_id, str) or not new_instructor_id.strip()
        ):
            raise ValueError("new_instructor_id must be a non-empty string or None.")

        candidate = TimetableEntry(
            entry_id=target.entry_id,
            course_id=target.course_id,
            instructor_id=(
                new_instructor_id.strip()
                if new_instructor_id is not None
                else target.instructor_id
            ),
            room_id=(
                new_room_id.strip()
                if new_room_id is not None
                else target.room_id
            ),
            section_id=target.section_id,
            slot_id=(
                new_slot_id.strip()
                if new_slot_id is not None
                else target.slot_id
            ),
        )
        conflicts = self.validator.validate_candidate_entry(
            candidate,
            cloned,
            self.dataset,
            exclude_entry_id=clean_id,
        )
        errors = [conflict for conflict in conflicts if conflict.is_error]
        if errors:
            _raise_specific_validation_error(errors)

        cmd = EditEntryCommand(
            self.timetable,
            clean_id,
            new_slot_id=candidate.slot_id,
            new_room_id=candidate.room_id,
            new_instructor_id=candidate.instructor_id,
        )
        updated: TimetableEntry = self.undo_redo.execute(cmd)
        self.notify_observers("edited")
        return updated

    def add_entry(self, entry: TimetableEntry) -> TimetableEntry:
        """Validate ``entry`` on a cloned timetable and add via Undo/Redo."""
        if not isinstance(entry, TimetableEntry):
            raise TypeError(
                f"entry must be a TimetableEntry, got {type(entry).__name__}."
            )
        cloned = self.timetable.clone()
        conflicts = self.validator.validate_candidate_entry(
            entry,
            cloned,
            self.dataset,
            exclude_entry_id=None,
        )
        errors = [conflict for conflict in conflicts if conflict.is_error]
        if errors:
            _raise_specific_validation_error(errors)

        cmd = AddEntryCommand(self.timetable, entry)
        added: TimetableEntry = self.undo_redo.execute(cmd)
        self.notify_observers("added")
        return added

    def remove_entry(self, entry_id: str) -> TimetableEntry:
        """Remove an existing entry by ID via Undo/Redo."""
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("entry_id must be a non-empty string.")
        clean_id = entry_id.strip()
        if self.timetable.get_entry(clean_id) is None:
            raise EntityNotFoundError(
                f"TimetableEntry {clean_id!r} not found.",
                entity_type="TimetableEntry",
                entity_id=clean_id,
            )
        cmd = RemoveEntryCommand(self.timetable, clean_id)
        removed: TimetableEntry = self.undo_redo.execute(cmd)
        self.notify_observers("removed")
        return removed

    def approve_timetable(self) -> Timetable:
        """Validate active timetable and transition status to ``APPROVED``."""
        conflicts = self.validator.validate_timetable(self.timetable, self.dataset)
        errors = [conflict for conflict in conflicts if conflict.is_error]
        if errors:
            _raise_specific_validation_error(errors)
        self.timetable.status = TimetableStatus.APPROVED
        self.notify_observers("approved")
        return self.timetable

    def undo(self) -> bool:
        """Undo the most recent command and notify observers if changed."""
        changed = self.undo_redo.undo()
        if changed:
            self.notify_observers("undo")
        return changed

    def redo(self) -> bool:
        """Redo the most recently undone command and notify observers if changed."""
        changed = self.undo_redo.redo()
        if changed:
            self.notify_observers("redo")
        return changed

    def filter_entries(
        self,
        section_id: str | None = None,
        instructor_id: str | None = None,
        room_id: str | None = None,
        day: str | None = None,
    ) -> list[TimetableEntry]:
        """Return defensive copies of matching entries sorted chronologically."""
        slots = self.dataset.time_slots
        results: list[TimetableEntry] = []
        for entry in self.timetable.entries:
            if section_id is not None and entry.section_id != section_id:
                continue
            if instructor_id is not None and entry.instructor_id != instructor_id:
                continue
            if room_id is not None and entry.room_id != room_id:
                continue
            slot = slots.get(entry.slot_id)
            if day is not None and (slot is None or slot.day != day):
                continue
            results.append(entry.clone())

        def _sort_key(entry: TimetableEntry) -> tuple[int, int, int, str]:
            slot = slots.get(entry.slot_id)
            if slot is None:
                return (len(WEEKDAYS_ORDER), 10**6, 10**6, entry.entry_id)
            return (
                _DAY_INDEX.get(slot.day, len(WEEKDAYS_ORDER)),
                slot.start_minutes,
                slot.end_minutes,
                entry.entry_id,
            )

        results.sort(key=_sort_key)
        return results


__all__ = [
    "AddEntryCommand",
    "EditEntryCommand",
    "RemoveEntryCommand",
    "ReplaceTimetableCommand",
    "SchedulerService",
    "TimetableObserver",
]
