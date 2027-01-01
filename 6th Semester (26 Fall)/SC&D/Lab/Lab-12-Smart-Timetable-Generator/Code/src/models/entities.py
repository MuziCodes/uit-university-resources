"""Core domain enums, immutable value objects, and validated schedule entities.

Implements the Domain Layer contracts specified in ``PROJECT.md`` Section 1
with strict input validation (rejecting ``bool`` as ``int``/``float``,
non-finite floats, empty identifiers, invalid clock windows, and out-of-range
counts), deep cloning for pre-commit validation (SDC Lab 04), and JSON v1.0
round-trip serialization.

Zero GUI, network, or upper-layer imports are permitted in this module.
"""

from __future__ import annotations

import copy
import copyreg
from collections import ChainMap, Counter, OrderedDict, UserDict, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
import math
import re
import types
from types import MappingProxyType
from typing import Any, Callable, Final, TypeVar, cast
import weakref

from .config import (
    CONSTRAINT_REFERENTIAL_INTEGRITY,
    DEFAULT_BUILDING,
    DEFAULT_JUMMAH_END,
    DEFAULT_JUMMAH_START,
    DEFAULT_TERM,
    DEFAULT_WORKING_DAYS,
    JUMMAH_DAY,
    LAB_CONTACT_HOURS_PER_CREDIT,
    REGULAR_TERM_SESSION_MULTIPLIER,
    SCHEMA_VERSION,
    SUMMER_TERM_SESSION_MULTIPLIER,
    THEORY_CONTACT_HOURS_PER_CREDIT,
    UIT_LECTURE_DURATION_MINUTES,
    VALID_AI_PROPOSAL_ACTIONS,
    WEEKDAYS_ORDER,
)
from .errors import (
    DuplicateEntityError,
    EntityNotFoundError,
    ReferentialIntegrityError,
)

_EnumT = TypeVar("_EnumT", bound=Enum)
_EntityT = TypeVar("_EntityT")

_TIME_PATTERN: re.Pattern[str] = re.compile(
    r"(?:[01]\d|2[0-3]):[0-5]\d",
    re.ASCII,
)
_WEEKDAYS_SET: frozenset[str] = frozenset(WEEKDAYS_ORDER)
_HASHABLE_MEMO_SENTINEL: Final[object] = object()
_ATOMIC_METADATA_TYPES: Final[frozenset[type[Any]]] = frozenset(
    {
        type(None),
        type(Ellipsis),
        type(NotImplemented),
        bool,
        int,
        float,
        complex,
        str,
        bytes,
        range,
        type,
        types.FunctionType,
        types.BuiltinFunctionType,
        types.CodeType,
        types.ModuleType,
        property,
        weakref.ref,
    }
)


# ---------------------------------------------------------------------------
# Private Validation Helpers (SDC Labs 06/08/09 Discipline)
# ---------------------------------------------------------------------------
def _require_non_empty_str(value: Any, field_name: str) -> str:
    """Validate that ``value`` is a non-empty string and return it stripped."""
    val_type = type(value)
    if not issubclass(val_type, str):
        raise TypeError(f"{field_name} must be a string, got {val_type.__name__}.")
    cleaned = str.strip(value)
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string.")
    return cleaned


def _require_str(value: Any, field_name: str) -> str:
    """Validate that ``value`` is a string (empty allowed) and return it stripped."""
    val_type = type(value)
    if not issubclass(val_type, str):
        raise TypeError(f"{field_name} must be a string, got {val_type.__name__}.")
    return str.strip(value)


def _require_optional_non_empty_str(value: Any, field_name: str) -> str | None:
    """Validate that ``value`` is either ``None`` or a non-empty string."""
    if value is None:
        return None
    return _require_non_empty_str(value, field_name)


def _require_bool(value: Any, field_name: str) -> bool:
    """Validate that ``value`` is strictly a ``bool`` (not ``int``)."""
    if type(value) is not bool:
        raise TypeError(f"{field_name} must be a bool, got {type(value).__name__}.")
    return bool(value)


def _format_int_for_error(value: int) -> str:
    """Format an integer for error messages without triggering int_max_str_digits."""
    try:
        return int.__str__(value)
    except ValueError:
        return f"int with {int.bit_length(value)} bits"


def _require_int(
    value: Any,
    field_name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Validate an integer while strictly rejecting ``bool`` values."""
    val_type = type(value)
    if issubclass(val_type, bool) or not issubclass(val_type, int):
        raise TypeError(f"{field_name} must be an int, got {val_type.__name__}.")
    int_val = int.__int__(value)
    if min_value is not None and int_val < min_value:
        raise ValueError(
            f"{field_name} must be >= {min_value}, "
            f"got {_format_int_for_error(int_val)}."
        )
    if max_value is not None and int_val > max_value:
        raise ValueError(
            f"{field_name} must be <= {max_value}, "
            f"got {_format_int_for_error(int_val)}."
        )
    return int_val


def _require_finite_float(
    value: Any,
    field_name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Validate a finite numeric value while strictly rejecting ``bool``."""
    val_type = type(value)
    if issubclass(val_type, bool) or not issubclass(val_type, (int, float)):
        raise TypeError(f"{field_name} must be numeric, got {val_type.__name__}.")
    try:
        if issubclass(val_type, int):
            numeric = float(int.__int__(value))
        else:
            numeric = float.__float__(value)
    except OverflowError as exc:
        magnitude_desc = (
            f"int with {int.bit_length(value)} bits"
            if issubclass(val_type, int)
            else val_type.__name__
        )
        raise ValueError(
            f"{field_name} must be finite (not NaN or Inf), "
            f"got overflowing {magnitude_desc}."
        ) from exc
    if not math.isfinite(numeric):
        raise ValueError(
            f"{field_name} must be finite (not NaN or Inf), got {numeric!r}."
        )
    if numeric == 0.0:
        numeric = 0.0
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{field_name} must be >= {min_value}, got {numeric}.")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{field_name} must be <= {max_value}, got {numeric}.")
    return numeric


def _parse_time_to_minutes(value: Any, field_name: str) -> tuple[str, int]:
    """Validate strict 24-hour ``HH:MM`` ASCII clock string and return total minutes."""
    val_type = type(value)
    if not issubclass(val_type, str):
        raise TypeError(f"{field_name} must be a string, got {val_type.__name__}.")
    plain_value = value if val_type is str else str.__str__(value)
    if _TIME_PATTERN.fullmatch(plain_value) is None:
        raise ValueError(
            f"{field_name} must match 24-hour 'HH:MM' format (00:00..23:59), "
            f"got {plain_value!r}."
        )
    hours = int(plain_value[:2])
    minutes = int(plain_value[3:5])
    return plain_value, (hours * 60) + minutes


def _require_weekday(value: Any, field_name: str = "day") -> str:
    """Validate that ``value`` is a canonical weekday name in ``WEEKDAYS_ORDER``."""
    cleaned = _require_non_empty_str(value, field_name)
    if cleaned not in _WEEKDAYS_SET:
        raise ValueError(
            f"{field_name} must be one of {WEEKDAYS_ORDER}, got {cleaned!r}."
        )
    return cleaned


def _coerce_enum(value: Any, enum_cls: type[_EnumT], field_name: str) -> _EnumT:
    """Coerce an enum instance or valid string value into ``enum_cls``."""
    val_type = type(value)
    if issubclass(val_type, enum_cls):
        return cast(_EnumT, value)
    if issubclass(val_type, Enum) or not issubclass(val_type, str):
        raise TypeError(
            f"{field_name} must be a {enum_cls.__name__} or str, "
            f"got {val_type.__name__}."
        )
    cleaned = str.strip(value)
    try:
        return enum_cls(cleaned)
    except ValueError as exc:
        valid_vals = tuple(member.value for member in enum_cls)
        raise ValueError(
            f"{field_name} must be one of {valid_vals}, got {cleaned!r}."
        ) from exc


def _require_str_list(
    value: Any,
    field_name: str,
    *,
    deduplicate: bool = True,
) -> list[str]:
    """Validate a list/tuple of non-empty strings, rejecting bare strings."""
    val_type = type(value)
    if not issubclass(val_type, (list, tuple)):
        raise TypeError(
            f"{field_name} must be a list or tuple of strings, got {val_type.__name__}."
        )
    result: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        cleaned = _require_non_empty_str(item, f"{field_name}[{index}]")
        if deduplicate:
            if cleaned not in seen:
                seen.add(cleaned)
                result.append(cleaned)
        else:
            result.append(cleaned)
    return result


def _require_mapping(data: Any, cls_name: str) -> Mapping[str, Any]:
    """Validate that deserialization input is a mapping."""
    val_type = type(data)
    if not issubclass(val_type, Mapping):
        raise TypeError(
            f"{cls_name}.from_dict expects a mapping, got {val_type.__name__}."
        )
    return cast(Mapping[str, Any], data)


def _require_keys(
    data: Mapping[str, Any],
    required_keys: tuple[str, ...],
    cls_name: str,
) -> None:
    """Ensure all required keys exist in ``data``."""
    missing = [key for key in required_keys if key not in data]
    if missing:
        raise ValueError(f"{cls_name}.from_dict missing required key(s): {missing}.")


def _keep_alive_in_memo(value: Any, memo: dict[int, Any]) -> None:
    """Keep ``value`` referenced for ``memo``'s lifetime to prevent ``id()`` reuse.

    Uses the stdlib ``copy._keep_alive`` convention (``memo[id(memo)]``) so
    custom cloning and ``copy.deepcopy(..., memo)`` share one keep-alive list.
    """
    keep_alive_key = id(memo)
    try:
        memo[keep_alive_key].append(value)
    except KeyError:
        memo[keep_alive_key] = [value]


def _get_hashable_memo(memo: dict[int, Any]) -> dict[int, Any]:
    """Return the isolated sub-memo used for ``preserve_hashable=True`` clones."""
    sentinel_key = id(_HASHABLE_MEMO_SENTINEL)
    existing = memo.get(sentinel_key)
    if isinstance(existing, dict):
        return existing
    hashable_memo: dict[int, Any] = {}
    memo[sentinel_key] = hashable_memo
    return hashable_memo


def _reconstruct_metadata_value(
    value: Any,
    memo: dict[int, Any],
    active_memo: dict[int, Any],
    func: Callable[..., Any],
    args: Any,
    state: Any = None,
    listiter: Iterable[Any] | None = None,
    dictiter: Iterable[tuple[Any, Any]] | None = None,
    state_setter: Callable[[Any, Any], Any] | None = None,
    *,
    preserve_hashable: bool = False,
) -> Any:
    """Reconstruct a reduced composite while recursing through ``_clone_metadata_value``."""
    obj_id = id(value)
    raw_args: Iterable[Any] = (
        tuple.__iter__(args) if issubclass(type(args), tuple) else args
    )
    cloned_args = tuple(
        _clone_metadata_value(arg, memo, preserve_hashable=preserve_hashable)
        for arg in raw_args
    )
    if obj_id in active_memo:
        return active_memo[obj_id]

    cloned = func(*cloned_args)
    if obj_id in active_memo:
        return active_memo[obj_id]
    active_memo[obj_id] = cloned
    _keep_alive_in_memo(value, active_memo)

    if state is not None:
        cloned_state = _clone_metadata_value(
            state, memo, preserve_hashable=preserve_hashable
        )
        if state_setter is not None:
            state_setter(cloned, cloned_state)
        elif getattr(type(cloned), "__setstate__", None) is not None:
            getattr(cloned, "__setstate__")(cloned_state)
        else:
            slotstate: Any = None
            dict_state: Any = cloned_state
            if issubclass(type(cloned_state), tuple):
                state_tuple = tuple(tuple.__iter__(cloned_state))
                if len(state_tuple) == 2:
                    dict_state, slotstate = state_tuple
            if dict_state is not None:
                if issubclass(type(dict_state), dict):
                    cloned.__dict__.update(dict.items(dict_state))
                else:
                    cloned.__dict__.update(dict_state)
            if slotstate is not None:
                slot_items = (
                    dict.items(slotstate)
                    if issubclass(type(slotstate), dict)
                    else slotstate.items()
                )
                for attr_name, attr_val in slot_items:
                    setattr(cloned, attr_name, attr_val)

    if listiter is not None:
        for item in listiter:
            cloned.append(
                _clone_metadata_value(
                    item, memo, preserve_hashable=preserve_hashable
                )
            )

    if dictiter is not None:
        for key, item in dictiter:
            cloned[_clone_metadata_value(key, memo, preserve_hashable=True)] = (
                _clone_metadata_value(
                    item, memo, preserve_hashable=preserve_hashable
                )
            )

    return cloned


def _clone_metadata_value(
    value: Any,
    memo: dict[int, Any] | None = None,
    *,
    preserve_hashable: bool = False,
) -> Any:
    """Recursively convert ``Mapping`` values to plain ``dict`` and deep-copy."""
    if memo is None:
        memo = {}
    active_memo = _get_hashable_memo(memo) if preserve_hashable else memo
    obj_id = id(value)
    if obj_id in active_memo:
        return active_memo[obj_id]

    cls = type(value)
    if cls in _ATOMIC_METADATA_TYPES or issubclass(cls, type):
        return value

    if not preserve_hashable:
        if issubclass(cls, Mapping):
            copied_dict: dict[Any, Any] = {}
            active_memo[obj_id] = copied_dict
            _keep_alive_in_memo(value, active_memo)
            for key, item in value.items():
                copied_key = _clone_metadata_value(key, memo, preserve_hashable=True)
                copied_dict[copied_key] = _clone_metadata_value(item, memo)
            return copied_dict
    else:
        if cls is MappingProxyType:
            cloned_backing: dict[Any, Any] = {}
            cloned_proxy: MappingProxyType[Any, Any] = MappingProxyType(
                cloned_backing
            )
            active_memo[obj_id] = cloned_proxy
            _keep_alive_in_memo(value, active_memo)
            for key, item in value.items():
                cloned_backing[
                    _clone_metadata_value(key, memo, preserve_hashable=True)
                ] = _clone_metadata_value(item, memo, preserve_hashable=True)
            return cloned_proxy

        if cls is dict:
            copied_plain_dict: dict[Any, Any] = {}
            active_memo[obj_id] = copied_plain_dict
            _keep_alive_in_memo(value, active_memo)
            for key, item in value.items():
                copied_plain_dict[
                    _clone_metadata_value(key, memo, preserve_hashable=True)
                ] = _clone_metadata_value(item, memo, preserve_hashable=True)
            return copied_plain_dict

        if cls is OrderedDict:
            copied_od: OrderedDict[Any, Any] = OrderedDict()
            active_memo[obj_id] = copied_od
            _keep_alive_in_memo(value, active_memo)
            for key, item in value.items():
                copied_od[
                    _clone_metadata_value(key, memo, preserve_hashable=True)
                ] = _clone_metadata_value(item, memo, preserve_hashable=True)
            return copied_od

        if cls is Counter:
            copied_counter: Counter[Any] = Counter()
            active_memo[obj_id] = copied_counter
            _keep_alive_in_memo(value, active_memo)
            for key, item in value.items():
                copied_counter[
                    _clone_metadata_value(key, memo, preserve_hashable=True)
                ] = _clone_metadata_value(item, memo, preserve_hashable=True)
            return copied_counter

        if cls is defaultdict:
            copied_dd: defaultdict[Any, Any] = defaultdict(None)
            active_memo[obj_id] = copied_dd
            _keep_alive_in_memo(value, active_memo)
            copied_dd.default_factory = _clone_metadata_value(
                value.default_factory, memo, preserve_hashable=True
            )
            for key, item in value.items():
                copied_dd[
                    _clone_metadata_value(key, memo, preserve_hashable=True)
                ] = _clone_metadata_value(item, memo, preserve_hashable=True)
            return copied_dd

        if cls is UserDict:
            copied_ud: UserDict[Any, Any] = UserDict()
            active_memo[obj_id] = copied_ud
            _keep_alive_in_memo(value, active_memo)
            for attr, attr_val in value.__dict__.items():
                copied_ud.__dict__[attr] = _clone_metadata_value(
                    attr_val, memo, preserve_hashable=True
                )
            return copied_ud

        if cls is ChainMap:
            copied_cm: ChainMap[Any, Any] = ChainMap()
            active_memo[obj_id] = copied_cm
            _keep_alive_in_memo(value, active_memo)
            for attr, attr_val in value.__dict__.items():
                copied_cm.__dict__[attr] = _clone_metadata_value(
                    attr_val, memo, preserve_hashable=True
                )
            return copied_cm

    if cls is list:
        copied_list: list[Any] = []
        active_memo[obj_id] = copied_list
        _keep_alive_in_memo(value, active_memo)
        for item in value:
            copied_list.append(
                _clone_metadata_value(
                    item, memo, preserve_hashable=preserve_hashable
                )
            )
        return copied_list

    if cls is tuple:
        items = [
            _clone_metadata_value(
                item, memo, preserve_hashable=preserve_hashable
            )
            for item in value
        ]
        if obj_id in active_memo:
            return active_memo[obj_id]
        copied_tuple = tuple(items)
        active_memo[obj_id] = copied_tuple
        _keep_alive_in_memo(value, active_memo)
        return copied_tuple

    if cls is set:
        copied_set: set[Any] = set()
        active_memo[obj_id] = copied_set
        _keep_alive_in_memo(value, active_memo)
        for item in value:
            copied_set.add(
                _clone_metadata_value(item, memo, preserve_hashable=True)
            )
        return copied_set

    if cls is frozenset:
        copied_frozenset = frozenset(
            _clone_metadata_value(item, memo, preserve_hashable=True)
            for item in value
        )
        if obj_id in active_memo:
            return active_memo[obj_id]
        active_memo[obj_id] = copied_frozenset
        _keep_alive_in_memo(value, active_memo)
        return copied_frozenset

    if cls is bytearray:
        copied_ba = bytearray(value)
        active_memo[obj_id] = copied_ba
        _keep_alive_in_memo(value, active_memo)
        return copied_ba

    if cls is types.MethodType:
        cloned_self = _clone_metadata_value(
            value.__self__, memo, preserve_hashable=preserve_hashable
        )
        if obj_id in active_memo:
            return active_memo[obj_id]
        copied_method = types.MethodType(value.__func__, cloned_self)
        active_memo[obj_id] = copied_method
        _keep_alive_in_memo(value, active_memo)
        return copied_method

    if getattr(cls, "__deepcopy__", None) is not None:
        return copy.deepcopy(value, active_memo)

    reductor = copyreg.dispatch_table.get(cls)
    if reductor is not None:
        rv: Any = reductor(value)
    elif getattr(cls, "__reduce_ex__", None) is not None:
        rv = getattr(value, "__reduce_ex__")(4)
    elif getattr(cls, "__reduce__", None) is not None:
        rv = getattr(value, "__reduce__")()
    else:
        raise copy.Error(f"un(deep)copyable object of type {cls}")

    if issubclass(type(rv), str):
        return value
    if not issubclass(type(rv), tuple):
        raise copy.Error(
            f"__reduce_ex__ must return a string or tuple, got {type(rv).__name__}."
        )
    rv_parts = tuple(tuple.__iter__(rv))
    if not (2 <= len(rv_parts) <= 6):
        raise copy.Error(
            f"__reduce_ex__ tuple must have 2 to 6 items, got {len(rv_parts)}."
        )
    return _reconstruct_metadata_value(
        value,
        memo,
        active_memo,
        *rv_parts,
        preserve_hashable=preserve_hashable,
    )


def _validate_entity_map(
    mapping: Any,
    expected_cls: type[_EntityT],
    id_attr: str,
    field_name: str,
) -> dict[str, _EntityT]:
    """Validate a dict mapping entity IDs to instances of ``expected_cls``."""
    if not issubclass(type(mapping), dict):
        raise TypeError(
            f"{field_name} must be a dict, got {type(mapping).__name__}."
        )
    validated: dict[str, _EntityT] = {}
    for key, entity in mapping.items():
        clean_key = _require_non_empty_str(key, f"{field_name} key")
        if not issubclass(type(entity), expected_cls):
            raise TypeError(
                f"{field_name}[{clean_key!r}] must be a {expected_cls.__name__}, "
                f"got {type(entity).__name__}."
            )
        entity_id = getattr(entity, id_attr)
        if clean_key != entity_id:
            raise ValueError(
                f"{field_name} key {clean_key!r} does not match "
                f"{expected_cls.__name__}.{id_attr} {entity_id!r}."
            )
        if clean_key in validated:
            raise DuplicateEntityError(
                f"Duplicate {expected_cls.__name__} ID {clean_key!r} in {field_name}.",
                entity_type=expected_cls.__name__,
                entity_id=clean_key,
            )
        validated[clean_key] = entity
    return validated


def _load_entity_collection(
    raw: Any,
    field_name: str,
    entity_type: str,
    id_attr: str,
    loader: Callable[[Mapping[str, Any]], _EntityT],
) -> dict[str, _EntityT]:
    """Deserialize an entity collection from JSON array/tuple or keyed-mapping form."""
    result: dict[str, _EntityT] = {}
    raw_type = type(raw)
    if issubclass(raw_type, (list, tuple)):
        for item in raw:
            entity = loader(item)
            entity_id = str(getattr(entity, id_attr))
            if entity_id in result:
                raise DuplicateEntityError(
                    f"Duplicate {entity_type} ID {entity_id!r} in {field_name}.",
                    entity_type=entity_type,
                    entity_id=entity_id,
                )
            result[entity_id] = entity
        return result
    if issubclass(raw_type, Mapping):
        for key, item in raw.items():
            clean_key = _require_non_empty_str(key, f"{field_name} key")
            entity = loader(item)
            entity_id = str(getattr(entity, id_attr))
            if clean_key != entity_id:
                raise ValueError(
                    f"{field_name} key {clean_key!r} does not match "
                    f"{entity_type}.{id_attr} {entity_id!r}."
                )
            if clean_key in result:
                raise DuplicateEntityError(
                    f"Duplicate {entity_type} ID {clean_key!r} in {field_name}.",
                    entity_type=entity_type,
                    entity_id=clean_key,
                )
            result[clean_key] = entity
        return result
    raise TypeError(
        f"ScheduleDataset.from_dict expected list, tuple, or mapping for '{field_name}', "
        f"got {raw_type.__name__}."
    )


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class RoomType(str, Enum):
    """Supported university classroom and laboratory categories."""

    LECTURE = "lecture"
    COMPUTER_LAB = "computer_lab"
    HARDWARE_LAB = "hardware_lab"
    AUDITORIUM = "auditorium"

    @property
    def is_lab(self) -> bool:
        """Return ``True`` iff this room type is a laboratory."""
        return self in (RoomType.COMPUTER_LAB, RoomType.HARDWARE_LAB)


class TimetableStatus(str, Enum):
    """Lifecycle status of a timetable artifact."""

    DRAFT = "draft"
    APPROVED = "approved"
    INVALID = "invalid"


class TermType(str, Enum):
    """Academic semester term category (affects Summer doubled session rate)."""

    FALL = "Fall"
    SPRING = "Spring"
    SUMMER = "Summer"

    @property
    def session_multiplier(self) -> int:
        """Return weekly session multiplier (2 for Summer, 1 for Fall/Spring)."""
        if self is TermType.SUMMER:
            return SUMMER_TERM_SESSION_MULTIPLIER
        return REGULAR_TERM_SESSION_MULTIPLIER


class ConflictSeverity(str, Enum):
    """Severity level of a constraint diagnostic."""

    ERROR = "error"
    WARNING = "warning"


# ---------------------------------------------------------------------------
# Immutable Value Objects (@dataclass(frozen=True))
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TimeSlot:
    """Immutable weekly time interval in 24-hour ``HH:MM`` format."""

    slot_id: str
    day: str
    start_time: str
    end_time: str
    is_lab_slot: bool = False

    def __post_init__(self) -> None:
        slot_id = _require_non_empty_str(self.slot_id, "slot_id")
        day = _require_weekday(self.day, "day")
        start_time, start_mins = _parse_time_to_minutes(self.start_time, "start_time")
        end_time, end_mins = _parse_time_to_minutes(self.end_time, "end_time")
        if start_mins >= end_mins:
            raise ValueError(
                f"TimeSlot start_time ({start_time}) must be strictly before "
                f"end_time ({end_time})."
            )
        is_lab_slot = _require_bool(self.is_lab_slot, "is_lab_slot")
        object.__setattr__(self, "slot_id", slot_id)
        object.__setattr__(self, "day", day)
        object.__setattr__(self, "start_time", start_time)
        object.__setattr__(self, "end_time", end_time)
        object.__setattr__(self, "is_lab_slot", is_lab_slot)

    @property
    def start_minutes(self) -> int:
        """Start time in minutes since midnight (0..1438)."""
        return (int(self.start_time[:2]) * 60) + int(self.start_time[3:5])

    @property
    def end_minutes(self) -> int:
        """End time in minutes since midnight (1..1439)."""
        return (int(self.end_time[:2]) * 60) + int(self.end_time[3:5])

    @property
    def duration_minutes(self) -> int:
        """Duration of this slot in minutes."""
        return self.end_minutes - self.start_minutes

    @property
    def label(self) -> str:
        """Human-readable label (e.g., ``Monday 08:30-09:25``)."""
        return f"{self.day} {self.start_time}-{self.end_time}"

    @property
    def time_range(self) -> str:
        """Clock range string (e.g., ``08:30-09:25``)."""
        return f"{self.start_time}-{self.end_time}"

    @property
    def day_index(self) -> int:
        """Chronological weekday index (Monday=0 .. Sunday=6)."""
        return WEEKDAYS_ORDER.index(self.day)

    def overlaps(self, other: TimeSlot) -> bool:
        """Return ``True`` iff this slot overlaps ``other`` on the same day.

        Touching boundaries (``A.end == B.start``) do NOT overlap.
        """
        if not issubclass(type(other), TimeSlot):
            raise TypeError(f"other must be a TimeSlot, got {type(other).__name__}.")
        return (
            self.day == other.day
            and self.start_minutes < other.end_minutes
            and other.start_minutes < self.end_minutes
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this time slot into a JSON-compatible dictionary."""
        return {
            "slot_id": self.slot_id,
            "day": self.day,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "is_lab_slot": self.is_lab_slot,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TimeSlot:
        """Deserialize a ``TimeSlot`` from a dictionary."""
        mapping = _require_mapping(data, "TimeSlot")
        _require_keys(mapping, ("slot_id", "day", "start_time", "end_time"), "TimeSlot")
        return cls(
            slot_id=mapping["slot_id"],
            day=mapping["day"],
            start_time=mapping["start_time"],
            end_time=mapping["end_time"],
            is_lab_slot=mapping.get("is_lab_slot", False),
        )


@dataclass(frozen=True)
class Conflict:
    """Immutable constraint validation conflict or warning."""

    constraint_id: str
    message: str
    entry_ids: tuple[str, ...] = ()
    severity: ConflictSeverity = ConflictSeverity.ERROR
    details: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        constraint_id = _require_non_empty_str(self.constraint_id, "constraint_id")
        message = _require_non_empty_str(self.message, "message")
        raw_entry_ids: Any = self.entry_ids
        if not issubclass(type(raw_entry_ids), (tuple, list)):
            raise TypeError(
                "entry_ids must be a tuple or list of strings, "
                f"got {type(raw_entry_ids).__name__}."
            )
        normalized_entry_ids = tuple(
            _require_non_empty_str(eid, f"entry_ids[{idx}]")
            for idx, eid in enumerate(raw_entry_ids)
        )
        severity = _coerce_enum(self.severity, ConflictSeverity, "severity")

        normalized_details: list[tuple[str, str]] = []
        raw_details: Any = self.details
        details_type = type(raw_details)
        if issubclass(details_type, Mapping):
            for key, val in raw_details.items():
                normalized_details.append(
                    (
                        _require_non_empty_str(key, "details key"),
                        _require_str(val, f"details[{key!r}]"),
                    )
                )
        elif issubclass(details_type, (tuple, list)):
            for idx, pair in enumerate(raw_details):
                if not issubclass(type(pair), (tuple, list)):
                    raise TypeError(
                        f"details[{idx}] must be a (key, value) 2-tuple or list."
                    )
                if len(pair) != 2:
                    raise ValueError(
                        f"details[{idx}] must contain exactly 2 elements, got {len(pair)}."
                    )
                normalized_details.append(
                    (
                        _require_non_empty_str(pair[0], f"details[{idx}][0]"),
                        _require_str(pair[1], f"details[{idx}][1]"),
                    )
                )
        else:
            raise TypeError(
                "details must be a mapping or sequence of (key, value) pairs, "
                f"got {type(raw_details).__name__}."
            )

        object.__setattr__(self, "constraint_id", constraint_id)
        object.__setattr__(self, "message", message)
        object.__setattr__(self, "entry_ids", normalized_entry_ids)
        object.__setattr__(self, "severity", severity)
        object.__setattr__(self, "details", tuple(normalized_details))

    @property
    def is_error(self) -> bool:
        """Return ``True`` iff this conflict has ``ERROR`` severity."""
        return self.severity is ConflictSeverity.ERROR

    @property
    def is_warning(self) -> bool:
        """Return ``True`` iff this conflict has ``WARNING`` severity."""
        return self.severity is ConflictSeverity.WARNING

    def to_dict(self) -> dict[str, Any]:
        """Serialize this conflict into a JSON-compatible dictionary."""
        return {
            "constraint_id": self.constraint_id,
            "message": self.message,
            "entry_ids": list(self.entry_ids),
            "severity": self.severity.value,
            "details": [[key, val] for key, val in self.details],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Conflict:
        """Deserialize a ``Conflict`` from a dictionary."""
        mapping = _require_mapping(data, "Conflict")
        _require_keys(mapping, ("constraint_id", "message"), "Conflict")
        return cls(
            constraint_id=mapping["constraint_id"],
            message=mapping["message"],
            entry_ids=mapping.get("entry_ids", ()),
            severity=mapping.get("severity", ConflictSeverity.ERROR),
            details=mapping.get("details", ()),
        )


@dataclass(frozen=True)
class AIEditProposal:
    """Immutable AI-generated edit proposal requiring deterministic validation."""

    proposal_id: str
    action: str
    entry_id: str | None = None
    target_slot_id: str | None = None
    target_room_id: str | None = None
    target_instructor_id: str | None = None
    course_id: str | None = None
    rationale: str = ""
    source: str = "local"

    def __post_init__(self) -> None:
        proposal_id = _require_non_empty_str(self.proposal_id, "proposal_id")
        action = _require_non_empty_str(self.action, "action")
        if action not in VALID_AI_PROPOSAL_ACTIONS:
            raise ValueError(
                f"action must be one of {sorted(VALID_AI_PROPOSAL_ACTIONS)}, got {action!r}."
            )
        entry_id = _require_optional_non_empty_str(self.entry_id, "entry_id")
        target_slot_id = _require_optional_non_empty_str(
            self.target_slot_id, "target_slot_id"
        )
        target_room_id = _require_optional_non_empty_str(
            self.target_room_id, "target_room_id"
        )
        target_instructor_id = _require_optional_non_empty_str(
            self.target_instructor_id, "target_instructor_id"
        )
        course_id = _require_optional_non_empty_str(self.course_id, "course_id")
        rationale = _require_str(self.rationale, "rationale")
        source = _require_non_empty_str(self.source, "source")

        object.__setattr__(self, "proposal_id", proposal_id)
        object.__setattr__(self, "action", action)
        object.__setattr__(self, "entry_id", entry_id)
        object.__setattr__(self, "target_slot_id", target_slot_id)
        object.__setattr__(self, "target_room_id", target_room_id)
        object.__setattr__(self, "target_instructor_id", target_instructor_id)
        object.__setattr__(self, "course_id", course_id)
        object.__setattr__(self, "rationale", rationale)
        object.__setattr__(self, "source", source)

    def to_dict(self) -> dict[str, Any]:
        """Serialize this proposal into a JSON-compatible dictionary."""
        return {
            "proposal_id": self.proposal_id,
            "action": self.action,
            "entry_id": self.entry_id,
            "target_slot_id": self.target_slot_id,
            "target_room_id": self.target_room_id,
            "target_instructor_id": self.target_instructor_id,
            "course_id": self.course_id,
            "rationale": self.rationale,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AIEditProposal:
        """Deserialize an ``AIEditProposal`` from a dictionary."""
        mapping = _require_mapping(data, "AIEditProposal")
        _require_keys(mapping, ("proposal_id", "action"), "AIEditProposal")
        return cls(
            proposal_id=mapping["proposal_id"],
            action=mapping["action"],
            entry_id=mapping.get("entry_id"),
            target_slot_id=mapping.get("target_slot_id"),
            target_room_id=mapping.get("target_room_id"),
            target_instructor_id=mapping.get("target_instructor_id"),
            course_id=mapping.get("course_id"),
            rationale=mapping.get("rationale", ""),
            source=mapping.get("source", "local"),
        )


@dataclass(frozen=True)
class SoftMetrics:
    """Immutable soft-constraint quality metrics for a timetable."""

    total_score: float
    student_gap_minutes: int
    instructor_gap_minutes: int
    jummah_violations: int
    preference_matches: int
    max_consecutive_hours: int
    room_utilization_ratio: float

    def __post_init__(self) -> None:
        total_score = _require_finite_float(self.total_score, "total_score")
        student_gap = _require_int(
            self.student_gap_minutes, "student_gap_minutes", min_value=0
        )
        instructor_gap = _require_int(
            self.instructor_gap_minutes, "instructor_gap_minutes", min_value=0
        )
        jummah_violations = _require_int(
            self.jummah_violations, "jummah_violations", min_value=0
        )
        preference_matches = _require_int(
            self.preference_matches, "preference_matches", min_value=0
        )
        max_consecutive = _require_int(
            self.max_consecutive_hours, "max_consecutive_hours", min_value=0
        )
        room_utilization = _require_finite_float(
            self.room_utilization_ratio,
            "room_utilization_ratio",
            min_value=0.0,
            max_value=1.0,
        )

        object.__setattr__(self, "total_score", total_score)
        object.__setattr__(self, "student_gap_minutes", student_gap)
        object.__setattr__(self, "instructor_gap_minutes", instructor_gap)
        object.__setattr__(self, "jummah_violations", jummah_violations)
        object.__setattr__(self, "preference_matches", preference_matches)
        object.__setattr__(self, "max_consecutive_hours", max_consecutive)
        object.__setattr__(self, "room_utilization_ratio", room_utilization)

    def to_dict(self) -> dict[str, Any]:
        """Serialize soft metrics into a JSON-compatible dictionary."""
        return {
            "total_score": self.total_score,
            "student_gap_minutes": self.student_gap_minutes,
            "instructor_gap_minutes": self.instructor_gap_minutes,
            "jummah_violations": self.jummah_violations,
            "preference_matches": self.preference_matches,
            "max_consecutive_hours": self.max_consecutive_hours,
            "room_utilization_ratio": self.room_utilization_ratio,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SoftMetrics:
        """Deserialize ``SoftMetrics`` from a dictionary."""
        mapping = _require_mapping(data, "SoftMetrics")
        _require_keys(
            mapping,
            (
                "total_score",
                "student_gap_minutes",
                "instructor_gap_minutes",
                "jummah_violations",
                "preference_matches",
                "max_consecutive_hours",
                "room_utilization_ratio",
            ),
            "SoftMetrics",
        )
        return cls(
            total_score=mapping["total_score"],
            student_gap_minutes=mapping["student_gap_minutes"],
            instructor_gap_minutes=mapping["instructor_gap_minutes"],
            jummah_violations=mapping["jummah_violations"],
            preference_matches=mapping["preference_matches"],
            max_consecutive_hours=mapping["max_consecutive_hours"],
            room_utilization_ratio=mapping["room_utilization_ratio"],
        )


# ---------------------------------------------------------------------------
# Domain Entities (@dataclass)
# ---------------------------------------------------------------------------
@dataclass
class StudentSection:
    """Student cohort/section entity enforcing section exclusivity & room capacity."""

    section_id: str
    name: str
    size: int
    program: str = ""
    semester: str = ""
    batch: str = ""

    def __post_init__(self) -> None:
        self.section_id = _require_non_empty_str(self.section_id, "section_id")
        self.name = _require_non_empty_str(self.name, "name")
        self.size = _require_int(self.size, "size", min_value=1)
        self.program = _require_str(self.program, "program")
        self.semester = _require_str(self.semester, "semester")
        self.batch = _require_str(self.batch, "batch")

    def clone(self) -> StudentSection:
        """Return an independent copy of this student section."""
        return StudentSection(
            section_id=self.section_id,
            name=self.name,
            size=self.size,
            program=self.program,
            semester=self.semester,
            batch=self.batch,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this student section to a dictionary."""
        return {
            "section_id": self.section_id,
            "name": self.name,
            "size": self.size,
            "program": self.program,
            "semester": self.semester,
            "batch": self.batch,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StudentSection:
        """Deserialize a ``StudentSection`` from a dictionary."""
        mapping = _require_mapping(data, "StudentSection")
        _require_keys(mapping, ("section_id", "name", "size"), "StudentSection")
        return cls(
            section_id=mapping["section_id"],
            name=mapping["name"],
            size=mapping["size"],
            program=mapping.get("program", ""),
            semester=mapping.get("semester", ""),
            batch=mapping.get("batch", ""),
        )


@dataclass
class Classroom:
    """Physical classroom, computer lab, hardware lab, or auditorium."""

    room_id: str
    capacity: int
    room_type: RoomType = RoomType.LECTURE
    name: str = ""
    building: str = DEFAULT_BUILDING

    def __post_init__(self) -> None:
        self.room_id = _require_non_empty_str(self.room_id, "room_id")
        self.capacity = _require_int(self.capacity, "capacity", min_value=1)
        self.room_type = _coerce_enum(self.room_type, RoomType, "room_type")
        self.name = _require_str(self.name, "name")
        self.building = _require_str(self.building, "building")

    @property
    def is_lab(self) -> bool:
        """Return ``True`` iff this classroom is a computer or hardware lab."""
        return self.room_type.is_lab

    @property
    def display_name(self) -> str:
        """Return friendly room name if set, otherwise ``room_id``."""
        return self.name or self.room_id

    def fits_section(self, section_size: int) -> bool:
        """Return ``True`` iff ``capacity >= section_size``."""
        valid_size = _require_int(section_size, "section_size", min_value=1)
        return self.capacity >= valid_size

    def clone(self) -> Classroom:
        """Return an independent copy of this classroom."""
        return Classroom(
            room_id=self.room_id,
            capacity=self.capacity,
            room_type=self.room_type,
            name=self.name,
            building=self.building,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this classroom to a dictionary."""
        return {
            "room_id": self.room_id,
            "capacity": self.capacity,
            "room_type": self.room_type.value,
            "name": self.name,
            "building": self.building,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Classroom:
        """Deserialize a ``Classroom`` from a dictionary."""
        mapping = _require_mapping(data, "Classroom")
        _require_keys(mapping, ("room_id", "capacity"), "Classroom")
        return cls(
            room_id=mapping["room_id"],
            capacity=mapping["capacity"],
            room_type=mapping.get("room_type", RoomType.LECTURE),
            name=mapping.get("name", ""),
            building=mapping.get("building", DEFAULT_BUILDING),
        )


@dataclass
class Instructor:
    """Faculty member with availability and preferred slot lists."""

    instructor_id: str
    name: str
    available_slot_ids: list[str] = field(default_factory=list)
    initials: str = ""
    department: str = ""
    preferred_slot_ids: list[str] = field(default_factory=list)
    is_placeholder: bool = False

    def __post_init__(self) -> None:
        self.instructor_id = _require_non_empty_str(self.instructor_id, "instructor_id")
        self.name = _require_non_empty_str(self.name, "name")
        self.available_slot_ids = _require_str_list(
            self.available_slot_ids, "available_slot_ids", deduplicate=True
        )
        self.initials = _require_str(self.initials, "initials")
        self.department = _require_str(self.department, "department")
        self.preferred_slot_ids = _require_str_list(
            self.preferred_slot_ids, "preferred_slot_ids", deduplicate=True
        )
        self.is_placeholder = _require_bool(self.is_placeholder, "is_placeholder")

    def is_available_at(self, slot_id: str) -> bool:
        """Return ``True`` iff ``slot_id`` is in ``available_slot_ids``."""
        valid_slot = _require_non_empty_str(slot_id, "slot_id")
        return valid_slot in self.available_slot_ids

    def prefers_slot(self, slot_id: str) -> bool:
        """Return ``True`` iff ``slot_id`` is in ``preferred_slot_ids``."""
        valid_slot = _require_non_empty_str(slot_id, "slot_id")
        return valid_slot in self.preferred_slot_ids

    def clone(self) -> Instructor:
        """Return a deep copy of this instructor."""
        return Instructor(
            instructor_id=self.instructor_id,
            name=self.name,
            available_slot_ids=list(self.available_slot_ids),
            initials=self.initials,
            department=self.department,
            preferred_slot_ids=list(self.preferred_slot_ids),
            is_placeholder=self.is_placeholder,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this instructor to a dictionary."""
        return {
            "instructor_id": self.instructor_id,
            "name": self.name,
            "available_slot_ids": list(self.available_slot_ids),
            "initials": self.initials,
            "department": self.department,
            "preferred_slot_ids": list(self.preferred_slot_ids),
            "is_placeholder": self.is_placeholder,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Instructor:
        """Deserialize an ``Instructor`` from a dictionary."""
        mapping = _require_mapping(data, "Instructor")
        _require_keys(mapping, ("instructor_id", "name"), "Instructor")
        return cls(
            instructor_id=mapping["instructor_id"],
            name=mapping["name"],
            available_slot_ids=mapping.get("available_slot_ids", []),
            initials=mapping.get("initials", ""),
            department=mapping.get("department", ""),
            preferred_slot_ids=mapping.get("preferred_slot_ids", []),
            is_placeholder=mapping.get("is_placeholder", False),
        )


@dataclass
class Course:
    """Course offering assigned to an instructor and student section."""

    course_id: str
    title: str
    instructor_id: str
    section_id: str
    weekly_sessions: int = 3
    requires_lab: bool = False
    theory_credits: int = 3
    lab_credits: int = 0
    session_duration_minutes: int = UIT_LECTURE_DURATION_MINUTES

    def __post_init__(self) -> None:
        self.course_id = _require_non_empty_str(self.course_id, "course_id")
        self.title = _require_non_empty_str(self.title, "title")
        self.instructor_id = _require_non_empty_str(self.instructor_id, "instructor_id")
        self.section_id = _require_non_empty_str(self.section_id, "section_id")
        self.weekly_sessions = _require_int(
            self.weekly_sessions, "weekly_sessions", min_value=1
        )
        self.requires_lab = _require_bool(self.requires_lab, "requires_lab")
        self.theory_credits = _require_int(
            self.theory_credits, "theory_credits", min_value=0
        )
        self.lab_credits = _require_int(self.lab_credits, "lab_credits", min_value=0)
        if self.theory_credits + self.lab_credits <= 0:
            raise ValueError(
                "Course must have positive total credit hours "
                "(theory_credits + lab_credits > 0)."
            )
        self.session_duration_minutes = _require_int(
            self.session_duration_minutes,
            "session_duration_minutes",
            min_value=1,
            max_value=1440,
        )

    @property
    def total_credits(self) -> int:
        """Total credit hours (theory + lab)."""
        return self.theory_credits + self.lab_credits

    @property
    def credit_hours_label(self) -> str:
        """Carnegie credit-hour label in ``T+P`` notation (e.g., ``3+0``, ``0+1``)."""
        return f"{self.theory_credits}+{self.lab_credits}"

    @property
    def weekly_contact_hours(self) -> int:
        """Carnegie weekly contact hours (1 hr/theory credit + 3 hrs/lab credit)."""
        return (
            self.theory_credits * THEORY_CONTACT_HOURS_PER_CREDIT
            + self.lab_credits * LAB_CONTACT_HOURS_PER_CREDIT
        )

    def effective_weekly_sessions(self, term_type: TermType = TermType.FALL) -> int:
        """Return effective sessions per week (doubled for Summer term)."""
        resolved_term = _coerce_enum(term_type, TermType, "term_type")
        return self.weekly_sessions * resolved_term.session_multiplier

    def clone(self) -> Course:
        """Return an independent copy of this course."""
        return Course(
            course_id=self.course_id,
            title=self.title,
            instructor_id=self.instructor_id,
            section_id=self.section_id,
            weekly_sessions=self.weekly_sessions,
            requires_lab=self.requires_lab,
            theory_credits=self.theory_credits,
            lab_credits=self.lab_credits,
            session_duration_minutes=self.session_duration_minutes,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this course to a dictionary."""
        return {
            "course_id": self.course_id,
            "title": self.title,
            "instructor_id": self.instructor_id,
            "section_id": self.section_id,
            "weekly_sessions": self.weekly_sessions,
            "requires_lab": self.requires_lab,
            "theory_credits": self.theory_credits,
            "lab_credits": self.lab_credits,
            "session_duration_minutes": self.session_duration_minutes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Course:
        """Deserialize a ``Course`` from a dictionary."""
        mapping = _require_mapping(data, "Course")
        _require_keys(
            mapping,
            ("course_id", "title", "instructor_id", "section_id"),
            "Course",
        )
        return cls(
            course_id=mapping["course_id"],
            title=mapping["title"],
            instructor_id=mapping["instructor_id"],
            section_id=mapping["section_id"],
            weekly_sessions=mapping.get("weekly_sessions", 3),
            requires_lab=mapping.get("requires_lab", False),
            theory_credits=mapping.get("theory_credits", 3),
            lab_credits=mapping.get("lab_credits", 0),
            session_duration_minutes=mapping.get(
                "session_duration_minutes", UIT_LECTURE_DURATION_MINUTES
            ),
        )


@dataclass
class TimetableEntry:
    """Single scheduled session binding course, instructor, room, section, and slot."""

    entry_id: str
    course_id: str
    instructor_id: str
    room_id: str
    section_id: str
    slot_id: str

    def __post_init__(self) -> None:
        self.entry_id = _require_non_empty_str(self.entry_id, "entry_id")
        self.course_id = _require_non_empty_str(self.course_id, "course_id")
        self.instructor_id = _require_non_empty_str(self.instructor_id, "instructor_id")
        self.room_id = _require_non_empty_str(self.room_id, "room_id")
        self.section_id = _require_non_empty_str(self.section_id, "section_id")
        self.slot_id = _require_non_empty_str(self.slot_id, "slot_id")

    def clone(self) -> TimetableEntry:
        """Return an independent copy of this timetable entry."""
        return TimetableEntry(
            entry_id=self.entry_id,
            course_id=self.course_id,
            instructor_id=self.instructor_id,
            room_id=self.room_id,
            section_id=self.section_id,
            slot_id=self.slot_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this entry to a dictionary."""
        return {
            "entry_id": self.entry_id,
            "course_id": self.course_id,
            "instructor_id": self.instructor_id,
            "room_id": self.room_id,
            "section_id": self.section_id,
            "slot_id": self.slot_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TimetableEntry:
        """Deserialize a ``TimetableEntry`` from a dictionary."""
        mapping = _require_mapping(data, "TimetableEntry")
        _require_keys(
            mapping,
            (
                "entry_id",
                "course_id",
                "instructor_id",
                "room_id",
                "section_id",
                "slot_id",
            ),
            "TimetableEntry",
        )
        return cls(
            entry_id=mapping["entry_id"],
            course_id=mapping["course_id"],
            instructor_id=mapping["instructor_id"],
            room_id=mapping["room_id"],
            section_id=mapping["section_id"],
            slot_id=mapping["slot_id"],
        )


def _normalize_timetable_metadata(
    raw_metadata: Any,
    memo: dict[int, Any] | None = None,
) -> dict[str, Any]:
    """Validate and deep-clone ``Timetable.metadata`` preserving ``memo`` cycles."""
    if not issubclass(type(raw_metadata), Mapping):
        raise TypeError(
            f"metadata must be a mapping, got {type(raw_metadata).__name__}."
        )
    if memo is None:
        memo = {}
    normalized_metadata: dict[str, Any] = {}
    memo[id(raw_metadata)] = normalized_metadata
    _keep_alive_in_memo(raw_metadata, memo)
    for key, value in raw_metadata.items():
        key_type = type(key)
        if not issubclass(key_type, str):
            raise TypeError(
                f"metadata keys must be strings, got {key_type.__name__}."
            )
        plain_key = key if key_type is str else str.__str__(key)
        normalized_metadata[plain_key] = _clone_metadata_value(value, memo)
    return normalized_metadata


@dataclass
class Timetable:
    """Weekly timetable aggregate containing entries, lifecycle status, and metadata."""

    timetable_id: str
    entries: list[TimetableEntry] = field(default_factory=list)
    status: TimetableStatus = TimetableStatus.DRAFT
    term: str = DEFAULT_TERM
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.timetable_id = _require_non_empty_str(self.timetable_id, "timetable_id")
        if not issubclass(type(self.entries), (list, tuple)):
            raise TypeError(
                "entries must be a list or tuple of TimetableEntry instances, "
                f"got {type(self.entries).__name__}."
            )
        validated_entries: list[TimetableEntry] = []
        for idx, entry in enumerate(self.entries):
            if not issubclass(type(entry), TimetableEntry):
                raise TypeError(
                    f"entries[{idx}] must be a TimetableEntry, got {type(entry).__name__}."
                )
            validated_entries.append(entry)
        self.entries = validated_entries
        self.status = _coerce_enum(self.status, TimetableStatus, "status")
        self.term = _require_non_empty_str(self.term, "term")
        self.metadata = _normalize_timetable_metadata(self.metadata)

    def clone(self) -> Timetable:
        """Return a fully isolated deep copy of this timetable for safe validation."""
        cloned = Timetable(
            timetable_id=self.timetable_id,
            entries=[entry.clone() for entry in self.entries],
            status=self.status,
            term=self.term,
            metadata={},
        )
        memo: dict[int, Any] = {id(self): cloned}
        _keep_alive_in_memo(self, memo)
        cloned.metadata = _normalize_timetable_metadata(self.metadata, memo)
        return cloned

    def get_entry(self, entry_id: str) -> TimetableEntry | None:
        """Return the first entry matching ``entry_id``, or ``None`` if absent."""
        val_type = type(entry_id)
        if not issubclass(val_type, str):
            raise TypeError(
                f"entry_id must be a string, got {val_type.__name__}."
            )
        cleaned = str.strip(entry_id)
        if not cleaned:
            return None
        for entry in self.entries:
            if entry.entry_id == cleaned:
                return entry
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize this timetable to a JSON-compatible dictionary."""
        return {
            "timetable_id": self.timetable_id,
            "entries": [entry.to_dict() for entry in self.entries],
            "status": self.status.value,
            "term": self.term,
            "metadata": _clone_metadata_value(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Timetable:
        """Deserialize a ``Timetable`` from a dictionary."""
        mapping = _require_mapping(data, "Timetable")
        _require_keys(mapping, ("timetable_id",), "Timetable")
        raw_entries = mapping.get("entries", [])
        if not issubclass(type(raw_entries), (list, tuple)):
            raise TypeError(
                "Timetable.from_dict expected a list of entries, "
                f"got {type(raw_entries).__name__}."
            )
        entries = [TimetableEntry.from_dict(item) for item in raw_entries]
        return cls(
            timetable_id=mapping["timetable_id"],
            entries=entries,
            status=mapping.get("status", TimetableStatus.DRAFT),
            term=mapping.get("term", DEFAULT_TERM),
            metadata=mapping.get("metadata", {}),
        )


@dataclass
class SchedulePolicy:
    """Configurable scheduling & validation policies for UIT University."""

    strict_lecture_room_separation: bool = False
    avoid_friday_jummah: bool = True
    jummah_start: str = DEFAULT_JUMMAH_START
    jummah_end: str = DEFAULT_JUMMAH_END
    treat_placeholder_faculty_as_warning: bool = True
    term_type: TermType = TermType.FALL

    def __post_init__(self) -> None:
        self.strict_lecture_room_separation = _require_bool(
            self.strict_lecture_room_separation, "strict_lecture_room_separation"
        )
        self.avoid_friday_jummah = _require_bool(
            self.avoid_friday_jummah, "avoid_friday_jummah"
        )
        jummah_start, start_mins = _parse_time_to_minutes(
            self.jummah_start, "jummah_start"
        )
        jummah_end, end_mins = _parse_time_to_minutes(self.jummah_end, "jummah_end")
        if start_mins >= end_mins:
            raise ValueError(
                f"jummah_start ({jummah_start}) must be strictly before "
                f"jummah_end ({jummah_end})."
            )
        self.jummah_start = jummah_start
        self.jummah_end = jummah_end
        self.treat_placeholder_faculty_as_warning = _require_bool(
            self.treat_placeholder_faculty_as_warning,
            "treat_placeholder_faculty_as_warning",
        )
        self.term_type = _coerce_enum(self.term_type, TermType, "term_type")

    def overlaps_jummah(self, slot: TimeSlot) -> bool:
        """Return ``True`` iff ``slot`` overlaps the Friday Jummah prayer window."""
        if not issubclass(type(slot), TimeSlot):
            raise TypeError(f"slot must be a TimeSlot, got {type(slot).__name__}.")
        _, jummah_start_mins = _parse_time_to_minutes(self.jummah_start, "jummah_start")
        _, jummah_end_mins = _parse_time_to_minutes(self.jummah_end, "jummah_end")
        if jummah_start_mins >= jummah_end_mins:
            raise ValueError(
                f"jummah_start ({self.jummah_start}) must be strictly before "
                f"jummah_end ({self.jummah_end})."
            )
        if slot.day != JUMMAH_DAY:
            return False
        return (
            slot.start_minutes < jummah_end_mins
            and jummah_start_mins < slot.end_minutes
        )

    def clone(self) -> SchedulePolicy:
        """Return an independent copy of this policy."""
        return SchedulePolicy(
            strict_lecture_room_separation=self.strict_lecture_room_separation,
            avoid_friday_jummah=self.avoid_friday_jummah,
            jummah_start=self.jummah_start,
            jummah_end=self.jummah_end,
            treat_placeholder_faculty_as_warning=(
                self.treat_placeholder_faculty_as_warning
            ),
            term_type=self.term_type,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this policy to a JSON-compatible dictionary."""
        return {
            "strict_lecture_room_separation": self.strict_lecture_room_separation,
            "avoid_friday_jummah": self.avoid_friday_jummah,
            "jummah_start": self.jummah_start,
            "jummah_end": self.jummah_end,
            "treat_placeholder_faculty_as_warning": (
                self.treat_placeholder_faculty_as_warning
            ),
            "term_type": self.term_type.value,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SchedulePolicy:
        """Deserialize a ``SchedulePolicy`` from a dictionary."""
        mapping = _require_mapping(data, "SchedulePolicy")
        return cls(
            strict_lecture_room_separation=mapping.get(
                "strict_lecture_room_separation", False
            ),
            avoid_friday_jummah=mapping.get("avoid_friday_jummah", True),
            jummah_start=mapping.get("jummah_start", DEFAULT_JUMMAH_START),
            jummah_end=mapping.get("jummah_end", DEFAULT_JUMMAH_END),
            treat_placeholder_faculty_as_warning=mapping.get(
                "treat_placeholder_faculty_as_warning", True
            ),
            term_type=mapping.get("term_type", TermType.FALL),
        )


@dataclass
class ScheduleDataset:
    """Aggregate dataset holding courses, instructors, classrooms, sections, and slots."""

    courses: dict[str, Course] = field(default_factory=dict)
    instructors: dict[str, Instructor] = field(default_factory=dict)
    classrooms: dict[str, Classroom] = field(default_factory=dict)
    sections: dict[str, StudentSection] = field(default_factory=dict)
    time_slots: dict[str, TimeSlot] = field(default_factory=dict)
    working_days: list[str] = field(
        default_factory=lambda: list(DEFAULT_WORKING_DAYS)
    )
    policy: SchedulePolicy = field(default_factory=SchedulePolicy)

    def __post_init__(self) -> None:
        self.courses = _validate_entity_map(
            self.courses, Course, "course_id", "courses"
        )
        self.instructors = _validate_entity_map(
            self.instructors, Instructor, "instructor_id", "instructors"
        )
        self.classrooms = _validate_entity_map(
            self.classrooms, Classroom, "room_id", "classrooms"
        )
        self.sections = _validate_entity_map(
            self.sections, StudentSection, "section_id", "sections"
        )
        self.time_slots = _validate_entity_map(
            self.time_slots, TimeSlot, "slot_id", "time_slots"
        )
        raw_days = _require_str_list(
            self.working_days, "working_days", deduplicate=True
        )
        if not raw_days:
            raise ValueError("working_days must contain at least one weekday.")
        self.working_days = [
            _require_weekday(day, f"working_days[{idx}]")
            for idx, day in enumerate(raw_days)
        ]
        if not issubclass(type(self.policy), SchedulePolicy):
            raise TypeError(
                f"policy must be a SchedulePolicy, got {type(self.policy).__name__}."
            )

    # ------------------------------------------------------------------
    # Referential Check Helpers
    # ------------------------------------------------------------------
    def _check_course_references(self, course: Course) -> None:
        """Raise ``ReferentialIntegrityError`` if course references missing IDs."""
        conflicts: list[Conflict] = []
        if course.instructor_id not in self.instructors:
            conflicts.append(
                Conflict(
                    constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                    message=(
                        f"Course {course.course_id!r} references unknown "
                        f"instructor {course.instructor_id!r}."
                    ),
                    details=(
                        ("entity", "course"),
                        ("course_id", course.course_id),
                        ("missing_instructor_id", course.instructor_id),
                    ),
                )
            )
        if course.section_id not in self.sections:
            conflicts.append(
                Conflict(
                    constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                    message=(
                        f"Course {course.course_id!r} references unknown "
                        f"section {course.section_id!r}."
                    ),
                    details=(
                        ("entity", "course"),
                        ("course_id", course.course_id),
                        ("missing_section_id", course.section_id),
                    ),
                )
            )
        if conflicts:
            raise ReferentialIntegrityError(conflicts=conflicts)

    def _check_instructor_references(self, instructor: Instructor) -> None:
        """Raise ``ReferentialIntegrityError`` if instructor references missing slots."""
        conflicts: list[Conflict] = []
        for slot_id in instructor.available_slot_ids:
            if slot_id not in self.time_slots:
                conflicts.append(
                    Conflict(
                        constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                        message=(
                            f"Instructor {instructor.instructor_id!r} references "
                            f"unknown available slot {slot_id!r}."
                        ),
                        details=(
                            ("entity", "instructor"),
                            ("instructor_id", instructor.instructor_id),
                            ("missing_slot_id", slot_id),
                        ),
                    )
                )
        for slot_id in instructor.preferred_slot_ids:
            if slot_id not in self.time_slots:
                conflicts.append(
                    Conflict(
                        constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                        message=(
                            f"Instructor {instructor.instructor_id!r} references "
                            f"unknown preferred slot {slot_id!r}."
                        ),
                        details=(
                            ("entity", "instructor"),
                            ("instructor_id", instructor.instructor_id),
                            ("missing_slot_id", slot_id),
                        ),
                    )
                )
        if conflicts:
            raise ReferentialIntegrityError(conflicts=conflicts)

    # ------------------------------------------------------------------
    # CRUD: Courses (FR-01)
    # ------------------------------------------------------------------
    def add_course(self, course: Course, *, validate_refs: bool = False) -> Course:
        """Add a new course; raises ``DuplicateEntityError`` if ID exists."""
        if not issubclass(type(course), Course):
            raise TypeError(f"course must be a Course, got {type(course).__name__}.")
        _require_bool(validate_refs, "validate_refs")
        if course.course_id in self.courses:
            raise DuplicateEntityError(
                f"Course {course.course_id!r} already exists.",
                entity_type="Course",
                entity_id=course.course_id,
            )
        if validate_refs:
            self._check_course_references(course)
        self.courses[course.course_id] = course
        return course

    def update_course(self, course: Course, *, validate_refs: bool = False) -> Course:
        """Replace an existing course; raises ``EntityNotFoundError`` if absent."""
        if not issubclass(type(course), Course):
            raise TypeError(f"course must be a Course, got {type(course).__name__}.")
        _require_bool(validate_refs, "validate_refs")
        if course.course_id not in self.courses:
            raise EntityNotFoundError(
                f"Course {course.course_id!r} not found.",
                entity_type="Course",
                entity_id=course.course_id,
            )
        if validate_refs:
            self._check_course_references(course)
        self.courses[course.course_id] = course
        return course

    def remove_course(self, course_id: str) -> Course:
        """Remove and return a course by ID; raises ``EntityNotFoundError`` if absent."""
        valid_id = _require_non_empty_str(course_id, "course_id")
        if valid_id not in self.courses:
            raise EntityNotFoundError(
                f"Course {valid_id!r} not found.",
                entity_type="Course",
                entity_id=valid_id,
            )
        return self.courses.pop(valid_id)

    # ------------------------------------------------------------------
    # CRUD: Instructors (FR-02)
    # ------------------------------------------------------------------
    def add_instructor(
        self, instructor: Instructor, *, validate_refs: bool = False
    ) -> Instructor:
        """Add a new instructor; raises ``DuplicateEntityError`` if ID exists."""
        if not issubclass(type(instructor), Instructor):
            raise TypeError(
                f"instructor must be an Instructor, got {type(instructor).__name__}."
            )
        _require_bool(validate_refs, "validate_refs")
        if instructor.instructor_id in self.instructors:
            raise DuplicateEntityError(
                f"Instructor {instructor.instructor_id!r} already exists.",
                entity_type="Instructor",
                entity_id=instructor.instructor_id,
            )
        if validate_refs:
            self._check_instructor_references(instructor)
        self.instructors[instructor.instructor_id] = instructor
        return instructor

    def update_instructor(
        self, instructor: Instructor, *, validate_refs: bool = False
    ) -> Instructor:
        """Replace an existing instructor; raises ``EntityNotFoundError`` if absent."""
        if not issubclass(type(instructor), Instructor):
            raise TypeError(
                f"instructor must be an Instructor, got {type(instructor).__name__}."
            )
        _require_bool(validate_refs, "validate_refs")
        if instructor.instructor_id not in self.instructors:
            raise EntityNotFoundError(
                f"Instructor {instructor.instructor_id!r} not found.",
                entity_type="Instructor",
                entity_id=instructor.instructor_id,
            )
        if validate_refs:
            self._check_instructor_references(instructor)
        self.instructors[instructor.instructor_id] = instructor
        return instructor

    def remove_instructor(
        self, instructor_id: str, *, check_references: bool = False
    ) -> Instructor:
        """Remove and return an instructor by ID."""
        valid_id = _require_non_empty_str(instructor_id, "instructor_id")
        _require_bool(check_references, "check_references")
        if valid_id not in self.instructors:
            raise EntityNotFoundError(
                f"Instructor {valid_id!r} not found.",
                entity_type="Instructor",
                entity_id=valid_id,
            )
        if check_references:
            referring = self.get_courses_for_instructor(valid_id)
            if referring:
                conflicts = [
                    Conflict(
                        constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                        message=(
                            f"Cannot remove instructor {valid_id!r}: referenced by "
                            f"course {course.course_id!r}."
                        ),
                        details=(
                            ("entity", "instructor"),
                            ("instructor_id", valid_id),
                            ("referencing_course_id", course.course_id),
                        ),
                    )
                    for course in referring
                ]
                raise ReferentialIntegrityError(conflicts=conflicts)
        return self.instructors.pop(valid_id)

    # ------------------------------------------------------------------
    # CRUD: Classrooms (FR-03)
    # ------------------------------------------------------------------
    def add_classroom(self, classroom: Classroom) -> Classroom:
        """Add a new classroom; raises ``DuplicateEntityError`` if ID exists."""
        if not issubclass(type(classroom), Classroom):
            raise TypeError(
                f"classroom must be a Classroom, got {type(classroom).__name__}."
            )
        if classroom.room_id in self.classrooms:
            raise DuplicateEntityError(
                f"Classroom {classroom.room_id!r} already exists.",
                entity_type="Classroom",
                entity_id=classroom.room_id,
            )
        self.classrooms[classroom.room_id] = classroom
        return classroom

    def update_classroom(self, classroom: Classroom) -> Classroom:
        """Replace an existing classroom; raises ``EntityNotFoundError`` if absent."""
        if not issubclass(type(classroom), Classroom):
            raise TypeError(
                f"classroom must be a Classroom, got {type(classroom).__name__}."
            )
        if classroom.room_id not in self.classrooms:
            raise EntityNotFoundError(
                f"Classroom {classroom.room_id!r} not found.",
                entity_type="Classroom",
                entity_id=classroom.room_id,
            )
        self.classrooms[classroom.room_id] = classroom
        return classroom

    def remove_classroom(self, room_id: str) -> Classroom:
        """Remove and return a classroom by ID."""
        valid_id = _require_non_empty_str(room_id, "room_id")
        if valid_id not in self.classrooms:
            raise EntityNotFoundError(
                f"Classroom {valid_id!r} not found.",
                entity_type="Classroom",
                entity_id=valid_id,
            )
        return self.classrooms.pop(valid_id)

    # ------------------------------------------------------------------
    # CRUD: Student Sections (FR-10)
    # ------------------------------------------------------------------
    def add_section(self, section: StudentSection) -> StudentSection:
        """Add a new student section; raises ``DuplicateEntityError`` if ID exists."""
        if not issubclass(type(section), StudentSection):
            raise TypeError(
                f"section must be a StudentSection, got {type(section).__name__}."
            )
        if section.section_id in self.sections:
            raise DuplicateEntityError(
                f"StudentSection {section.section_id!r} already exists.",
                entity_type="StudentSection",
                entity_id=section.section_id,
            )
        self.sections[section.section_id] = section
        return section

    def update_section(self, section: StudentSection) -> StudentSection:
        """Replace an existing section; raises ``EntityNotFoundError`` if absent."""
        if not issubclass(type(section), StudentSection):
            raise TypeError(
                f"section must be a StudentSection, got {type(section).__name__}."
            )
        if section.section_id not in self.sections:
            raise EntityNotFoundError(
                f"StudentSection {section.section_id!r} not found.",
                entity_type="StudentSection",
                entity_id=section.section_id,
            )
        self.sections[section.section_id] = section
        return section

    def remove_section(
        self, section_id: str, *, check_references: bool = False
    ) -> StudentSection:
        """Remove and return a student section by ID."""
        valid_id = _require_non_empty_str(section_id, "section_id")
        _require_bool(check_references, "check_references")
        if valid_id not in self.sections:
            raise EntityNotFoundError(
                f"StudentSection {valid_id!r} not found.",
                entity_type="StudentSection",
                entity_id=valid_id,
            )
        if check_references:
            referring = self.get_courses_for_section(valid_id)
            if referring:
                conflicts = [
                    Conflict(
                        constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                        message=(
                            f"Cannot remove section {valid_id!r}: referenced by "
                            f"course {course.course_id!r}."
                        ),
                        details=(
                            ("entity", "section"),
                            ("section_id", valid_id),
                            ("referencing_course_id", course.course_id),
                        ),
                    )
                    for course in referring
                ]
                raise ReferentialIntegrityError(conflicts=conflicts)
        return self.sections.pop(valid_id)

    # ------------------------------------------------------------------
    # CRUD: Time Slots (FR-04)
    # ------------------------------------------------------------------
    def add_time_slot(self, time_slot: TimeSlot) -> TimeSlot:
        """Add a new time slot; raises ``DuplicateEntityError`` if ID exists."""
        if not issubclass(type(time_slot), TimeSlot):
            raise TypeError(
                f"time_slot must be a TimeSlot, got {type(time_slot).__name__}."
            )
        if time_slot.slot_id in self.time_slots:
            raise DuplicateEntityError(
                f"TimeSlot {time_slot.slot_id!r} already exists.",
                entity_type="TimeSlot",
                entity_id=time_slot.slot_id,
            )
        self.time_slots[time_slot.slot_id] = time_slot
        return time_slot

    def update_time_slot(self, time_slot: TimeSlot) -> TimeSlot:
        """Replace an existing time slot; raises ``EntityNotFoundError`` if absent."""
        if not issubclass(type(time_slot), TimeSlot):
            raise TypeError(
                f"time_slot must be a TimeSlot, got {type(time_slot).__name__}."
            )
        if time_slot.slot_id not in self.time_slots:
            raise EntityNotFoundError(
                f"TimeSlot {time_slot.slot_id!r} not found.",
                entity_type="TimeSlot",
                entity_id=time_slot.slot_id,
            )
        self.time_slots[time_slot.slot_id] = time_slot
        return time_slot

    def remove_time_slot(
        self, slot_id: str, *, check_references: bool = False
    ) -> TimeSlot:
        """Remove and return a time slot by ID."""
        valid_id = _require_non_empty_str(slot_id, "slot_id")
        _require_bool(check_references, "check_references")
        if valid_id not in self.time_slots:
            raise EntityNotFoundError(
                f"TimeSlot {valid_id!r} not found.",
                entity_type="TimeSlot",
                entity_id=valid_id,
            )
        if check_references:
            conflicts: list[Conflict] = []
            for instructor in self.instructors.values():
                if (
                    valid_id in instructor.available_slot_ids
                    or valid_id in instructor.preferred_slot_ids
                ):
                    conflicts.append(
                        Conflict(
                            constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                            message=(
                                f"Cannot remove time slot {valid_id!r}: referenced by "
                                f"instructor {instructor.instructor_id!r}."
                            ),
                            details=(
                                ("entity", "time_slot"),
                                ("slot_id", valid_id),
                                ("referencing_instructor_id", instructor.instructor_id),
                            ),
                        )
                    )
            if conflicts:
                raise ReferentialIntegrityError(conflicts=conflicts)
        return self.time_slots.pop(valid_id)

    # ------------------------------------------------------------------
    # Queries, Referential Diagnostics, Clone & Serialization
    # ------------------------------------------------------------------
    def get_courses_for_instructor(self, instructor_id: str) -> list[Course]:
        """Return all courses assigned to ``instructor_id`` (Single Source of Truth)."""
        valid_id = _require_non_empty_str(instructor_id, "instructor_id")
        return [
            course
            for course in self.courses.values()
            if course.instructor_id == valid_id
        ]

    def get_courses_for_section(self, section_id: str) -> list[Course]:
        """Return all courses assigned to ``section_id``."""
        valid_id = _require_non_empty_str(section_id, "section_id")
        return [
            course
            for course in self.courses.values()
            if course.section_id == valid_id
        ]

    def sorted_time_slots(self) -> list[TimeSlot]:
        """Return all time slots ordered chronologically by day and clock window."""
        return sorted(
            self.time_slots.values(),
            key=lambda slot: (
                slot.day_index,
                slot.start_minutes,
                slot.end_minutes,
                slot.slot_id,
            ),
        )

    def validate_references(self) -> list[Conflict]:
        """Return all ``C-REF`` conflicts for dangling foreign keys in this dataset."""
        conflicts: list[Conflict] = []
        for course in self.courses.values():
            if course.instructor_id not in self.instructors:
                conflicts.append(
                    Conflict(
                        constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                        message=(
                            f"Course {course.course_id!r} references unknown "
                            f"instructor {course.instructor_id!r}."
                        ),
                        details=(
                            ("entity", "course"),
                            ("course_id", course.course_id),
                            ("missing_instructor_id", course.instructor_id),
                        ),
                    )
                )
            if course.section_id not in self.sections:
                conflicts.append(
                    Conflict(
                        constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                        message=(
                            f"Course {course.course_id!r} references unknown "
                            f"section {course.section_id!r}."
                        ),
                        details=(
                            ("entity", "course"),
                            ("course_id", course.course_id),
                            ("missing_section_id", course.section_id),
                        ),
                    )
                )
        for instructor in self.instructors.values():
            for slot_id in instructor.available_slot_ids:
                if slot_id not in self.time_slots:
                    conflicts.append(
                        Conflict(
                            constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                            message=(
                                f"Instructor {instructor.instructor_id!r} references "
                                f"unknown available slot {slot_id!r}."
                            ),
                            details=(
                                ("entity", "instructor"),
                                ("instructor_id", instructor.instructor_id),
                                ("missing_slot_id", slot_id),
                            ),
                        )
                    )
            for slot_id in instructor.preferred_slot_ids:
                if slot_id not in self.time_slots:
                    conflicts.append(
                        Conflict(
                            constraint_id=CONSTRAINT_REFERENTIAL_INTEGRITY,
                            message=(
                                f"Instructor {instructor.instructor_id!r} references "
                                f"unknown preferred slot {slot_id!r}."
                            ),
                            details=(
                                ("entity", "instructor"),
                                ("instructor_id", instructor.instructor_id),
                                ("missing_slot_id", slot_id),
                            ),
                        )
                    )
        return conflicts

    def clone(self) -> ScheduleDataset:
        """Return a deep-cloned independent copy of this dataset."""
        return ScheduleDataset(
            courses={cid: c.clone() for cid, c in self.courses.items()},
            instructors={iid: i.clone() for iid, i in self.instructors.items()},
            classrooms={rid: r.clone() for rid, r in self.classrooms.items()},
            sections={sid: s.clone() for sid, s in self.sections.items()},
            time_slots=dict(self.time_slots),
            working_days=list(self.working_days),
            policy=self.policy.clone(),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize this dataset into canonical JSON v1.0 dictionary format."""
        return {
            "schema_version": SCHEMA_VERSION,
            "working_days": list(self.working_days),
            "policy": self.policy.to_dict(),
            "sections": [section.to_dict() for section in self.sections.values()],
            "classrooms": [room.to_dict() for room in self.classrooms.values()],
            "instructors": [inst.to_dict() for inst in self.instructors.values()],
            "time_slots": [slot.to_dict() for slot in self.time_slots.values()],
            "courses": [course.to_dict() for course in self.courses.values()],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ScheduleDataset:
        """Deserialize a ``ScheduleDataset`` from JSON v1.0 list or dict format."""
        mapping = _require_mapping(data, "ScheduleDataset")
        if "schema_version" in mapping:
            version = mapping["schema_version"]
            version_type = type(version)
            if not issubclass(version_type, str):
                raise TypeError(
                    "ScheduleDataset.from_dict 'schema_version' must be a str, "
                    f"got {version_type.__name__}."
                )
            plain_version = version if version_type is str else str.__str__(version)
            if str.strip(plain_version) != SCHEMA_VERSION:
                raise ValueError(
                    f"Unsupported ScheduleDataset schema_version: {plain_version!r} "
                    f"(expected {SCHEMA_VERSION!r})."
                )

        sections = _load_entity_collection(
            mapping.get("sections", []),
            "sections",
            "StudentSection",
            "section_id",
            StudentSection.from_dict,
        )
        classrooms = _load_entity_collection(
            mapping.get("classrooms", []),
            "classrooms",
            "Classroom",
            "room_id",
            Classroom.from_dict,
        )
        instructors = _load_entity_collection(
            mapping.get("instructors", []),
            "instructors",
            "Instructor",
            "instructor_id",
            Instructor.from_dict,
        )
        time_slots = _load_entity_collection(
            mapping.get("time_slots", []),
            "time_slots",
            "TimeSlot",
            "slot_id",
            TimeSlot.from_dict,
        )
        courses = _load_entity_collection(
            mapping.get("courses", []),
            "courses",
            "Course",
            "course_id",
            Course.from_dict,
        )
        working_days = mapping.get("working_days", list(DEFAULT_WORKING_DAYS))
        policy = (
            SchedulePolicy.from_dict(mapping["policy"])
            if "policy" in mapping
            else SchedulePolicy()
        )
        return cls(
            courses=courses,
            instructors=instructors,
            classrooms=classrooms,
            sections=sections,
            time_slots=time_slots,
            working_days=working_days,
            policy=policy,
        )


__all__ = [
    "AIEditProposal",
    "Classroom",
    "Conflict",
    "ConflictSeverity",
    "Course",
    "Instructor",
    "RoomType",
    "ScheduleDataset",
    "SchedulePolicy",
    "SoftMetrics",
    "StudentSection",
    "TermType",
    "TimeSlot",
    "Timetable",
    "TimetableEntry",
    "TimetableStatus",
]
