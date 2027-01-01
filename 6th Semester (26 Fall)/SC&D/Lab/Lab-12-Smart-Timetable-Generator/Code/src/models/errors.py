"""Domain exception hierarchy and fault-tolerance decorator.

Implements the strict custom exception tree required by ``PROJECT.md`` Section 1
(SDC Lab 05) and the ``@safe_operation`` resilience decorator (SDC Lab 06).
"""

from __future__ import annotations

from collections import ChainMap, Counter, OrderedDict, UserDict, defaultdict
from collections.abc import Iterable, Mapping
import copy
import copyreg
from functools import WRAPPER_ASSIGNMENTS
import math
import types
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Callable, Final, ParamSpec, TypeVar, overload
import weakref

if TYPE_CHECKING:
    from .entities import Conflict

_P = ParamSpec("_P")
_R = TypeVar("_R")
_F = TypeVar("_F")
_UNSET: Final[object] = object()
_ATOMIC_FALLBACK_TYPES: Final[frozenset[type[Any]]] = frozenset(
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


def _to_plain_str(value: str) -> str:
    """Return an exact ``str`` for ``value`` without invoking subclass overrides."""
    return value if type(value) is str else str.__str__(value)


class TimetableError(Exception):
    """Base domain exception for all Smart Timetable Generator failures."""

    def __init__(self, message: str = "") -> None:
        normalized = (
            _to_plain_str(message) if issubclass(type(message), str) else message
        )
        super().__init__(normalized)


def _validate_conflict_item(item: Any, index: int) -> None:
    """Structurally validate a ``Conflict`` item without circularly importing entities."""
    if isinstance(
        item,
        (str, bytes, bytearray, memoryview, Mapping, int, float, bool, type),
    ):
        raise TypeError(
            f"conflicts[{index}] must be a Conflict instance, "
            f"got {type(item).__name__}."
        )
    constraint_id: Any = getattr(item, "constraint_id", None)
    conflict_message: Any = getattr(item, "message", None)
    if (
        not issubclass(type(constraint_id), str)
        or not str.strip(constraint_id)
        or not issubclass(type(conflict_message), str)
        or not str.strip(conflict_message)
    ):
        raise TypeError(
            f"conflicts[{index}] must be a Conflict instance with non-empty "
            f"string 'constraint_id' and 'message' attributes, "
            f"got {type(item).__name__}."
        )


class ValidationError(TimetableError):
    """Raised when deterministic validation detects constraint or schema violations."""

    def __init__(
        self,
        message: str = "",
        conflicts: Iterable[Conflict] | None = None,
    ) -> None:
        raw_conflicts: Any = conflicts
        if raw_conflicts is None:
            validated_conflicts: list[Conflict] = []
        else:
            if isinstance(
                raw_conflicts, (str, bytes, bytearray, memoryview, Mapping)
            ):
                raise TypeError(
                    "conflicts must be an iterable of Conflict instances, "
                    f"not {type(raw_conflicts).__name__}."
                )
            if not isinstance(raw_conflicts, Iterable):
                raise TypeError(
                    "conflicts must be an iterable of Conflict instances, "
                    f"got {type(raw_conflicts).__name__}."
                )
            validated_conflicts = list(raw_conflicts)
            for idx, item in enumerate(validated_conflicts):
                _validate_conflict_item(item, idx)
        self.conflicts: list[Conflict] = validated_conflicts
        raw_message: Any = message
        if issubclass(type(raw_message), str) and str.strip(raw_message):
            resolved_message = _to_plain_str(raw_message)
        elif self.conflicts:
            resolved_message = "; ".join(
                f"[{_to_plain_str(conflict.constraint_id)}] "
                f"{_to_plain_str(conflict.message)}"
                for conflict in self.conflicts
            )
        else:
            resolved_message = "Timetable validation failed."
        super().__init__(resolved_message)


class ConflictError(ValidationError):
    """Raised for hard resource overlap violations (C-01, C-02, C-03)."""


class CapacityError(ValidationError):
    """Raised when assigned room capacity is smaller than student section size (C-05)."""


class RoomTypeError(ValidationError):
    """Raised when room type does not satisfy course requirements (C-06)."""


class AvailabilityError(ValidationError):
    """Raised when an instructor is unavailable at an assigned time slot (C-04)."""


class ReferentialIntegrityError(ValidationError):
    """Raised when an entity references a missing ID or deletion is blocked (C-REF)."""


class DuplicateEntityError(TimetableError):
    """Raised when inserting an entity whose unique identifier already exists."""

    def __init__(
        self,
        message: str = "",
        *,
        entity_type: str = "",
        entity_id: str = "",
    ) -> None:
        raw_type: Any = entity_type
        raw_id: Any = entity_id
        plain_type = _to_plain_str(raw_type) if issubclass(type(raw_type), str) else ""
        plain_id = _to_plain_str(raw_id) if issubclass(type(raw_id), str) else ""
        self.entity_type: str = plain_type
        self.entity_id: str = plain_id
        raw_message: Any = message
        if issubclass(type(raw_message), str) and str.strip(raw_message):
            resolved_message = _to_plain_str(raw_message)
        else:
            resolved_message = (
                f"Duplicate {plain_type or 'entity'} ID: {plain_id!r}."
            )
        super().__init__(resolved_message)


class EntityNotFoundError(TimetableError):
    """Raised when looking up, updating, or removing an absent entity identifier."""

    def __init__(
        self,
        message: str = "",
        *,
        entity_type: str = "",
        entity_id: str = "",
    ) -> None:
        raw_type: Any = entity_type
        raw_id: Any = entity_id
        plain_type = _to_plain_str(raw_type) if issubclass(type(raw_type), str) else ""
        plain_id = _to_plain_str(raw_id) if issubclass(type(raw_id), str) else ""
        self.entity_type: str = plain_type
        self.entity_id: str = plain_id
        raw_message: Any = message
        if issubclass(type(raw_message), str) and str.strip(raw_message):
            resolved_message = _to_plain_str(raw_message)
        else:
            resolved_message = (
                f"{plain_type or 'Entity'} not found: {plain_id!r}."
            )
        super().__init__(resolved_message)


class StorageError(TimetableError):
    """Raised on missing, unreadable, corrupt, or invalid persistence files."""


class PDFImportError(TimetableError):
    """Raised on malformed or unparseable UIT e-du Smartz PDF timetables."""


class AIServiceError(TimetableError):
    """Raised on Gemini API / AI provider transport, auth, quota, or parse errors."""


def _keep_alive_in_memo(value: Any, memo: dict[int, Any]) -> None:
    """Keep ``value`` referenced for ``memo``'s lifetime to prevent ``id()`` reuse.

    Uses the stdlib ``copy._keep_alive`` convention (``memo[id(memo)]``) so
    ``_clone_fallback`` and ``copy.deepcopy(..., memo)`` share one keep-alive store.
    """
    keep_alive_key = id(memo)
    try:
        memo[keep_alive_key].append(value)
    except KeyError:
        memo[keep_alive_key] = [value]


def _reconstruct_fallback(
    value: Any,
    memo: dict[int, Any],
    func: Callable[..., Any],
    args: Any,
    state: Any = None,
    listiter: Iterable[Any] | None = None,
    dictiter: Iterable[tuple[Any, Any]] | None = None,
    state_setter: Callable[[Any, Any], Any] | None = None,
) -> Any:
    """Reconstruct a reduced object while recursing through ``_clone_fallback``."""
    obj_id = id(value)
    raw_args: Iterable[Any] = (
        tuple.__iter__(args) if issubclass(type(args), tuple) else args
    )
    cloned_args = tuple(_clone_fallback(arg, memo) for arg in raw_args)
    if obj_id in memo:
        return memo[obj_id]

    cloned = func(*cloned_args)
    if obj_id in memo:
        return memo[obj_id]
    memo[obj_id] = cloned
    _keep_alive_in_memo(value, memo)

    if state is not None:
        cloned_state = _clone_fallback(state, memo)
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
            cloned.append(_clone_fallback(item, memo))

    if dictiter is not None:
        for key, item in dictiter:
            cloned[_clone_fallback(key, memo)] = _clone_fallback(item, memo)

    return cloned


def _clone_fallback(value: Any, memo: dict[int, Any] | None = None) -> Any:
    """Deep-clone a fallback value with cycle safety, keep-alive, and ``MappingProxyType``."""
    if memo is None:
        memo = {}
    obj_id = id(value)
    if obj_id in memo:
        return memo[obj_id]

    cls = type(value)
    if cls in _ATOMIC_FALLBACK_TYPES or issubclass(cls, type):
        return value

    if cls is MappingProxyType:
        cloned_backing: dict[Any, Any] = {}
        cloned_proxy: MappingProxyType[Any, Any] = MappingProxyType(cloned_backing)
        memo[obj_id] = cloned_proxy
        _keep_alive_in_memo(value, memo)
        for key, item in value.items():
            cloned_backing[_clone_fallback(key, memo)] = _clone_fallback(item, memo)
        return cloned_proxy

    if cls is dict:
        copied_dict: dict[Any, Any] = {}
        memo[obj_id] = copied_dict
        _keep_alive_in_memo(value, memo)
        for key, item in value.items():
            copied_dict[_clone_fallback(key, memo)] = _clone_fallback(item, memo)
        return copied_dict

    if cls is OrderedDict:
        copied_od: OrderedDict[Any, Any] = OrderedDict()
        memo[obj_id] = copied_od
        _keep_alive_in_memo(value, memo)
        for key, item in value.items():
            copied_od[_clone_fallback(key, memo)] = _clone_fallback(item, memo)
        return copied_od

    if cls is Counter:
        copied_counter: Counter[Any] = Counter()
        memo[obj_id] = copied_counter
        _keep_alive_in_memo(value, memo)
        for key, item in value.items():
            copied_counter[_clone_fallback(key, memo)] = _clone_fallback(item, memo)
        return copied_counter

    if cls is defaultdict:
        copied_dd: defaultdict[Any, Any] = defaultdict(None)
        memo[obj_id] = copied_dd
        _keep_alive_in_memo(value, memo)
        copied_dd.default_factory = _clone_fallback(value.default_factory, memo)
        for key, item in value.items():
            copied_dd[_clone_fallback(key, memo)] = _clone_fallback(item, memo)
        return copied_dd

    if cls is UserDict:
        copied_ud: UserDict[Any, Any] = UserDict()
        memo[obj_id] = copied_ud
        _keep_alive_in_memo(value, memo)
        for attr, attr_val in value.__dict__.items():
            copied_ud.__dict__[attr] = _clone_fallback(attr_val, memo)
        return copied_ud

    if cls is ChainMap:
        copied_cm: ChainMap[Any, Any] = ChainMap()
        memo[obj_id] = copied_cm
        _keep_alive_in_memo(value, memo)
        for attr, attr_val in value.__dict__.items():
            copied_cm.__dict__[attr] = _clone_fallback(attr_val, memo)
        return copied_cm

    if cls is list:
        copied_list: list[Any] = []
        memo[obj_id] = copied_list
        _keep_alive_in_memo(value, memo)
        for item in value:
            copied_list.append(_clone_fallback(item, memo))
        return copied_list

    if cls is tuple:
        items = [_clone_fallback(item, memo) for item in value]
        if obj_id in memo:
            return memo[obj_id]
        copied_tuple = tuple(items)
        memo[obj_id] = copied_tuple
        _keep_alive_in_memo(value, memo)
        return copied_tuple

    if cls is set:
        copied_set: set[Any] = set()
        memo[obj_id] = copied_set
        _keep_alive_in_memo(value, memo)
        for item in value:
            copied_set.add(_clone_fallback(item, memo))
        return copied_set

    if cls is frozenset:
        copied_frozenset = frozenset(_clone_fallback(item, memo) for item in value)
        if obj_id in memo:
            return memo[obj_id]
        memo[obj_id] = copied_frozenset
        _keep_alive_in_memo(value, memo)
        return copied_frozenset

    if cls is bytearray:
        copied_ba = bytearray(value)
        memo[obj_id] = copied_ba
        _keep_alive_in_memo(value, memo)
        return copied_ba

    if cls is types.MethodType:
        cloned_self = _clone_fallback(value.__self__, memo)
        if obj_id in memo:
            return memo[obj_id]
        copied_method = types.MethodType(value.__func__, cloned_self)
        memo[obj_id] = copied_method
        _keep_alive_in_memo(value, memo)
        return copied_method

    if getattr(cls, "__deepcopy__", None) is not None:
        return copy.deepcopy(value, memo)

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
    return _reconstruct_fallback(value, memo, *rv_parts)


def _copy_wrapper_metadata(
    wrapper: Callable[..., Any],
    target: Callable[..., Any],
) -> None:
    """Copy conforming wrapper metadata without crashing on mocks or proxies."""
    for attr in WRAPPER_ASSIGNMENTS:
        try:
            value: Any = getattr(target, attr)
        except AttributeError:
            continue
        if attr in ("__name__", "__qualname__"):
            if issubclass(type(value), str):
                plain_str = value if type(value) is str else str.__str__(value)
                setattr(wrapper, attr, plain_str)
        elif attr in ("__module__", "__doc__"):
            if value is None:
                setattr(wrapper, attr, None)
            elif issubclass(type(value), str):
                plain_str = value if type(value) is str else str.__str__(value)
                setattr(wrapper, attr, plain_str)
        elif attr == "__annotations__":
            if issubclass(type(value), dict):
                setattr(wrapper, attr, dict(dict.items(value)))
        elif attr == "__type_params__":
            if issubclass(type(value), tuple):
                setattr(wrapper, attr, tuple(tuple.__iter__(value)))

    target_dict: Any = getattr(target, "__dict__", None)
    wrapper_dict: Any = getattr(wrapper, "__dict__", None)
    if issubclass(type(target_dict), dict) and issubclass(type(wrapper_dict), dict):
        for key, val in dict.items(target_dict):
            if issubclass(type(key), str):
                plain_key = key if type(key) is str else str.__str__(key)
                if plain_key not in WRAPPER_ASSIGNMENTS:
                    wrapper_dict[plain_key] = val
    setattr(wrapper, "__wrapped__", target)


@overload
def safe_operation(func: Callable[_P, _R]) -> Callable[_P, _R]: ...


@overload
def safe_operation(
    func: None = None,
    *,
    error_cls: type[TimetableError] = TimetableError,
    operation_name: str | None = None,
    reraise_domain: bool = True,
    check_finite: bool = False,
    on_error: Callable[[Exception], None] | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]: ...


@overload
def safe_operation(
    func: None = None,
    *,
    error_cls: type[TimetableError] = TimetableError,
    operation_name: str | None = None,
    reraise_domain: bool = True,
    fallback: _F,
    check_finite: bool = False,
    on_error: Callable[[Exception], None] | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R | _F]]: ...


def safe_operation(
    func: Callable[_P, _R] | None = None,
    *,
    error_cls: type[TimetableError] = TimetableError,
    operation_name: str | None = None,
    reraise_domain: bool = True,
    fallback: Any = _UNSET,
    check_finite: bool = False,
    on_error: Callable[[Exception], None] | None = None,
) -> Callable[_P, Any] | Callable[[Callable[_P, _R]], Callable[_P, Any]]:
    """Fault-tolerance decorator wrapping operations in domain-safe error handling.

    Supports both bare ``@safe_operation`` and parameterized
    ``@safe_operation(error_cls=..., fallback=..., check_finite=...)`` forms.
    Unexpected ``Exception`` instances are converted into ``error_cls`` (with
    ``__cause__`` preserved) or replaced by a deep copy of ``fallback``.
    ``KeyboardInterrupt`` and ``SystemExit`` are never caught.
    """
    if func is not None and not callable(func):
        raise TypeError("func must be callable or None.")
    raw_error_cls: Any = error_cls
    if not (
        issubclass(type(raw_error_cls), type)
        and issubclass(raw_error_cls, TimetableError)
    ):
        raise TypeError("error_cls must be a TimetableError subclass.")
    raw_op_name: Any = operation_name
    if raw_op_name is not None and not issubclass(type(raw_op_name), str):
        raise TypeError("operation_name must be a string or None.")
    raw_reraise: Any = reraise_domain
    if type(raw_reraise) is not bool:
        raise TypeError("reraise_domain must be a bool.")
    raw_check_finite: Any = check_finite
    if type(raw_check_finite) is not bool:
        raise TypeError("check_finite must be a bool.")
    if on_error is not None and not callable(on_error):
        raise TypeError("on_error must be callable or None.")

    cleaned_operation_name = (
        str.strip(raw_op_name) if raw_op_name is not None else ""
    )
    frozen_fallback: Any = (
        _clone_fallback(fallback) if fallback is not _UNSET else _UNSET
    )

    def _decorate(target: Callable[_P, _R]) -> Callable[_P, Any]:
        if not callable(target):
            raise TypeError("target must be callable.")
        raw_name: Any = getattr(target, "__name__", None)
        cleaned_raw_name = (
            str.strip(raw_name) if issubclass(type(raw_name), str) else ""
        )
        fallback_label = cleaned_raw_name or type(target).__name__
        op_label = cleaned_operation_name or fallback_label

        def _wrapper(*args: _P.args, **kwargs: _P.kwargs) -> Any:
            try:
                result: Any = target(*args, **kwargs)
                if (
                    check_finite
                    and issubclass(type(result), float)
                    and not math.isfinite(result)
                ):
                    raise ValueError(
                        f"{op_label} produced a non-finite float: {result!r}"
                    )
                return result
            except TimetableError as exc:
                if on_error is not None:
                    on_error(exc)
                if reraise_domain:
                    raise
                if frozen_fallback is not _UNSET:
                    return _clone_fallback(frozen_fallback)
                raise error_cls(f"{op_label} failed: {exc}") from exc
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
                if frozen_fallback is not _UNSET:
                    return _clone_fallback(frozen_fallback)
                raise error_cls(f"{op_label} failed: {exc}") from exc

        _copy_wrapper_metadata(_wrapper, target)
        return _wrapper

    if func is not None:
        return _decorate(func)
    return _decorate


__all__ = [
    "AIServiceError",
    "AvailabilityError",
    "CapacityError",
    "ConflictError",
    "DuplicateEntityError",
    "EntityNotFoundError",
    "PDFImportError",
    "ReferentialIntegrityError",
    "RoomTypeError",
    "StorageError",
    "TimetableError",
    "ValidationError",
    "safe_operation",
]
