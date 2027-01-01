"""Formal Abstract Data Types (ADTs) for timetable occupancy and edit history.

Follows the SDC Lab 08 ADT design taxonomy (Creators, Mutators, Observers,
Producers) with strict type/bounds/finiteness guards:

- ``SparseOccupancyMatrix``: COO-backed sparse resource-by-slot occupancy matrix
  supporting exact 24-hour interval overlap checks (including 3-hour UIT labs
  overlapping 55-minute lectures) and multi-entry collision preservation.
- ``TimetableCommand``: Abstract Command interface for reversible edits.
- ``TimetableUndoRedo``: Exception-safe dual-stack Undo/Redo ADT.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import copy
import math
from typing import Any, Final

from .config import WEEKDAYS_ORDER
from .entities import (
    ScheduleDataset,
    TimeSlot,
    Timetable,
    TimetableEntry,
)

_VALID_RESOURCE_KINDS: Final[frozenset[str]] = frozenset(
    {"room", "instructor", "section"}
)


def _validate_dimension(value: int, label: str) -> int:
    """Validate positive integer matrix dimension, rejecting ``bool``."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer.")
    if value <= 0:
        raise ValueError(f"{label} must be greater than zero.")
    return value


def _validate_coords(row: int, col: int, max_rows: int, max_cols: int) -> None:
    """Validate 0-based matrix coordinates without negative wrap-around."""
    if isinstance(row, bool) or not isinstance(row, int):
        raise TypeError("row index must be an integer.")
    if isinstance(col, bool) or not isinstance(col, int):
        raise TypeError("col index must be an integer.")
    if not (0 <= row < max_rows and 0 <= col < max_cols):
        raise IndexError(
            f"Coordinates ({row}, {col}) out of bounds for "
            f"{max_rows}x{max_cols} SparseOccupancyMatrix."
        )


def _validate_cell_value(value: Any) -> Any:
    """Reject non-finite float payloads (``NaN``, ``Inf``, ``-Inf``)."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Cell value must be finite (not NaN or Inf).")
    return value


def _extract_entry_ids(cell_value: Any) -> list[str]:
    """Normalize a non-``None`` cell payload into a list of entry ID strings."""
    if isinstance(cell_value, str):
        return [cell_value]
    if isinstance(cell_value, TimetableEntry):
        return [cell_value.entry_id]
    if isinstance(cell_value, (list, tuple)):
        extracted: list[str] = []
        for item in cell_value:
            if isinstance(item, TimetableEntry):
                extracted.append(item.entry_id)
            elif isinstance(item, str):
                extracted.append(item)
            else:
                extracted.append(str(item))
        return extracted
    return [str(cell_value)]


class SparseOccupancyMatrix:
    """Sparse 2D occupancy matrix ADT for timetable resource/slot indexing.

    Formal Lab 08 ADT Operations:
    - **Creators**: ``__init__``, ``from_timetable``
    - **Mutators**: ``set``, ``clear``
    - **Observers**: ``rows``, ``cols``, ``shape``, ``get``, ``non_zero_count``,
      ``density``, ``has_conflict``, ``row_index``, ``col_index``, ``to_coo``,
      ``occupied_entries``
    - **Producers**: ``transpose``, ``copy``
    """

    ROOM_PREFIX: Final[str] = "room:"
    INSTRUCTOR_PREFIX: Final[str] = "instructor:"
    SECTION_PREFIX: Final[str] = "section:"

    def __init__(self, rows: int, cols: int) -> None:
        """Creator: initialize an empty ``rows x cols`` sparse matrix."""
        valid_rows = _validate_dimension(rows, "rows")
        valid_cols = _validate_dimension(cols, "cols")
        self._rows: int = valid_rows
        self._cols: int = valid_cols
        self._cells: dict[tuple[int, int], Any] = {}
        self._row_occupied_cols: dict[int, set[int]] = {}
        self._row_keys: dict[str, int] = {}
        self._row_labels: list[str] = []
        self._col_keys: dict[str, int] = {}
        self._col_labels: list[str] = []
        self._slots_by_id: dict[str, TimeSlot] = {}

    @staticmethod
    def make_resource_key(kind: str, resource_id: str) -> str:
        """Build a canonical namespaced key (e.g., ``'room:R-101'``)."""
        if not isinstance(kind, str):
            raise TypeError("kind must be a string.")
        cleaned_kind = kind.strip()
        if cleaned_kind not in _VALID_RESOURCE_KINDS:
            raise ValueError(
                f"kind must be one of {sorted(_VALID_RESOURCE_KINDS)}, got {kind!r}."
            )
        if not isinstance(resource_id, str):
            raise TypeError("resource_id must be a string.")
        cleaned_id = resource_id.strip()
        if not cleaned_id:
            raise ValueError("resource_id must be a non-empty string.")
        return f"{cleaned_kind}:{cleaned_id}"

    @classmethod
    def from_timetable(
        cls,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> SparseOccupancyMatrix:
        """Creator: build a domain-backed occupancy matrix from a timetable & dataset.

        Indexes rooms, instructors, and student sections under canonical prefixed
        row keys (``room:<id>``, ``instructor:<id>``, ``section:<id>``) and preserves
        all colliding entry IDs in each cell as ``list[str]``. Safely handles empty
        timetables and empty datasets without crashing.
        """
        if not isinstance(timetable, Timetable):
            raise TypeError("timetable must be a Timetable instance.")
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset instance.")

        room_keys = {
            f"{cls.ROOM_PREFIX}{rid}" for rid in dataset.classrooms
        } | {f"{cls.ROOM_PREFIX}{entry.room_id}" for entry in timetable.entries}
        inst_keys = {
            f"{cls.INSTRUCTOR_PREFIX}{iid}" for iid in dataset.instructors
        } | {
            f"{cls.INSTRUCTOR_PREFIX}{entry.instructor_id}"
            for entry in timetable.entries
        }
        sec_keys = {
            f"{cls.SECTION_PREFIX}{sid}" for sid in dataset.sections
        } | {f"{cls.SECTION_PREFIX}{entry.section_id}" for entry in timetable.entries}
        row_labels = sorted(room_keys) + sorted(inst_keys) + sorted(sec_keys)

        day_rank = {day: idx for idx, day in enumerate(WEEKDAYS_ORDER)}
        known_slot_ids = [
            slot.slot_id
            for slot in sorted(
                dataset.time_slots.values(),
                key=lambda s: (
                    day_rank.get(s.day, len(WEEKDAYS_ORDER)),
                    s.start_minutes,
                    s.end_minutes,
                    s.slot_id,
                ),
            )
        ]
        known_set = set(known_slot_ids)
        orphan_slot_ids = sorted(
            {
                entry.slot_id
                for entry in timetable.entries
                if entry.slot_id not in known_set
            }
        )
        col_labels = known_slot_ids + orphan_slot_ids

        num_rows = max(1, len(row_labels))
        num_cols = max(1, len(col_labels))
        matrix = cls(num_rows, num_cols)
        matrix._row_labels = row_labels
        matrix._row_keys = {label: idx for idx, label in enumerate(row_labels)}
        matrix._col_labels = col_labels
        matrix._col_keys = {label: idx for idx, label in enumerate(col_labels)}
        matrix._slots_by_id = dict(dataset.time_slots)

        for entry in timetable.entries:
            col_idx = matrix._col_keys[entry.slot_id]
            for res_key in (
                f"{cls.ROOM_PREFIX}{entry.room_id}",
                f"{cls.INSTRUCTOR_PREFIX}{entry.instructor_id}",
                f"{cls.SECTION_PREFIX}{entry.section_id}",
            ):
                row_idx = matrix._row_keys[res_key]
                existing = matrix.get(row_idx, col_idx)
                if existing is None:
                    matrix.set(row_idx, col_idx, [entry.entry_id])
                else:
                    existing.append(entry.entry_id)

        return matrix

    def _prune(self, row: int, col: int) -> None:
        """Internal helper removing a cell and pruning empty row-index tracking."""
        self._cells.pop((row, col), None)
        occupied = self._row_occupied_cols.get(row)
        if occupied is not None:
            occupied.discard(col)
            if not occupied:
                self._row_occupied_cols.pop(row, None)

    def set(self, row: int, col: int, value: Any) -> None:
        """Mutator: store ``value`` at ``(row, col)`` or prune if ``value is None``."""
        _validate_coords(row, col, self._rows, self._cols)
        _validate_cell_value(value)
        if value is None:
            self._prune(row, col)
            return
        self._cells[(row, col)] = value
        self._row_occupied_cols.setdefault(row, set()).add(col)

    def clear(self, row: int, col: int) -> None:
        """Mutator: remove any stored value at ``(row, col)`` (idempotent)."""
        _validate_coords(row, col, self._rows, self._cols)
        self._prune(row, col)

    def get(self, row: int, col: int) -> Any:
        """Observer: return the value at ``(row, col)`` or ``None`` if sparse/empty."""
        _validate_coords(row, col, self._rows, self._cols)
        return self._cells.get((row, col), None)

    @property
    def rows(self) -> int:
        """Observer: row count of the matrix."""
        return self._rows

    @property
    def cols(self) -> int:
        """Observer: column count of the matrix."""
        return self._cols

    @property
    def shape(self) -> tuple[int, int]:
        """Observer: ``(rows, cols)`` shape tuple."""
        return (self._rows, self._cols)

    def non_zero_count(self) -> int:
        """Observer: number of currently occupied (non-``None``) cells."""
        return len(self._cells)

    def density(self) -> float:
        """Observer: fraction of occupied cells in ``[0.0, 1.0]``."""
        return len(self._cells) / (self._rows * self._cols)

    def row_index(self, resource_key: str) -> int | None:
        """Observer: return mapped row index for ``resource_key`` or ``None``."""
        if not isinstance(resource_key, str):
            raise TypeError("resource_key must be a string.")
        return self._row_keys.get(resource_key)

    def col_index(self, slot_id: str) -> int | None:
        """Observer: return mapped column index for ``slot_id`` or ``None``."""
        if not isinstance(slot_id, str):
            raise TypeError("slot_id must be a string.")
        return self._col_keys.get(slot_id)

    def to_coo(self) -> tuple[list[int], list[int], list[Any]]:
        """Observer: return sorted Coordinate (COO) representation with deep-copied values."""
        row_indices: list[int] = []
        col_indices: list[int] = []
        values: list[Any] = []
        for (row_idx, col_idx) in sorted(self._cells):
            row_indices.append(row_idx)
            col_indices.append(col_idx)
            values.append(copy.deepcopy(self._cells[(row_idx, col_idx)]))
        return row_indices, col_indices, values

    def occupied_entries(self, resource_key: str) -> list[str]:
        """Observer: return all entry IDs booked for ``resource_key`` in column order."""
        if not isinstance(resource_key, str):
            raise TypeError("resource_key must be a string.")
        row_idx = self._row_keys.get(resource_key)
        if row_idx is None:
            return []
        result: list[str] = []
        for col_idx in sorted(self._row_occupied_cols.get(row_idx, ())):
            result.extend(_extract_entry_ids(self._cells[(row_idx, col_idx)]))
        return result

    def has_conflict(
        self,
        resource_key: str,
        slot: TimeSlot,
        exclude_entry_id: str | None = None,
    ) -> list[str]:
        """Observer: return entry IDs booked on ``resource_key`` overlapping ``slot``."""
        if not isinstance(resource_key, str):
            raise TypeError("resource_key must be a string.")
        clean_key = resource_key.strip()
        if not clean_key:
            raise ValueError("resource_key must be a non-empty string.")
        if not isinstance(slot, TimeSlot):
            raise TypeError("slot must be a TimeSlot instance.")
        if exclude_entry_id is not None and not isinstance(exclude_entry_id, str):
            raise TypeError("exclude_entry_id must be a string or None.")

        row_idx = self._row_keys.get(clean_key)
        if row_idx is None:
            return []

        conflicts: list[str] = []
        for col_idx in sorted(self._row_occupied_cols.get(row_idx, ())):
            if col_idx >= len(self._col_labels):
                continue
            stored_slot_id = self._col_labels[col_idx]
            stored_slot = self._slots_by_id.get(stored_slot_id)
            if stored_slot is not None:
                overlaps = stored_slot.overlaps(slot)
            else:
                overlaps = stored_slot_id == slot.slot_id
            if overlaps:
                for entry_id in _extract_entry_ids(self._cells[(row_idx, col_idx)]):
                    if exclude_entry_id is None or entry_id != exclude_entry_id:
                        conflicts.append(entry_id)
        return conflicts

    def transpose(self) -> SparseOccupancyMatrix:
        """Producer: return a new ``cols x rows`` transposed matrix without mutating self."""
        transposed = SparseOccupancyMatrix(self._cols, self._rows)
        for (row_idx, col_idx), value in self._cells.items():
            transposed.set(col_idx, row_idx, copy.deepcopy(value))
        return transposed

    def copy(self) -> SparseOccupancyMatrix:
        """Producer: return a deeply independent copy including domain indices."""
        cloned = SparseOccupancyMatrix(self._rows, self._cols)
        for (row_idx, col_idx), value in self._cells.items():
            cloned.set(row_idx, col_idx, copy.deepcopy(value))
        cloned._row_keys = dict(self._row_keys)
        cloned._row_labels = list(self._row_labels)
        cloned._col_keys = dict(self._col_keys)
        cloned._col_labels = list(self._col_labels)
        cloned._slots_by_id = dict(self._slots_by_id)
        return cloned

    def __repr__(self) -> str:
        return (
            f"SparseOccupancyMatrix(rows={self._rows}, cols={self._cols}, "
            f"non_zero={len(self._cells)})"
        )


class TimetableCommand(ABC):
    """Abstract Command interface for reversible timetable edits.

    Formal Lab 08 / SDA Command Operations:
    - **Creator**: ``__init__``
    - **Mutators**: ``execute``, ``undo`` (abstract)
    - **Observer**: ``description`` property
    """

    _description: str = ""

    def __init__(self, description: str = "") -> None:
        """Creator: store an optional human-readable command description."""
        if not isinstance(description, str):
            raise TypeError("description must be a string.")
        self._description = description

    @property
    def description(self) -> str:
        """Observer: human-readable description of this command."""
        return self._description or self.__class__.__name__

    @description.setter
    def description(self, value: str) -> None:
        """Mutator: update command description."""
        if not isinstance(value, str):
            raise TypeError("description must be a string.")
        self._description = value

    @abstractmethod
    def execute(self) -> Any:
        """Mutator: execute the timetable operation and return its result."""

    @abstractmethod
    def undo(self) -> Any:
        """Mutator: revert the timetable operation."""


class TimetableUndoRedo:
    """Exception-safe dual-stack Undo/Redo ADT for timetable commands.

    Formal Lab 08 ADT Operations:
    - **Creator**: ``__init__``
    - **Mutators**: ``execute``, ``undo``, ``redo``, ``clear``
    - **Observers**: ``can_undo``, ``can_redo``, ``undo_count``, ``redo_count``,
      ``last_undo_description``, ``last_redo_description``
    """

    def __init__(self) -> None:
        """Creator: initialize empty undo and redo command stacks."""
        self._undo_stack: list[TimetableCommand] = []
        self._redo_stack: list[TimetableCommand] = []

    def execute(self, command: TimetableCommand) -> Any:
        """Mutator: execute ``command`` and record it only if execution succeeds.

        If ``command.execute()`` raises any exception, BOTH ``_undo_stack`` and
        ``_redo_stack`` remain completely unchanged.
        """
        if not isinstance(command, TimetableCommand):
            raise TypeError("command must be a TimetableCommand instance.")
        result = command.execute()
        self._undo_stack.append(command)
        self._redo_stack.clear()
        return result

    def undo(self) -> bool:
        """Mutator: revert the most recent command; returns ``False`` if empty.

        Uses peek-before-pop so if ``command.undo()`` raises, both stacks remain
        unchanged.
        """
        if not self._undo_stack:
            return False
        command = self._undo_stack[-1]
        command.undo()
        self._undo_stack.pop()
        self._redo_stack.append(command)
        return True

    def redo(self) -> bool:
        """Mutator: re-execute the most recently undone command; returns ``False`` if empty.

        Uses peek-before-pop so if ``command.execute()`` raises, both stacks
        remain unchanged.
        """
        if not self._redo_stack:
            return False
        command = self._redo_stack[-1]
        command.execute()
        self._redo_stack.pop()
        self._undo_stack.append(command)
        return True

    def clear(self) -> None:
        """Mutator: empty both undo and redo stacks."""
        self._undo_stack.clear()
        self._redo_stack.clear()

    @property
    def can_undo(self) -> bool:
        """Observer: ``True`` iff at least one command can be undone."""
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        """Observer: ``True`` iff at least one command can be redone."""
        return bool(self._redo_stack)

    @property
    def undo_count(self) -> int:
        """Observer: number of commands currently on the undo stack."""
        return len(self._undo_stack)

    @property
    def redo_count(self) -> int:
        """Observer: number of commands currently on the redo stack."""
        return len(self._redo_stack)

    @property
    def last_undo_description(self) -> str | None:
        """Observer: description of the next command to undo, or ``None``."""
        return self._undo_stack[-1].description if self._undo_stack else None

    @property
    def last_redo_description(self) -> str | None:
        """Observer: description of the next command to redo, or ``None``."""
        return self._redo_stack[-1].description if self._redo_stack else None

    def __repr__(self) -> str:
        return (
            f"TimetableUndoRedo(undo_count={len(self._undo_stack)}, "
            f"redo_count={len(self._redo_stack)})"
        )


__all__ = [
    "SparseOccupancyMatrix",
    "TimetableCommand",
    "TimetableUndoRedo",
]
