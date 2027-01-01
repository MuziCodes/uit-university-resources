"""Comprehensive unit tests for Domain Models, Config, and Errors (M1).

Follows SDC Lab 09 TDD standards using standard-library ``unittest`` with zero
GUI or network dependencies.
"""

from __future__ import annotations

import ast
from collections import ChainMap, Counter, OrderedDict, UserDict, defaultdict, deque
from collections.abc import Iterator, Mapping
import copy
from dataclasses import FrozenInstanceError, dataclass
from decimal import Decimal
from enum import Enum
from fractions import Fraction
import functools
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from types import MappingProxyType, SimpleNamespace
from typing import Any, NamedTuple
import unittest
from unittest.mock import MagicMock, Mock
import weakref

import src.models as models_pkg
from src.models.errors import _clone_fallback
from src.models import (
    AIEditProposal,
    AIServiceError,
    AvailabilityError,
    CONSTRAINT_DUPLICATE_ENTRY,
    CONSTRAINT_INSTRUCTOR_AVAILABILITY,
    CONSTRAINT_INSTRUCTOR_OVERLAP,
    CONSTRAINT_PLACEHOLDER_WARNING,
    CONSTRAINT_REFERENTIAL_INTEGRITY,
    CONSTRAINT_ROOM_CAPACITY,
    CONSTRAINT_ROOM_OVERLAP,
    CONSTRAINT_ROOM_TYPE,
    CONSTRAINT_SECTION_OVERLAP,
    CapacityError,
    Classroom,
    Conflict,
    ConflictError,
    ConflictSeverity,
    Course,
    DEFAULT_JUMMAH_END,
    DEFAULT_JUMMAH_START,
    DEFAULT_WORKING_DAYS,
    DuplicateEntityError,
    EDUSMARTZ_COLORS,
    EXTENDED_WORKING_DAYS,
    EntityNotFoundError,
    FALL_2026_ACADEMIC_CALENDAR,
    FALL_2026_CALENDAR_REF,
    GEMINI_API_KEY_HEADER,
    GEMINI_GENERATE_ENDPOINT_TEMPLATE,
    GEMINI_MIN_MAX_OUTPUT_TOKENS,
    GEMINI_MODEL_FALLBACK_CHAIN,
    Instructor,
    LAB12_BASELINE_SLOT_PRESETS,
    LAB12_SLOT_DURATION_MINUTES,
    LAB_CONTACT_HOURS_PER_CREDIT,
    PDFImportError,
    REGULAR_TERM_SESSION_MULTIPLIER,
    ReferentialIntegrityError,
    RoomType,
    RoomTypeError,
    SCHEMA_VERSION,
    SUMMER_TERM_SESSION_MULTIPLIER,
    ScheduleDataset,
    SchedulePolicy,
    SoftMetrics,
    StorageError,
    StudentSection,
    THEORY_CONTACT_HOURS_PER_CREDIT,
    TermType,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableError,
    TimetableStatus,
    UIT_BRAND_COLORS,
    UIT_FACILITY_CATALOG,
    UIT_LAB_CAPACITIES,
    UIT_LAB_DURATION_MINUTES,
    UIT_LAB_SLOT_PRESETS,
    UIT_LECTURE_DURATION_MINUTES,
    UIT_LECTURE_SLOT_PRESETS,
    UIT_ROOM_TYPE_DEFAULTS,
    VALID_AI_PROPOSAL_ACTIONS,
    ValidationError,
    WEEKDAYS_ORDER,
    safe_operation,
)


class TestModelEnums(unittest.TestCase):
    """Verify domain enum string values and domain helper properties."""

    def test_room_type_values_and_is_lab(self) -> None:
        """RoomType exposes exact string values and accurate is_lab semantics."""
        self.assertEqual(RoomType.LECTURE.value, "lecture")
        self.assertEqual(RoomType.COMPUTER_LAB.value, "computer_lab")
        self.assertEqual(RoomType.HARDWARE_LAB.value, "hardware_lab")
        self.assertEqual(RoomType.AUDITORIUM.value, "auditorium")
        for member in RoomType:
            self.assertIsInstance(member, str)

        self.assertFalse(RoomType.LECTURE.is_lab)
        self.assertFalse(RoomType.AUDITORIUM.is_lab)
        self.assertTrue(RoomType.COMPUTER_LAB.is_lab)
        self.assertTrue(RoomType.HARDWARE_LAB.is_lab)

    def test_status_term_and_severity_enums(self) -> None:
        """TimetableStatus, TermType, and ConflictSeverity match contracts."""
        self.assertEqual(
            [s.value for s in TimetableStatus],
            ["draft", "approved", "invalid"],
        )
        self.assertEqual(
            [t.value for t in TermType],
            ["Fall", "Spring", "Summer"],
        )
        self.assertEqual(TermType.FALL.session_multiplier, 1)
        self.assertEqual(TermType.SPRING.session_multiplier, 1)
        self.assertEqual(TermType.SUMMER.session_multiplier, 2)
        self.assertEqual(
            [c.value for c in ConflictSeverity],
            ["error", "warning"],
        )


class TestConfigConstants(unittest.TestCase):
    """Verify verified UIT University institutional constants and immutability."""

    def test_weekdays_and_working_days_chronological(self) -> None:
        """Weekdays are strictly chronological Monday..Sunday (never alphabetical)."""
        self.assertEqual(
            WEEKDAYS_ORDER,
            (
                "Monday",
                "Tuesday",
                "Wednesday",
                "Thursday",
                "Friday",
                "Saturday",
                "Sunday",
            ),
        )
        self.assertEqual(
            DEFAULT_WORKING_DAYS,
            ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"),
        )
        self.assertEqual(
            EXTENDED_WORKING_DAYS,
            ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"),
        )

    def test_uit_branding_calendar_capacities_and_presets(self) -> None:
        """UIT branding palettes, calendar, capacities, presets, and Gemini constants."""
        self.assertEqual(UIT_BRAND_COLORS["primary_blue"], "#0851A0")
        self.assertEqual(UIT_BRAND_COLORS["deep_blue"], "#06366B")
        self.assertEqual(UIT_BRAND_COLORS["crimson"], "#890C25")
        self.assertEqual(UIT_BRAND_COLORS["gold"], "#C89B3C")

        self.assertEqual(EDUSMARTZ_COLORS["primary"], "#3699FF")
        self.assertEqual(EDUSMARTZ_COLORS["success"], "#1BC5BD")
        self.assertEqual(EDUSMARTZ_COLORS["danger"], "#F64E60")
        self.assertEqual(EDUSMARTZ_COLORS["warning"], "#FFA800")

        with self.assertRaises(TypeError):
            UIT_BRAND_COLORS["primary_blue"] = "#000000"  # type: ignore[index]
        with self.assertRaises(TypeError):
            EDUSMARTZ_COLORS["primary"] = "#000000"  # type: ignore[index]

        self.assertEqual(FALL_2026_CALENDAR_REF, "REF: FINAL.AC/FA26/31/08/2026")
        self.assertEqual(len(FALL_2026_ACADEMIC_CALENDAR), 18)
        with self.assertRaises(TypeError):
            FALL_2026_ACADEMIC_CALENDAR[0]["event"] = "Modified"  # type: ignore[index]

        expected_caps = {
            "CL-I": 72,
            "CL-II": 50,
            "CL-III": 57,
            "CL-IV": 50,
            "CL-V": 30,
            "CL-VI": 48,
            "CL-VII": 40,
            "CL-LIB": 37,
            "FYP LAB": 12,
            "AUDI": 200,
        }
        self.assertEqual(dict(UIT_LAB_CAPACITIES), expected_caps)
        self.assertGreaterEqual(len(UIT_FACILITY_CATALOG), 20)

        self.assertEqual(len(UIT_LECTURE_SLOT_PRESETS), 9)
        for idx, (start, end) in enumerate(UIT_LECTURE_SLOT_PRESETS):
            slot = TimeSlot(f"LEC-{idx}", "Monday", start, end, is_lab_slot=False)
            self.assertEqual(slot.duration_minutes, UIT_LECTURE_DURATION_MINUTES)

        self.assertEqual(len(UIT_LAB_SLOT_PRESETS), 7)
        for idx, (start, end) in enumerate(UIT_LAB_SLOT_PRESETS):
            slot = TimeSlot(f"LAB-{idx}", "Monday", start, end, is_lab_slot=True)
            self.assertEqual(slot.duration_minutes, UIT_LAB_DURATION_MINUTES)

        self.assertEqual(len(LAB12_BASELINE_SLOT_PRESETS), 6)
        for idx, (start, end) in enumerate(LAB12_BASELINE_SLOT_PRESETS):
            slot = TimeSlot(f"B-{idx}", "Monday", start, end, is_lab_slot=False)
            self.assertEqual(slot.duration_minutes, LAB12_SLOT_DURATION_MINUTES)

        self.assertEqual(THEORY_CONTACT_HOURS_PER_CREDIT, 1)
        self.assertEqual(LAB_CONTACT_HOURS_PER_CREDIT, 3)
        self.assertEqual(REGULAR_TERM_SESSION_MULTIPLIER, 1)
        self.assertEqual(SUMMER_TERM_SESSION_MULTIPLIER, 2)
        self.assertEqual(DEFAULT_JUMMAH_START, "12:30")
        self.assertEqual(DEFAULT_JUMMAH_END, "14:25")

        self.assertEqual(
            (
                CONSTRAINT_INSTRUCTOR_OVERLAP,
                CONSTRAINT_ROOM_OVERLAP,
                CONSTRAINT_SECTION_OVERLAP,
                CONSTRAINT_INSTRUCTOR_AVAILABILITY,
                CONSTRAINT_ROOM_CAPACITY,
                CONSTRAINT_ROOM_TYPE,
                CONSTRAINT_REFERENTIAL_INTEGRITY,
                CONSTRAINT_DUPLICATE_ENTRY,
                CONSTRAINT_PLACEHOLDER_WARNING,
            ),
            (
                "C-01",
                "C-02",
                "C-03",
                "C-04",
                "C-05",
                "C-06",
                "C-REF",
                "C-DUP",
                "C-W-PLACEHOLDER",
            ),
        )

        self.assertEqual(GEMINI_API_KEY_HEADER, "x-goog-api-key")
        self.assertNotIn("?key=", GEMINI_GENERATE_ENDPOINT_TEMPLATE)
        self.assertGreaterEqual(GEMINI_MIN_MAX_OUTPUT_TOKENS, 1024)
        self.assertEqual(
            GEMINI_MODEL_FALLBACK_CHAIN,
            (
                "gemini-flash-lite-latest",
                "gemini-3.1-flash-lite",
                "gemini-3.5-flash-lite",
                "gemini-3-flash-preview",
            ),
        )

    def test_uit_room_type_defaults_parity_with_facility_catalog(self) -> None:
        """All 23 UIT_FACILITY_CATALOG rooms exist in UIT_ROOM_TYPE_DEFAULTS with matching types."""
        self.assertEqual(len(UIT_FACILITY_CATALOG), 23)
        self.assertEqual(UIT_ROOM_TYPE_DEFAULTS["DS LAB (EE)"], "hardware_lab")
        for facility in UIT_FACILITY_CATALOG:
            room_id = str(facility["room_id"])
            expected_type = str(facility["room_type"])
            self.assertIn(room_id, UIT_ROOM_TYPE_DEFAULTS)
            self.assertEqual(UIT_ROOM_TYPE_DEFAULTS[room_id], expected_type)


class TestErrorsAndSafeOperation(unittest.TestCase):
    """Verify the 12-class exception hierarchy and Lab 06 @safe_operation."""

    def test_exception_hierarchy_relationships(self) -> None:
        """All 12 custom exceptions follow the exact inheritance graph."""
        self.assertTrue(issubclass(TimetableError, Exception))
        self.assertTrue(issubclass(ValidationError, TimetableError))

        for val_sub in (
            ConflictError,
            CapacityError,
            RoomTypeError,
            AvailabilityError,
            ReferentialIntegrityError,
        ):
            self.assertTrue(issubclass(val_sub, ValidationError))
            self.assertTrue(issubclass(val_sub, TimetableError))

        for direct_sub in (
            DuplicateEntityError,
            EntityNotFoundError,
            StorageError,
            PDFImportError,
            AIServiceError,
        ):
            self.assertTrue(issubclass(direct_sub, TimetableError))
            self.assertFalse(issubclass(direct_sub, ValidationError))

    def test_validation_error_conflicts_attribute_and_entity_errors(self) -> None:
        """ValidationError copies conflicts defensively and auto-formats messages."""
        empty_err = ValidationError()
        self.assertEqual(empty_err.conflicts, [])
        self.assertEqual(str(empty_err), "Timetable validation failed.")

        c1 = Conflict("C-01", "Instructor overlap", entry_ids=("E1", "E2"))
        caller_list = [c1]
        err = ValidationError(conflicts=caller_list)
        caller_list.clear()
        self.assertEqual(err.conflicts, [c1])
        self.assertIn("[C-01] Instructor overlap", str(err))

        ws_err = ValidationError("   ", conflicts=[c1])
        self.assertIn("[C-01] Instructor overlap", str(ws_err))

        with self.assertRaises(TypeError):
            ValidationError(conflicts="C-01")  # type: ignore[arg-type]

        dup = DuplicateEntityError(entity_type="Course", entity_id="CSE-301")
        self.assertEqual(dup.entity_type, "Course")
        self.assertEqual(dup.entity_id, "CSE-301")
        self.assertIn("CSE-301", str(dup))

        missing = EntityNotFoundError(entity_type="Classroom", entity_id="R-999")
        self.assertEqual(missing.entity_type, "Classroom")
        self.assertEqual(missing.entity_id, "R-999")
        self.assertIn("R-999", str(missing))

    def test_safe_operation_decorator_behavior(self) -> None:
        """@safe_operation wraps unexpected errors, preserves domain errors & fallbacks."""
        @safe_operation
        def double_value(x: int) -> int:
            """Double an integer."""
            if x < 0:
                raise RuntimeError("negative not allowed")
            return x * 2

        self.assertEqual(double_value.__name__, "double_value")
        self.assertEqual(double_value.__doc__, "Double an integer.")
        self.assertEqual(double_value(5), 10)

        with self.assertRaises(TimetableError) as ctx:
            double_value(-1)
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)

        conflict = Conflict("C-02", "Room double-booked", entry_ids=("E1", "E2"))

        @safe_operation
        def fail_domain() -> None:
            raise ConflictError(conflicts=[conflict])

        with self.assertRaises(ConflictError) as domain_ctx:
            fail_domain()
        self.assertEqual(domain_ctx.exception.conflicts, [conflict])

        recorded: list[Exception] = []

        @safe_operation(
            error_cls=StorageError,
            operation_name="load_schedule",
            on_error=recorded.append,
        )
        def fail_io() -> None:
            raise OSError("disk read failed")

        with self.assertRaises(StorageError) as io_ctx:
            fail_io()
        self.assertIn("load_schedule failed", str(io_ctx.exception))
        self.assertEqual(len(recorded), 1)
        self.assertIsInstance(recorded[0], OSError)

        fallback_payload: dict[str, Any] = {"status": "fallback", "items": []}

        @safe_operation(
            fallback=fallback_payload,
            reraise_domain=False,
        )
        def fetch_with_fallback(fail_kind: str) -> dict[str, Any]:
            if fail_kind == "domain":
                raise AIServiceError("quota exceeded")
            raise ConnectionError("network down")

        res1 = fetch_with_fallback("network")
        res1["items"].append("mutated")
        res2 = fetch_with_fallback("domain")
        self.assertEqual(res2, {"status": "fallback", "items": []})

        @safe_operation(check_finite=True, error_cls=TimetableError)
        def compute_ratio(val: float) -> float:
            return val

        self.assertEqual(compute_ratio(0.5), 0.5)
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(TimetableError):
                compute_ratio(bad)

        @safe_operation
        def trigger_interrupt() -> None:
            raise KeyboardInterrupt("user cancelled")

        with self.assertRaises(KeyboardInterrupt):
            trigger_interrupt()

        with self.assertRaises(TypeError):
            safe_operation(error_cls=ValueError)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            safe_operation(on_error="not_callable")  # type: ignore[call-overload]
        with self.assertRaises(TypeError):
            safe_operation(123)  # type: ignore[call-overload]

    def test_validation_error_rejects_invalid_containers_and_elements(self) -> None:
        """ValidationError rejects bytearray/memoryview/Mapping and non-Conflict elements."""
        invalid_containers: tuple[Any, ...] = (
            "C-01",
            b"C-01",
            bytearray(b"abc"),
            memoryview(b"abc"),
            {"C-01": "msg"},
            MappingProxyType({"C-01": "msg"}),
            42,
        )
        for bad_container in invalid_containers:
            with self.assertRaises(TypeError):
                ValidationError(conflicts=bad_container)
            with self.assertRaises(TypeError):
                ValidationError("explicit message", conflicts=bad_container)

        class _BadConflictBlankCode:
            constraint_id = "   "
            message = "valid msg"

        class _BadConflictBlankMsg:
            constraint_id = "C-01"
            message = ""

        invalid_element_lists: tuple[list[Any], ...] = (
            ["not_a_conflict"],
            [123],
            [None],
            [{"constraint_id": "C-01", "message": "dict is not a Conflict"}],
            [object()],
            [_BadConflictBlankCode()],
            [_BadConflictBlankMsg()],
            [Conflict("C-01", "Valid first"), "invalid_second"],
        )
        for bad_items in invalid_element_lists:
            with self.assertRaises(TypeError):
                ValidationError(conflicts=bad_items)
            with self.assertRaises(TypeError):
                ValidationError("explicit message", conflicts=bad_items)
            with self.assertRaises(TypeError):
                ConflictError("explicit message", conflicts=bad_items)

    def test_safe_operation_callables_without_name_and_fallback_snapshot(self) -> None:
        """@safe_operation wraps functools.partial / callable instances & snapshots fallback."""
        def add_or_fail(a: int, b: int) -> int:
            if b < 0:
                raise RuntimeError("negative operand")
            return a + b

        wrapped_partial = safe_operation(functools.partial(add_or_fail, 10))
        self.assertEqual(wrapped_partial(5), 15)
        with self.assertRaises(TimetableError) as partial_ctx:
            wrapped_partial(-1)
        self.assertIn("partial failed:", str(partial_ctx.exception))
        self.assertIsInstance(partial_ctx.exception.__cause__, RuntimeError)

        class _CallableDoubler:
            def __call__(self, value: int) -> int:
                if value < 0:
                    raise ValueError("negative value")
                return value * 2

        wrapped_obj = safe_operation(_CallableDoubler())
        self.assertEqual(wrapped_obj(7), 14)
        with self.assertRaises(TimetableError) as obj_ctx:
            wrapped_obj(-3)
        self.assertIn("_CallableDoubler failed:", str(obj_ctx.exception))
        self.assertIsInstance(obj_ctx.exception.__cause__, ValueError)

        wrapped_named_partial = safe_operation(
            error_cls=StorageError, operation_name="custom_partial"
        )(functools.partial(add_or_fail, 1))
        with self.assertRaises(StorageError) as named_ctx:
            wrapped_named_partial(-2)
        self.assertIn("custom_partial failed:", str(named_ctx.exception))

        # External caller mutation after decoration AND returned-object mutation
        shared_fb: dict[str, list[int]] = {"a": [1]}

        @safe_operation(fallback=shared_fb)
        def boom() -> dict[str, list[int]]:
            raise RuntimeError("boom")

        shared_fb["a"].append(777)
        shared_fb["extra"] = [999]

        first_return = boom()
        self.assertEqual(first_return, {"a": [1]})
        first_return["a"].append(888)
        second_return = boom()
        self.assertEqual(second_return, {"a": [1]})

        # Snapshot also protects deferred decorator reuse when caller mutates before decorating
        deferred_fb: list[str] = ["initial"]
        decorator = safe_operation(fallback=deferred_fb, reraise_domain=False)
        deferred_fb.append("external_mutation")

        @decorator
        def boom_domain() -> list[str]:
            raise AIServiceError("temporary outage")

        self.assertEqual(boom_domain(), ["initial"])

    def test_safe_operation_nonconforming_metadata_mocks_and_proxies(self) -> None:
        """@safe_operation safely wraps mocks, proxies, and non-conforming callable attrs."""
        def sample_target(x: int) -> int:
            """Return x + 1."""
            return x + 1

        # Normal function preserves all valid metadata and isolates __annotations__ copy
        sample_target.custom_tag = "preserved"  # type: ignore[attr-defined]
        wrapped_sample = safe_operation(sample_target)
        self.assertEqual(wrapped_sample.__name__, "sample_target")
        self.assertEqual(wrapped_sample.__doc__, "Return x + 1.")
        self.assertEqual(getattr(wrapped_sample, "custom_tag"), "preserved")
        self.assertIs(getattr(wrapped_sample, "__wrapped__"), sample_target)
        wrapped_sample.__annotations__["extra"] = str
        self.assertNotIn("extra", sample_target.__annotations__)

        class _NoneNameCallable:
            __name__ = None

            def __call__(self, x: int) -> int:
                if x < 0:
                    raise RuntimeError("none name boom")
                return x * 2

        class _IntNameCallable:
            __name__ = 123

            def __call__(self, x: int) -> int:
                if x < 0:
                    raise ValueError("int name boom")
                return x * 3

        class _BadMetadataCallable:
            def __init__(self) -> None:
                setattr(self, "__name__", "valid_name")
                setattr(self, "__qualname__", 456)
                setattr(self, "__module__", 789)
                setattr(self, "__doc__", 999)
                setattr(self, "__annotations__", ["not", "a", "dict"])
                setattr(self, "__type_params__", ["not", "a", "tuple"])

            def __call__(self, x: int) -> int:
                if x < 0:
                    raise RuntimeError("bad meta boom")
                return x + 10

        class _NonDictDictCallable:
            __name__ = "non_dict_dict"

            @property
            def __dict__(self) -> int:  # type: ignore[override]
                return 42

            def __call__(self, x: int) -> int:
                return x + 5

        class _NoneProxyCallable:
            def __getattr__(self, _attr: str) -> Any:
                return None

            def __call__(self, x: int) -> int:
                if x < 0:
                    raise RuntimeError("none proxy boom")
                return x + 20

        class _SentinelProxyCallable:
            _sentinel = object()

            def __getattr__(self, _attr: str) -> Any:
                return self._sentinel

            def __call__(self, x: int) -> int:
                if x < 0:
                    raise RuntimeError("sentinel proxy boom")
                return x + 30

        cases: tuple[tuple[Any, int, int, str], ...] = (
            (_NoneNameCallable(), 4, 8, "_NoneNameCallable"),
            (_IntNameCallable(), 4, 12, "_IntNameCallable"),
            (_BadMetadataCallable(), 4, 14, "valid_name"),
            (_NoneProxyCallable(), 4, 24, "_NoneProxyCallable"),
            (_SentinelProxyCallable(), 4, 34, "_SentinelProxyCallable"),
        )
        for target_obj, arg, expected_ok, expected_label in cases:
            wrapped = safe_operation(target_obj)
            self.assertIs(getattr(wrapped, "__wrapped__"), target_obj)
            self.assertEqual(wrapped(arg), expected_ok)
            with self.assertRaises(TimetableError) as err_ctx:
                wrapped(-1)
            self.assertIn(f"{expected_label} failed:", str(err_ctx.exception))
            self.assertIsNotNone(err_ctx.exception.__cause__)

        wrapped_non_dict = safe_operation(_NonDictDictCallable())
        self.assertEqual(wrapped_non_dict.__name__, "non_dict_dict")
        self.assertEqual(wrapped_non_dict(3), 8)

        # unittest.mock.Mock(spec=fn) and MagicMock(spec=fn)
        mock_ok = Mock(spec=sample_target, return_value=7)
        wrapped_mock_ok = safe_operation(mock_ok)
        self.assertEqual(wrapped_mock_ok(3), 7)
        mock_ok.assert_called_once_with(3)
        self.assertIs(getattr(wrapped_mock_ok, "__wrapped__"), mock_ok)

        magic_ok = MagicMock(spec=sample_target, return_value=11)
        wrapped_magic_ok = safe_operation(magic_ok)
        self.assertEqual(wrapped_magic_ok(5), 11)
        magic_ok.assert_called_once_with(5)

        mock_fail = Mock(spec=sample_target, side_effect=RuntimeError("mock err"))
        wrapped_mock_fail = safe_operation(error_cls=StorageError)(mock_fail)
        with self.assertRaises(StorageError) as mock_ctx:
            wrapped_mock_fail(1)
        self.assertIn("Mock failed: mock err", str(mock_ctx.exception))
        self.assertIsInstance(mock_ctx.exception.__cause__, RuntimeError)

        magic_fail = MagicMock(spec=sample_target, side_effect=ValueError("magic err"))
        wrapped_magic_fail = safe_operation(operation_name="mocked_op")(magic_fail)
        with self.assertRaises(TimetableError) as magic_ctx:
            wrapped_magic_fail(1)
        self.assertIn("mocked_op failed: magic err", str(magic_ctx.exception))
        self.assertIsInstance(magic_ctx.exception.__cause__, ValueError)

    def test_safe_operation_mapping_proxy_fallbacks_cycles_and_keep_alive(self) -> None:
        """@safe_operation clones all 6 config constants, nested/cyclic proxies & views."""
        config_constants: tuple[tuple[str, Any], ...] = (
            ("UIT_BRAND_COLORS", UIT_BRAND_COLORS),
            ("EDUSMARTZ_COLORS", EDUSMARTZ_COLORS),
            ("UIT_LAB_CAPACITIES", UIT_LAB_CAPACITIES),
            ("UIT_ROOM_TYPE_DEFAULTS", UIT_ROOM_TYPE_DEFAULTS),
            ("FALL_2026_ACADEMIC_CALENDAR", FALL_2026_ACADEMIC_CALENDAR),
            ("UIT_FACILITY_CATALOG", UIT_FACILITY_CATALOG),
        )
        for const_name, const_val in config_constants:
            @safe_operation(fallback=const_val, reraise_domain=False)
            def load_const(fail_domain: bool) -> Any:
                if fail_domain:
                    raise StorageError(f"{const_name} domain failure")
                raise RuntimeError(f"{const_name} runtime failure")

            res_runtime = load_const(False)
            res_domain = load_const(True)
            self.assertEqual(res_runtime, const_val)
            self.assertEqual(res_domain, const_val)
            self.assertIs(type(res_runtime), type(const_val))
            self.assertIsNot(res_runtime, const_val)
            if isinstance(res_runtime, MappingProxyType):
                with self.assertRaises(TypeError):
                    res_runtime["injected"] = "bad"  # type: ignore[index]
            else:
                self.assertIsInstance(res_runtime, tuple)
                self.assertIsInstance(res_runtime[0], MappingProxyType)
                with self.assertRaises(TypeError):
                    res_runtime[0]["injected"] = "bad"

        # Nested MappingProxyType inside dict/list/tuple/OrderedDict/defaultdict/UserDict/ChainMap
        nested_payload: dict[str, Any] = {
            "dict_wrapped": {"brand": UIT_BRAND_COLORS},
            "list_wrapped": [EDUSMARTZ_COLORS],
            "tuple_wrapped": (UIT_LAB_CAPACITIES,),
            "ordered": OrderedDict([("rooms", UIT_ROOM_TYPE_DEFAULTS)]),
            "default": defaultdict(list, {"brand": UIT_BRAND_COLORS}),
            "user_dict": UserDict({"brand": UIT_BRAND_COLORS}),
            "chain": ChainMap(
                UIT_BRAND_COLORS,  # type: ignore[arg-type]
                EDUSMARTZ_COLORS,  # type: ignore[arg-type]
            ),
        }

        @safe_operation(fallback=nested_payload)
        def fail_nested() -> dict[str, Any]:
            raise RuntimeError("nested failure")

        nested_res = fail_nested()
        self.assertEqual(nested_res["dict_wrapped"]["brand"], UIT_BRAND_COLORS)
        self.assertIsInstance(nested_res["dict_wrapped"]["brand"], MappingProxyType)
        self.assertIsInstance(nested_res["list_wrapped"][0], MappingProxyType)
        self.assertIsInstance(nested_res["tuple_wrapped"][0], MappingProxyType)
        self.assertIsInstance(nested_res["ordered"], OrderedDict)
        self.assertIsInstance(nested_res["ordered"]["rooms"], MappingProxyType)
        self.assertIsInstance(nested_res["default"], defaultdict)
        self.assertIsInstance(nested_res["user_dict"], UserDict)
        self.assertIsInstance(nested_res["chain"], ChainMap)
        self.assertIsInstance(nested_res["chain"].maps[0], MappingProxyType)

        # Mutable containers nested inside MappingProxyType: snapshot + return isolation
        backing: dict[str, Any] = {"items": ["a", "b"], "counts": {"x": 1}}
        proxy_with_mutables: MappingProxyType[str, Any] = MappingProxyType(backing)

        @safe_operation(fallback=proxy_with_mutables, reraise_domain=False)
        def fail_mutable_proxy(domain_err: bool) -> MappingProxyType[str, Any]:
            if domain_err:
                raise AIServiceError("domain")
            raise RuntimeError("unexpected")

        backing["items"].append("external_mutation")
        backing["counts"]["x"] = 999
        backing["added_after"] = True

        first_res = fail_mutable_proxy(False)
        self.assertIsInstance(first_res, MappingProxyType)
        self.assertEqual(first_res["items"], ["a", "b"])
        self.assertEqual(first_res["counts"], {"x": 1})
        self.assertNotIn("added_after", first_res)
        first_res["items"].append("caller_mutation")
        first_res["counts"]["x"] = 777

        second_res = fail_mutable_proxy(True)
        self.assertEqual(second_res["items"], ["a", "b"])
        self.assertEqual(second_res["counts"], {"x": 1})

        # Cyclic MappingProxyType & tuple-list cycle identity preservation
        cyclic_backing: dict[str, Any] = {}
        cyclic_proxy: MappingProxyType[str, Any] = MappingProxyType(cyclic_backing)
        cyclic_backing["self"] = cyclic_proxy
        cyclic_backing["list_ref"] = [cyclic_proxy]
        cycle_list: list[Any] = []
        cycle_tuple: tuple[list[Any], ...] = (cycle_list,)
        cycle_list.append(cycle_tuple)
        cyclic_backing["tuple_cycle"] = cycle_tuple

        @safe_operation(fallback=cyclic_proxy)
        def fail_cyclic() -> MappingProxyType[str, Any]:
            raise RuntimeError("cycle")

        cloned_cyclic = fail_cyclic()
        self.assertIsInstance(cloned_cyclic, MappingProxyType)
        self.assertIsNot(cloned_cyclic, cyclic_proxy)
        self.assertIs(cloned_cyclic["self"], cloned_cyclic)
        self.assertIs(cloned_cyclic["list_ref"][0], cloned_cyclic)
        cloned_t = cloned_cyclic["tuple_cycle"]
        self.assertIsNot(cloned_t, cycle_tuple)
        self.assertIs(cloned_t[0][0], cloned_t)

        # Temporary Mapping views with shared memo: no id()-recycling aliasing in _clone_fallback
        rows: dict[str, dict[str, Any]] = {
            f"k{idx}": {"label": f"row-{idx}", "vals": [idx]}
            for idx in range(6)
        }
        for wrapper_ctor in (MappingProxyType, UserDict, OrderedDict, ChainMap):
            shared_memo: dict[int, Any] = {}
            cloned_items: dict[str, Any] = {}
            for key in rows:
                temp_view = wrapper_ctor(rows[key])
                cloned_items[key] = _clone_fallback(temp_view, shared_memo)

            self.assertEqual(len({id(v) for v in cloned_items.values()}), len(rows))
            for idx in range(6):
                k = f"k{idx}"
                self.assertEqual(dict(cloned_items[k]), {"label": f"row-{idx}", "vals": [idx]})
            cloned_items["k2"]["vals"].append(999)
            self.assertEqual(cloned_items["k0"]["vals"], [0])
            self.assertEqual(rows["k2"]["vals"], [2])

    def test_safe_operation_composite_and_entity_mapping_proxy_fallbacks(self) -> None:
        """_clone_fallback clones MappingProxyType inside entities, dataclasses, deque, partial."""
        # Global copy._deepcopy_dispatch must never be mutated
        self.assertNotIn(MappingProxyType, getattr(copy, "_deepcopy_dispatch"))

        # 1. Pure M1 entity: Timetable with MappingProxyType + self-cycle in metadata
        tt = Timetable(
            "TT-BRAND",
            entries=[TimetableEntry("E-1", "CSE-301", "UW", "R-201", "BSSE-5A", "MON-1")],
        )
        nested_tags = ["fall"]
        tt.metadata["brand"] = UIT_BRAND_COLORS
        tt.metadata["tags"] = nested_tags
        tt.metadata["self_ref"] = tt
        self.assertEqual(tt.clone().metadata["brand"]["primary_blue"], "#0851A0")

        @safe_operation(fallback=tt, reraise_domain=False)
        def fail_timetable(domain_err: bool) -> Timetable:
            if domain_err:
                raise StorageError("disk failure")
            raise RuntimeError("unexpected failure")

        # Mutate original after decoration to verify snapshot isolation
        nested_tags.append("post_decoration_external")
        tt.entries[0].room_id = "R-999"

        tt_res1 = fail_timetable(False)
        self.assertIsInstance(tt_res1, Timetable)
        self.assertIsNot(tt_res1, tt)
        self.assertEqual(tt_res1.entries[0].room_id, "R-201")
        self.assertIsInstance(tt_res1.metadata["brand"], MappingProxyType)
        self.assertIsNot(tt_res1.metadata["brand"], UIT_BRAND_COLORS)
        self.assertEqual(tt_res1.metadata["brand"], UIT_BRAND_COLORS)
        self.assertEqual(tt_res1.metadata["tags"], ["fall"])
        self.assertIs(tt_res1.metadata["self_ref"], tt_res1)
        with self.assertRaises(TypeError):
            tt_res1.metadata["brand"]["primary_blue"] = "#000000"

        tt_res1.metadata["tags"].append("caller_mutation")
        tt_res2 = fail_timetable(True)
        self.assertEqual(tt_res2.metadata["tags"], ["fall"])
        self.assertIs(tt_res2.metadata["self_ref"], tt_res2)

        # 2. All four @dataclass variants (mutable, frozen, slots, frozen+slots)
        @dataclass
        class _MutableTheme:
            name: str
            brand: Mapping[str, str]
            notes: list[str]
            self_ref: Any = None

        @dataclass(frozen=True)
        class _FrozenThemeSpec:
            name: str
            brand: Mapping[str, str]
            calendar: tuple[Mapping[str, str], ...]

        @dataclass(slots=True)
        class _SlottedTheme:
            name: str
            brand: Mapping[str, str]
            tags: list[str]

        @dataclass(frozen=True, slots=True)
        class _FrozenSlottedTheme:
            name: str
            brand: Mapping[str, str]
            ui: Mapping[str, str]

        mut_theme = _MutableTheme("light", UIT_BRAND_COLORS, ["v1"])
        mut_theme.self_ref = mut_theme
        frozen_theme = _FrozenThemeSpec(
            "light", UIT_BRAND_COLORS, FALL_2026_ACADEMIC_CALENDAR
        )
        slotted_theme = _SlottedTheme("slotted", UIT_BRAND_COLORS, ["a"])
        frozen_slotted = _FrozenSlottedTheme(
            "frozen_slotted", UIT_BRAND_COLORS, EDUSMARTZ_COLORS
        )

        @safe_operation(fallback=mut_theme)
        def fail_mut_dc() -> _MutableTheme:
            raise RuntimeError("dc")

        mut_theme.notes.append("mutated_after")
        mut_out = fail_mut_dc()
        self.assertIs(type(mut_out), _MutableTheme)
        self.assertIs(mut_out.self_ref, mut_out)
        self.assertEqual(mut_out.notes, ["v1"])
        self.assertIsInstance(mut_out.brand, MappingProxyType)
        self.assertIsNot(mut_out.brand, UIT_BRAND_COLORS)

        for dc_obj in (frozen_theme, slotted_theme, frozen_slotted):
            @safe_operation(fallback=dc_obj)
            def fail_dc() -> Any:
                raise RuntimeError("dc")

            dc_out = fail_dc()
            self.assertIs(type(dc_out), type(dc_obj))
            self.assertIsNot(dc_out, dc_obj)
            self.assertEqual(dc_out, dc_obj)
            self.assertIsInstance(dc_out.brand, MappingProxyType)
            self.assertIsNot(dc_out.brand, UIT_BRAND_COLORS)

        # 3. NamedTuple (plain and cyclic)
        class _PalettePair(NamedTuple):
            brand: Mapping[str, str]
            ui: Mapping[str, str]

        class _CyclicPalettePair(NamedTuple):
            holder: list[Any]
            brand: Mapping[str, str]

        pair = _PalettePair(UIT_BRAND_COLORS, EDUSMARTZ_COLORS)

        @safe_operation(fallback=pair)
        def fail_pair() -> _PalettePair:
            raise RuntimeError("pair")

        pair_out = fail_pair()
        self.assertIs(type(pair_out), _PalettePair)
        self.assertEqual(pair_out, pair)
        self.assertIsInstance(pair_out.brand, MappingProxyType)
        self.assertIsNot(pair_out.brand, UIT_BRAND_COLORS)

        cyc_holder: list[Any] = []
        cyc_pair = _CyclicPalettePair(cyc_holder, UIT_BRAND_COLORS)
        cyc_holder.append(cyc_pair)
        cyc_pair_out = _clone_fallback(cyc_pair)
        self.assertIs(type(cyc_pair_out), _CyclicPalettePair)
        self.assertIsNot(cyc_pair_out, cyc_pair)
        self.assertIs(cyc_pair_out.holder[0], cyc_pair_out)
        self.assertIsInstance(cyc_pair_out.brand, MappingProxyType)

        # 4. collections.deque (plain, maxlen, and cyclic with maxlen)
        dq_plain: deque[Any] = deque([UIT_BRAND_COLORS, ["x"]])
        dq_bounded: deque[Any] = deque([UIT_BRAND_COLORS], maxlen=3)
        dq_bounded.append(dq_bounded)

        @safe_operation(fallback=dq_plain)
        def fail_dq_plain() -> deque[Any]:
            raise RuntimeError("dq")

        dq_plain_out = fail_dq_plain()
        self.assertIs(type(dq_plain_out), deque)
        self.assertIsNone(dq_plain_out.maxlen)
        self.assertIsInstance(dq_plain_out[0], MappingProxyType)

        @safe_operation(fallback=dq_bounded)
        def fail_dq_bounded() -> deque[Any]:
            raise RuntimeError("dq_bounded")

        dq_bounded_out = fail_dq_bounded()
        self.assertIs(type(dq_bounded_out), deque)
        self.assertEqual(dq_bounded_out.maxlen, 3)
        self.assertIsInstance(dq_bounded_out[0], MappingProxyType)
        self.assertIs(dq_bounded_out[1], dq_bounded_out)

        # 5. SimpleNamespace (plain and cyclic)
        ns = SimpleNamespace(colors=UIT_BRAND_COLORS, tags=["a"])
        ns.self_ref = ns

        @safe_operation(fallback=ns)
        def fail_ns() -> SimpleNamespace:
            raise RuntimeError("ns")

        ns.tags.append("external")
        ns_out = fail_ns()
        self.assertIs(type(ns_out), SimpleNamespace)
        self.assertIs(ns_out.self_ref, ns_out)
        self.assertEqual(ns_out.tags, ["a"])
        self.assertIsInstance(ns_out.colors, MappingProxyType)

        # 6. functools.partial (standalone and as defaultdict.default_factory)
        def _pick_color(
            palette: Mapping[str, str],
            *,
            key: str = "gold",
            extra: Mapping[str, str] | None = None,
        ) -> str:
            return extra[key] if extra is not None else palette[key]

        partial_fn = functools.partial(
            _pick_color, UIT_BRAND_COLORS, extra=EDUSMARTZ_COLORS, key="primary"
        )

        @safe_operation(fallback=partial_fn)
        def fail_partial() -> functools.partial[str]:
            raise RuntimeError("partial")

        partial_out = fail_partial()
        self.assertIs(type(partial_out), functools.partial)
        self.assertIsNot(partial_out, partial_fn)
        self.assertEqual(partial_out(), "#3699FF")
        self.assertIsInstance(partial_out.args[0], MappingProxyType)
        self.assertIsInstance(partial_out.keywords["extra"], MappingProxyType)

        dd_partial: defaultdict[str, str] = defaultdict(
            functools.partial(_pick_color, UIT_BRAND_COLORS)
        )
        dd_partial["existing"] = "#0851A0"

        @safe_operation(fallback=dd_partial)
        def fail_dd_partial() -> defaultdict[str, str]:
            raise RuntimeError("dd_partial")

        dd_out = fail_dd_partial()
        self.assertIs(type(dd_out), defaultdict)
        self.assertEqual(dd_out["existing"], "#0851A0")
        self.assertEqual(dd_out["missing_key"], "#C89B3C")

        # 7. Bound method whose __self__ holds MappingProxyType + self-cycle
        class _PaletteHolder:
            def __init__(self, palette: Mapping[str, str]) -> None:
                self.palette = palette
                self.tags: list[str] = ["init"]
                self.self_method = self.get_palette

            def get_palette(self) -> Mapping[str, str]:
                return self.palette

        holder = _PaletteHolder(UIT_BRAND_COLORS)

        @safe_operation(fallback=holder.self_method)
        def fail_bound_method() -> Any:
            raise RuntimeError("method")

        holder.tags.append("mutated")
        method_out: Any = fail_bound_method()
        self.assertIsNot(method_out.__self__, holder)
        self.assertEqual(method_out.__self__.tags, ["init"])
        self.assertIs(method_out.__self__.self_method, method_out)
        self.assertIsInstance(method_out(), MappingProxyType)
        self.assertEqual(method_out(), UIT_BRAND_COLORS)

        # Fresh bound method descriptor also clones __self__ and its MappingProxyType
        fresh_method_out: Any = _clone_fallback(holder.get_palette)
        self.assertIsNot(fresh_method_out.__self__, holder)
        self.assertIsInstance(fresh_method_out(), MappingProxyType)
        self.assertEqual(fresh_method_out(), UIT_BRAND_COLORS)

    def test_safe_operation_container_subclasses_hashable_mappings_and_key_order(self) -> None:
        """_clone_fallback preserves subclasses, hashable proxy mappings, key-order, stdlib."""
        class _HashableProxyMapping(Mapping[str, Any]):
            def __init__(self, backing: Mapping[str, Any]) -> None:
                self._proxy: MappingProxyType[str, Any] = MappingProxyType(dict(backing))

            def __getitem__(self, key: str) -> Any:
                return self._proxy[key]

            def __iter__(self) -> Iterator[str]:
                return iter(self._proxy)

            def __len__(self) -> int:
                return len(self._proxy)

            def __hash__(self) -> int:
                return hash(tuple(sorted(self._proxy.items())))

            def __eq__(self, other: object) -> bool:
                if isinstance(other, _HashableProxyMapping):
                    return self._proxy == other._proxy
                return super().__eq__(other)

        hmp = _HashableProxyMapping(UIT_BRAND_COLORS)

        # Hashable MappingProxyType-backed Mapping in set, frozenset, dict keys, Counter
        for coll in (
            {hmp},
            frozenset({hmp}),
            {hmp: UIT_BRAND_COLORS},
            Counter({hmp: 3}),
        ):
            @safe_operation(fallback=coll)
            def fail_coll() -> Any:
                raise RuntimeError("coll")

            cloned_coll = fail_coll()
            self.assertIs(type(cloned_coll), type(coll))
            self.assertEqual(cloned_coll, coll)

        # Cyclic Counter also clones cleanly without RecursionError
        cyclic_counter: Counter[Any] = Counter({"ok": 2})
        cyclic_counter["self"] = cyclic_counter  # type: ignore[assignment]
        cloned_counter = _clone_fallback(cyclic_counter)
        self.assertIs(type(cloned_counter), Counter)
        self.assertIs(cloned_counter["self"], cloned_counter)

        # Container subclasses with MappingProxyType, extra attributes, and cycles
        class _MyDict(dict[Any, Any]):
            pass

        class _MyList(list[Any]):
            pass

        class _MyTuple(tuple[Any, ...]):
            pass

        class _MyOrderedDict(OrderedDict[Any, Any]):
            pass

        class _MyDefaultDict(defaultdict[Any, Any]):
            pass

        class _MyUserDict(UserDict[Any, Any]):
            pass

        class _MyChainMap(ChainMap[Any, Any]):
            pass

        class _MySet(set[Any]):
            pass

        class _MyFrozenSet(frozenset[Any]):
            pass

        class _MyByteArray(bytearray):
            pass

        my_dict = _MyDict({"colors": UIT_BRAND_COLORS})
        my_dict.extra = ["d"]  # type: ignore[attr-defined]
        my_dict["self"] = my_dict

        my_list = _MyList([UIT_BRAND_COLORS])
        my_list.extra = EDUSMARTZ_COLORS  # type: ignore[attr-defined]
        my_list.append(my_list)

        my_tuple = _MyTuple([UIT_BRAND_COLORS])
        my_tuple.extra = EDUSMARTZ_COLORS  # type: ignore[attr-defined]

        my_od = _MyOrderedDict([("colors", UIT_BRAND_COLORS)])
        my_od.extra = ["od"]  # type: ignore[attr-defined]
        my_od["self"] = my_od

        my_dd = _MyDefaultDict(
            functools.partial(lambda p: p["gold"], UIT_BRAND_COLORS),
            {"colors": UIT_BRAND_COLORS},
        )
        my_dd["self"] = my_dd

        my_ud = _MyUserDict({"colors": UIT_BRAND_COLORS})
        my_ud.extra = EDUSMARTZ_COLORS  # type: ignore[attr-defined]
        my_ud["self"] = my_ud

        my_cm = _MyChainMap(UIT_BRAND_COLORS)  # type: ignore[arg-type]
        my_cm.extra = EDUSMARTZ_COLORS  # type: ignore[attr-defined]

        my_set = _MySet([hmp])
        my_set.extra = UIT_BRAND_COLORS  # type: ignore[attr-defined]

        my_fset = _MyFrozenSet([hmp])
        my_fset.extra = UIT_BRAND_COLORS  # type: ignore[attr-defined]

        my_ba = _MyByteArray(b"uit")

        for sub_obj in (
            my_dict,
            my_list,
            my_tuple,
            my_od,
            my_dd,
            my_ud,
            my_cm,
            my_set,
            my_fset,
            my_ba,
        ):
            @safe_operation(fallback=sub_obj)
            def fail_sub() -> Any:
                raise RuntimeError("sub")

            cloned_sub = fail_sub()
            self.assertIs(type(cloned_sub), type(sub_obj))
            self.assertIsNot(cloned_sub, sub_obj)

        c_dict = _clone_fallback(my_dict)
        self.assertIs(c_dict["self"], c_dict)
        self.assertEqual(c_dict.extra, ["d"])
        self.assertIsInstance(c_dict["colors"], MappingProxyType)

        c_list = _clone_fallback(my_list)
        self.assertIs(c_list[1], c_list)
        self.assertIsInstance(c_list.extra, MappingProxyType)

        c_od = _clone_fallback(my_od)
        self.assertIs(c_od["self"], c_od)
        self.assertEqual(c_od.extra, ["od"])

        c_dd = _clone_fallback(my_dd)
        self.assertIs(c_dd["self"], c_dd)
        self.assertEqual(c_dd["missing"], "#C89B3C")

        c_ud = _clone_fallback(my_ud)
        self.assertIs(c_ud["self"], c_ud)
        self.assertIsInstance(c_ud.extra, MappingProxyType)

        # Key-order independence for shared MappingProxyType references
        ns_shared = SimpleNamespace(colors=UIT_BRAND_COLORS)
        order_a = _clone_fallback({"mp": UIT_BRAND_COLORS, "ns": ns_shared})
        order_b = _clone_fallback({"ns": ns_shared, "mp": UIT_BRAND_COLORS})
        for res in (order_a, order_b):
            self.assertIsInstance(res["mp"], MappingProxyType)
            self.assertIsNot(res["mp"], UIT_BRAND_COLORS)
            self.assertIs(res["ns"].colors, res["mp"])

        # Backing dict + MappingProxyType in both key orders
        raw_backing: dict[str, Any] = {"items": [1, 2]}
        proxy_view: MappingProxyType[str, Any] = MappingProxyType(raw_backing)
        pair_a = _clone_fallback({"raw": raw_backing, "mp": proxy_view})
        pair_b = _clone_fallback({"mp": proxy_view, "raw": raw_backing})
        raw_backing["items"].append(999)
        raw_backing["leaked"] = True
        for pair_res in (pair_a, pair_b):
            self.assertIsInstance(pair_res["mp"], MappingProxyType)
            self.assertEqual(pair_res["mp"]["items"], [1, 2])
            self.assertEqual(pair_res["raw"]["items"], [1, 2])
            self.assertNotIn("leaked", pair_res["mp"])
            self.assertNotIn("leaked", pair_res["raw"])

        # Atomic, stdlib, dispatch_table, 6-tuple state_setter, and custom __deepcopy__
        class _DummyWeakTarget:
            pass

        weak_target = _DummyWeakTarget()
        atomics: tuple[Any, ...] = (
            None,
            Ellipsis,
            NotImplemented,
            True,
            42,
            3.5,
            1 + 2j,
            "uit",
            b"bytes",
            range(5),
            int,
            RoomType,
            math,
            len,
            property(lambda _self: 1),
            weakref.ref(weak_target),
        )
        for atomic in atomics:
            self.assertIs(_clone_fallback(atomic), atomic)

        for std_val in (
            bytearray(b"abc"),
            re.compile("CSE-[0-9]+"),
            Decimal("3.14"),
            Fraction(2, 3),
            int | str,
            slice(1, 5, 2),
        ):
            cloned_std = _clone_fallback(std_val)
            self.assertEqual(cloned_std, std_val)
            self.assertIs(type(cloned_std), type(std_val))

        # Custom 6-tuple __reduce__ with state_setter
        class _SixTupleReduced:
            def __init__(self, payload: Any) -> None:
                self.payload = payload

            def __reduce__(self) -> tuple[Any, ...]:
                return (
                    _SixTupleReduced,
                    (None,),
                    self.payload,
                    None,
                    None,
                    lambda obj, st: setattr(obj, "payload", st),
                )

        six_obj = _SixTupleReduced(UIT_BRAND_COLORS)
        six_cloned = _clone_fallback(six_obj)
        self.assertIsInstance(six_cloned, _SixTupleReduced)
        self.assertIsInstance(six_cloned.payload, MappingProxyType)
        self.assertEqual(six_cloned.payload, UIT_BRAND_COLORS)

        # Custom __deepcopy__ still honored
        class _CustomDeepcopy:
            def __init__(self, value: int) -> None:
                self.value = value

            def __deepcopy__(self, memo: dict[int, Any]) -> _CustomDeepcopy:
                cloned = _CustomDeepcopy(self.value + 100)
                memo[id(self)] = cloned
                return cloned

        custom_dc = _clone_fallback(_CustomDeepcopy(7))
        self.assertEqual(custom_dc.value, 107)

        # Mock(spec=MappingProxyType) as fallback does not falsely trigger MappingProxyType path
        mock_mp = Mock(spec=MappingProxyType)
        cloned_mock_mp = _clone_fallback(mock_mp)
        self.assertTrue(issubclass(type(cloned_mock_mp), Mock))
        self.assertIsNot(type(cloned_mock_mp), MappingProxyType)

    def test_safe_operation_spec_mocks_spoofed_classes_and_broken_subclasses_metadata(
        self,
    ) -> None:
        """_copy_wrapper_metadata & safe_operation resist spec Mocks, spoofs & broken subclasses."""
        class _BrokenDictSub(dict[Any, Any]):
            def items(self) -> Any:
                return 12345

            def keys(self) -> Any:
                return 12345

        class _BrokenTupleSub(tuple[Any, ...]):
            def __iter__(self) -> Any:
                return 12345

        class _BrokenStrSub(str):
            def strip(self, *args: Any, **kwargs: Any) -> Any:
                return 12345

            def __str__(self) -> str:
                raise RuntimeError("broken __str__")

        class _SpoofStr:
            @property  # type: ignore[misc]
            def __class__(self) -> type:
                return str

        class _SpoofDict:
            @property  # type: ignore[misc]
            def __class__(self) -> type:
                return dict

        class _SpoofTuple:
            @property  # type: ignore[misc]
            def __class__(self) -> type:
                return tuple

        # All 7 Defect 2 reproducers + __module__/__doc__ Mock(spec=str) + spoofs
        class _MockStrName:
            __name__ = Mock(spec=str)

            def __call__(self) -> int:
                raise RuntimeError("mock_str_name_err")

        class _MagicMockStrName:
            __name__ = MagicMock(spec=str)

            def __call__(self) -> int:
                raise RuntimeError("magic_str_name_err")

        class _MockStrQualname:
            def __init__(self) -> None:
                self.__qualname__ = Mock(spec=str)

            def __call__(self) -> int:
                return 1

        class _MockStrModuleDoc:
            __module__ = Mock(spec=str)
            __doc__ = MagicMock(spec=str)

            def __call__(self) -> int:
                return 2

        class _MockDictAnnotations:
            __annotations__ = Mock(spec=dict)

            def __call__(self) -> int:
                return 3

        class _MockTupleTypeParams:
            __type_params__ = Mock(spec=tuple)

            def __call__(self) -> int:
                return 4

        class _MockDictDunderDict:
            @property
            def __dict__(self) -> Any:  # type: ignore[override]
                return Mock(spec=dict)

            def __call__(self) -> int:
                return 5

        class _BrokenDunderDict:
            @property
            def __dict__(self) -> Any:  # type: ignore[override]
                return _BrokenDictSub(
                    {
                        "custom": 1,
                        "__name__": Mock(spec=str),
                        123: "non_string_key",
                    }
                )

            def __call__(self) -> int:
                return 6

        class _SpoofedAllMeta:
            def __init__(self) -> None:
                setattr(self, "__name__", _SpoofStr())
                setattr(self, "__qualname__", _SpoofStr())
                setattr(self, "__module__", _SpoofStr())
                setattr(self, "__doc__", _SpoofStr())
                setattr(self, "__annotations__", _SpoofDict())
                setattr(self, "__type_params__", _SpoofTuple())

            @property
            def __dict__(self) -> Any:  # type: ignore[override]
                return _SpoofDict()

            def __call__(self) -> int:
                raise RuntimeError("spoof_err")

        class _BrokenSubclassesAllMeta:
            def __init__(self) -> None:
                setattr(self, "__name__", _BrokenStrSub("  custom_sub_op  "))
                setattr(self, "__qualname__", _BrokenStrSub("Suite.custom_sub_op"))
                setattr(self, "__module__", _BrokenStrSub("custom.module"))
                setattr(self, "__doc__", _BrokenStrSub("Custom subclass doc"))
                setattr(self, "__annotations__", _BrokenDictSub({"x": int}))
                setattr(self, "__type_params__", _BrokenTupleSub(("T",)))

            def __call__(self) -> int:
                raise RuntimeError("broken_sub_err")

        for callable_cls in (
            _MockStrName,
            _MagicMockStrName,
            _MockStrQualname,
            _MockStrModuleDoc,
            _MockDictAnnotations,
            _MockTupleTypeParams,
            _MockDictDunderDict,
            _BrokenDunderDict,
            _SpoofedAllMeta,
            _BrokenSubclassesAllMeta,
        ):
            wrapped = safe_operation(callable_cls())
            self.assertIs(type(wrapped.__name__), str)
            self.assertIs(type(wrapped.__qualname__), str)
            self.assertTrue(
                wrapped.__module__ is None or type(wrapped.__module__) is str
            )
            self.assertTrue(wrapped.__doc__ is None or type(wrapped.__doc__) is str)
            self.assertIs(type(wrapped.__annotations__), dict)
            self.assertIs(type(wrapped.__type_params__), tuple)

        # Verify __module__ & __doc__ are never poisoned with Mock/MagicMock
        wrapped_mod_doc = safe_operation(_MockStrModuleDoc())
        self.assertIsNot(type(wrapped_mod_doc.__module__), Mock)
        self.assertIsNot(type(wrapped_mod_doc.__doc__), MagicMock)
        self.assertEqual(wrapped_mod_doc(), 2)

        # Verify BrokenDunderDict copies concrete string custom attrs and ignores reserved/non-str
        wrapped_broken_dict = safe_operation(_BrokenDunderDict())
        self.assertEqual(getattr(wrapped_broken_dict, "custom"), 1)
        self.assertIs(type(wrapped_broken_dict.__name__), str)
        self.assertNotIn(123, wrapped_broken_dict.__dict__)
        self.assertEqual(wrapped_broken_dict(), 6)

        # Verify op_label is concrete str (never Mock) on Mock/MagicMock/Spoof names
        for failing_cls, expected_cls_label in (
            (_MockStrName, "_MockStrName"),
            (_MagicMockStrName, "_MagicMockStrName"),
            (_SpoofedAllMeta, "_SpoofedAllMeta"),
        ):
            w_fail = safe_operation(failing_cls())
            with self.assertRaises(TimetableError) as err_ctx:
                w_fail()
            self.assertTrue(str(err_ctx.exception).startswith(f"{expected_cls_label} failed:"))

        # Verify real str/dict/tuple subclasses with broken overrides copy safely via C methods
        wrapped_broken_all = safe_operation(_BrokenSubclassesAllMeta())
        self.assertEqual(wrapped_broken_all.__name__, "  custom_sub_op  ")
        self.assertIs(type(wrapped_broken_all.__name__), str)
        self.assertEqual(wrapped_broken_all.__qualname__, "Suite.custom_sub_op")
        self.assertEqual(wrapped_broken_all.__module__, "custom.module")
        self.assertEqual(wrapped_broken_all.__doc__, "Custom subclass doc")
        self.assertEqual(wrapped_broken_all.__annotations__, {"x": int})
        self.assertEqual(wrapped_broken_all.__type_params__, ("T",))
        with self.assertRaises(TimetableError) as broken_ctx:
            wrapped_broken_all()
        self.assertIn("custom_sub_op failed: broken_sub_err", str(broken_ctx.exception))

        # Verify operation_name supports BrokenStrSub and rejects Mock(spec=str)
        @safe_operation(operation_name=_BrokenStrSub("  explicit_sub_op  "))
        def fail_broken_op_name() -> None:
            raise ValueError("bad")

        with self.assertRaises(TimetableError) as op_ctx:
            fail_broken_op_name()
        self.assertIn("explicit_sub_op failed: bad", str(op_ctx.exception))

        with self.assertRaises(TypeError):
            safe_operation(operation_name=Mock(spec=str))
        with self.assertRaises(TypeError):
            safe_operation(reraise_domain=Mock(spec=bool))
        with self.assertRaises(TypeError):
            safe_operation(check_finite=Mock(spec=bool))
        with self.assertRaises(TypeError):
            safe_operation(error_cls=Mock(spec=type))

        # check_finite=True must not crash on Mock(spec=float), still rejects real float NaN
        mock_float = Mock(spec=float)

        @safe_operation(check_finite=True)
        def return_val(val: Any) -> Any:
            return val

        self.assertIs(return_val(mock_float), mock_float)

        class _FloatSub(float):
            pass

        with self.assertRaises(TimetableError):
            return_val(_FloatSub("nan"))

        # ValidationError rejects Mock(spec=str) conflict attributes and message safely
        spoof_conflict = Mock(constraint_id=Mock(spec=str), message=Mock(spec=str))
        with self.assertRaises(TypeError):
            ValidationError(conflicts=[spoof_conflict])
        val_err = ValidationError(Mock(spec=str))
        self.assertEqual(str(val_err), "Timetable validation failed.")


class TestTimeSlotValueObject(unittest.TestCase):
    """Verify immutable TimeSlot properties, exact overlaps, and boundary guards."""

    def test_valid_properties_frozen_and_round_trip(self) -> None:
        """TimeSlot computes minutes, labels, is frozen/hashable, and round-trips."""
        lec = TimeSlot("S-MON-1", "Monday", "08:30", "09:25", is_lab_slot=False)
        self.assertEqual(lec.start_minutes, 510)
        self.assertEqual(lec.end_minutes, 565)
        self.assertEqual(lec.duration_minutes, 55)
        self.assertEqual(lec.label, "Monday 08:30-09:25")
        self.assertEqual(lec.time_range, "08:30-09:25")
        self.assertEqual(lec.day_index, 0)

        full_day = TimeSlot("S-SUN-ALL", "Sunday", "00:00", "23:59")
        self.assertEqual(full_day.start_minutes, 0)
        self.assertEqual(full_day.end_minutes, 1439)
        self.assertEqual(full_day.duration_minutes, 1439)
        self.assertEqual(full_day.day_index, 6)

        with self.assertRaises(FrozenInstanceError):
            lec.day = "Tuesday"  # type: ignore[misc]

        self.assertIn(lec, {lec})
        self.assertEqual(TimeSlot.from_dict(lec.to_dict()), lec)

    def test_overlaps_exact_partial_touching_and_days(self) -> None:
        """overlaps() handles exact, 3-hr lab vs 55-min lecture, touching, and days."""
        lab_mon = TimeSlot("LAB-1", "Monday", "08:30", "11:25", is_lab_slot=True)
        lec_1 = TimeSlot("LEC-1", "Monday", "08:30", "09:25")
        lec_2 = TimeSlot("LEC-2", "Monday", "09:30", "10:25")
        lec_3 = TimeSlot("LEC-3", "Monday", "10:30", "11:25")
        touching = TimeSlot("TOUCH", "Monday", "11:25", "12:20")
        gap_5m = TimeSlot("GAP", "Monday", "11:30", "12:25")
        lab_tue = TimeSlot("LAB-TUE", "Tuesday", "08:30", "11:25", is_lab_slot=True)
        stag_a = TimeSlot("STAG-A", "Wednesday", "11:30", "14:25", is_lab_slot=True)
        stag_b = TimeSlot("STAG-B", "Wednesday", "12:30", "15:25", is_lab_slot=True)

        self.assertTrue(lab_mon.overlaps(lab_mon))
        for lec in (lec_1, lec_2, lec_3):
            self.assertTrue(lab_mon.overlaps(lec))
            self.assertTrue(lec.overlaps(lab_mon))

        self.assertTrue(stag_a.overlaps(stag_b))
        self.assertTrue(stag_b.overlaps(stag_a))

        self.assertFalse(lab_mon.overlaps(touching))
        self.assertFalse(touching.overlaps(lab_mon))
        self.assertFalse(lab_mon.overlaps(gap_5m))
        self.assertFalse(lec_1.overlaps(lec_2))
        self.assertFalse(lab_mon.overlaps(lab_tue))

        base_a = TimeSlot("B-1", "Thursday", "09:00", "10:00")
        base_b = TimeSlot("B-2", "Thursday", "10:00", "11:00")
        self.assertFalse(base_a.overlaps(base_b))

        with self.assertRaises(TypeError):
            lab_mon.overlaps("Monday 08:30-09:25")  # type: ignore[arg-type]

    def test_invalid_inputs_rejected(self) -> None:
        """Malformed times, reversed windows, bad days, and bad types raise errors."""
        with self.assertRaises(ValueError):
            TimeSlot("   ", "Monday", "08:30", "09:25")
        with self.assertRaises(ValueError):
            TimeSlot("S1", "Funday", "08:30", "09:25")
        for bad_time in (
            "24:00",
            "25:00",
            "09:60",
            "9:00",
            "09:00\n",
            " 09:00 ",
            "٠٩:٠٠",
            "bad",
        ):
            with self.assertRaises(ValueError):
                TimeSlot("S1", "Monday", bad_time, "23:59")
        with self.assertRaises(ValueError):
            TimeSlot("S1", "Monday", "10:00", "10:00")
        with self.assertRaises(ValueError):
            TimeSlot("S1", "Monday", "11:00", "10:00")
        with self.assertRaises(TypeError):
            TimeSlot("S1", "Monday", "09:00", "10:00", is_lab_slot=1)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            TimeSlot(123, "Monday", "09:00", "10:00")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            TimeSlot.from_dict({"slot_id": "S1"})


class TestValueObjects(unittest.TestCase):
    """Verify Conflict, AIEditProposal, and SoftMetrics frozen value objects."""

    def test_conflict_immutability_defaults_and_codes(self) -> None:
        """Conflict enforces immutability, coercion, hashability, and round-trip."""
        conflict = Conflict(
            constraint_id="C-01",
            message="Instructor double-booked",
            entry_ids=["E1", "E2"],  # type: ignore[arg-type]
            details={"instructor_id": "I1"},  # type: ignore[arg-type]
        )
        self.assertEqual(conflict.severity, ConflictSeverity.ERROR)
        self.assertTrue(conflict.is_error)
        self.assertFalse(conflict.is_warning)
        self.assertEqual(conflict.entry_ids, ("E1", "E2"))
        self.assertEqual(conflict.details, (("instructor_id", "I1"),))
        self.assertIn(conflict, {conflict})

        warn = Conflict(
            "C-W-PLACEHOLDER",
            "Placeholder faculty DT",
            severity="warning",  # type: ignore[arg-type]
        )
        self.assertTrue(warn.is_warning)

        with self.assertRaises(FrozenInstanceError):
            conflict.message = "changed"  # type: ignore[misc]

        self.assertEqual(Conflict.from_dict(conflict.to_dict()), conflict)
        self.assertEqual(
            Conflict.from_dict(
                {
                    "constraint_id": "C-05",
                    "message": "Capacity exceeded",
                    "details": {"room_id": "CL-V", "required": "40"},
                }
            ).details,
            (("room_id", "CL-V"), ("required", "40")),
        )

        with self.assertRaises(ValueError):
            Conflict("", "missing code")
        with self.assertRaises(ValueError):
            Conflict("C-01", "   ")
        with self.assertRaises(TypeError):
            Conflict("C-01", "bad entry ids", entry_ids="E1")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Conflict("C-01", "bad details str", details=["ab"])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Conflict("C-01", "bad pair len", details=[("only_key",)])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Conflict("C-01", "bad sev", severity="fatal")  # type: ignore[arg-type]

    def test_ai_edit_proposal_actions_and_guards(self) -> None:
        """AIEditProposal validates all 6 actions, optional IDs, and round-trip."""
        for action in sorted(VALID_AI_PROPOSAL_ACTIONS):
            prop = AIEditProposal(
                proposal_id=f"P-{action}",
                action=action,
                entry_id="E1" if action != "add" else None,
                target_slot_id="S1",
                rationale="Requested change",
                source="gemini",
            )
            self.assertEqual(AIEditProposal.from_dict(prop.to_dict()), prop)
            with self.assertRaises(FrozenInstanceError):
                prop.action = "remove"  # type: ignore[misc]

        with self.assertRaises(ValueError):
            AIEditProposal("P-BAD", "delete_all", "E1")
        with self.assertRaises(ValueError):
            AIEditProposal("", "move", "E1")
        with self.assertRaises(ValueError):
            AIEditProposal("P-1", "move", "E1", target_slot_id="   ")
        with self.assertRaises(TypeError):
            AIEditProposal("P-1", "move", 123)  # type: ignore[arg-type]

    def test_soft_metrics_guards_bool_and_non_finite(self) -> None:
        """SoftMetrics enforces finite floats, [0, 1] utilization, and no bools."""
        metrics = SoftMetrics(
            total_score=-12.5,
            student_gap_minutes=30,
            instructor_gap_minutes=0,
            jummah_violations=1,
            preference_matches=4,
            max_consecutive_hours=3,
            room_utilization_ratio=0.75,
        )
        self.assertEqual(SoftMetrics.from_dict(metrics.to_dict()), metrics)
        with self.assertRaises(FrozenInstanceError):
            metrics.total_score = 10.0  # type: ignore[misc]

        for field_name in (
            "total_score",
            "student_gap_minutes",
            "instructor_gap_minutes",
            "jummah_violations",
            "preference_matches",
            "max_consecutive_hours",
            "room_utilization_ratio",
        ):
            kwargs: dict[str, Any] = metrics.to_dict()
            kwargs[field_name] = True
            with self.assertRaises(TypeError):
                SoftMetrics(**kwargs)

        for non_finite in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                SoftMetrics(non_finite, 0, 0, 0, 0, 0, 0.5)
            with self.assertRaises(ValueError):
                SoftMetrics(1.0, 0, 0, 0, 0, 0, non_finite)

        with self.assertRaises(ValueError):
            SoftMetrics(1.0, -5, 0, 0, 0, 0, 0.5)
        with self.assertRaises(ValueError):
            SoftMetrics(1.0, 0, 0, 0, 0, 0, -0.01)
        with self.assertRaises(ValueError):
            SoftMetrics(1.0, 0, 0, 0, 0, 0, 1.01)

    def test_soft_metrics_huge_int_overflow_and_negative_zero_normalization(self) -> None:
        """Huge ints raise ValueError (never OverflowError) and -0.0 normalizes to 0.0."""
        for huge in (10**400, -(10**400)):
            with self.assertRaises(ValueError):
                SoftMetrics(huge, 0, 0, 0, 0, 0, 0.5)
            with self.assertRaises(ValueError):
                SoftMetrics(0.0, 0, 0, 0, 0, 0, huge)

        json_huge = (
            '{"total_score": ' + "9" * 400 + ', "student_gap_minutes": 0, '
            '"instructor_gap_minutes": 0, "jummah_violations": 0, '
            '"preference_matches": 0, "max_consecutive_hours": 0, '
            '"room_utilization_ratio": 0.5}'
        )
        with self.assertRaises(ValueError):
            SoftMetrics.from_dict(json.loads(json_huge))

        json_huge_ratio = (
            '{"total_score": 1.0, "student_gap_minutes": 0, '
            '"instructor_gap_minutes": 0, "jummah_violations": 0, '
            '"preference_matches": 0, "max_consecutive_hours": 0, '
            '"room_utilization_ratio": ' + "9" * 400 + "}"
        )
        with self.assertRaises(ValueError):
            SoftMetrics.from_dict(json.loads(json_huge_ratio))

        neg_zero = SoftMetrics(-0.0, 0, 0, 0, 0, 0, -0.0)
        self.assertEqual(neg_zero.total_score, 0.0)
        self.assertEqual(neg_zero.room_utilization_ratio, 0.0)
        self.assertEqual(math.copysign(1.0, neg_zero.total_score), 1.0)
        self.assertEqual(math.copysign(1.0, neg_zero.room_utilization_ratio), 1.0)
        dumped = json.dumps(neg_zero.to_dict())
        self.assertNotIn("-0.0", dumped)

    def test_soft_metrics_over_4300_digit_int_clean_domain_error(self) -> None:
        """Integers exceeding 4,300 digits raise clean domain ValueError without repr overflow."""
        for huge in (10**5000, -(10**5000)):
            with self.assertRaises(ValueError) as score_ctx:
                SoftMetrics(huge, 0, 0, 0, 0, 0, 0.5)
            score_msg = str(score_ctx.exception)
            self.assertIn("total_score must be finite", score_msg)
            self.assertNotIn("4300", score_msg)
            self.assertNotIn("Exceeds the limit", score_msg)

            with self.assertRaises(ValueError) as ratio_ctx:
                SoftMetrics(0.0, 0, 0, 0, 0, 0, huge)
            ratio_msg = str(ratio_ctx.exception)
            self.assertIn("room_utilization_ratio must be finite", ratio_msg)
            self.assertNotIn("4300", ratio_msg)
            self.assertNotIn("Exceeds the limit", ratio_msg)


class TestEntitiesValidation(unittest.TestCase):
    """Verify strict type/value validation, cloning, and JSON round-trip on entities."""

    def test_student_section_valid_guards_and_round_trip(self) -> None:
        """StudentSection validates positive int size (rejecting bool/float)."""
        sec = StudentSection("BSSE-5A", "BS-SE 5A", 45, "BSSE", "5", "24SP")
        self.assertEqual(StudentSection.from_dict(sec.to_dict()), sec)
        cloned = sec.clone()
        cloned.size = 50
        self.assertEqual(sec.size, 45)

        with self.assertRaises(ValueError):
            StudentSection("", "Name", 30)
        with self.assertRaises(ValueError):
            StudentSection("S1", "  ", 30)
        with self.assertRaises(ValueError):
            StudentSection("S1", "Sec", 0)
        with self.assertRaises(ValueError):
            StudentSection("S1", "Sec", -10)
        with self.assertRaises(TypeError):
            StudentSection("S1", "Sec", True)
        with self.assertRaises(TypeError):
            StudentSection("S1", "Sec", 25.5)  # type: ignore[arg-type]

    def test_classroom_valid_guards_and_round_trip(self) -> None:
        """Classroom validates room_type, positive capacity, and fits_section()."""
        lab = Classroom("CL-I", 72, RoomType.COMPUTER_LAB, "Computing Lab-1")
        self.assertTrue(lab.is_lab)
        self.assertEqual(lab.display_name, "Computing Lab-1")
        self.assertTrue(lab.fits_section(72))
        self.assertFalse(lab.fits_section(73))
        self.assertEqual(Classroom.from_dict(lab.to_dict()), lab)

        room = Classroom("R-201", 50)
        self.assertFalse(room.is_lab)
        self.assertEqual(room.display_name, "R-201")

        with self.assertRaises(TypeError):
            lab.fits_section(True)
        with self.assertRaises(ValueError):
            lab.fits_section(0)
        with self.assertRaises(ValueError):
            Classroom("", 50)
        with self.assertRaises(ValueError):
            Classroom("R-1", 0)
        with self.assertRaises(TypeError):
            Classroom("R-1", False)
        with self.assertRaises(ValueError):
            Classroom("R-1", 40, room_type="gym")  # type: ignore[arg-type]

    def test_instructor_valid_guards_and_round_trip(self) -> None:
        """Instructor deduplicates slots, isolates clones, and rejects invalid inputs."""
        inst = Instructor(
            instructor_id="UW",
            name="Engr. Usman Waheed",
            available_slot_ids=["S1", "S2", "S1"],
            initials="UW",
            department="Computer Science",
            preferred_slot_ids=["S1"],
            is_placeholder=False,
        )
        self.assertEqual(inst.available_slot_ids, ["S1", "S2"])
        self.assertTrue(inst.is_available_at("S1"))
        self.assertFalse(inst.is_available_at("S9"))
        self.assertTrue(inst.prefers_slot("S1"))
        self.assertEqual(Instructor.from_dict(inst.to_dict()), inst)

        cloned = inst.clone()
        cloned.available_slot_ids.append("S3")
        self.assertEqual(inst.available_slot_ids, ["S1", "S2"])

        with self.assertRaises(ValueError):
            Instructor("", "Name")
        with self.assertRaises(ValueError):
            Instructor("I1", "")
        with self.assertRaises(TypeError):
            Instructor("I1", "Name", available_slot_ids="S1")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Instructor("I1", "Name", is_placeholder=1)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Instructor("I1", "Name", available_slot_ids=["S1", "  "])

    def test_course_valid_guards_and_round_trip(self) -> None:
        """Course enforces Carnegie T+P invariants, Summer 2x sessions, and guards."""
        theory = Course("CSE-301", "Software Construction", "UW", "BSSE-5A")
        self.assertEqual(theory.total_credits, 3)
        self.assertEqual(theory.credit_hours_label, "3+0")
        self.assertEqual(theory.weekly_contact_hours, 3)
        self.assertEqual(theory.effective_weekly_sessions(TermType.FALL), 3)
        self.assertEqual(theory.effective_weekly_sessions(TermType.SUMMER), 6)
        self.assertEqual(Course.from_dict(theory.to_dict()), theory)

        lab = Course(
            course_id="CSE-301L",
            title="SC&D Lab",
            instructor_id="TA",
            section_id="BSSE-5A",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        )
        self.assertEqual(lab.total_credits, 1)
        self.assertEqual(lab.credit_hours_label, "0+1")
        self.assertEqual(lab.weekly_contact_hours, 3)
        self.assertEqual(lab.effective_weekly_sessions(TermType.SUMMER), 2)
        self.assertEqual(Course.from_dict(lab.to_dict()), lab)

        with self.assertRaises(ValueError):
            Course("C1", "Zero Credits", "I1", "S1", theory_credits=0, lab_credits=0)
        with self.assertRaises(ValueError):
            Course("C1", "Neg Credits", "I1", "S1", theory_credits=-1, lab_credits=3)
        with self.assertRaises(ValueError):
            Course("C1", "No Sessions", "I1", "S1", weekly_sessions=0)
        with self.assertRaises(ValueError):
            Course("C1", "Bad Dur", "I1", "S1", session_duration_minutes=0)
        with self.assertRaises(ValueError):
            Course("C1", "Huge Dur", "I1", "S1", session_duration_minutes=1441)
        with self.assertRaises(TypeError):
            Course("C1", "Bool Sess", "I1", "S1", weekly_sessions=True)
        with self.assertRaises(TypeError):
            Course("C1", "Bool Th", "I1", "S1", theory_credits=True)
        with self.assertRaises(TypeError):
            Course("C1", "Bool Lab", "I1", "S1", lab_credits=False)
        with self.assertRaises(TypeError):
            Course("C1", "Bool Dur", "I1", "S1", session_duration_minutes=True)
        with self.assertRaises(TypeError):
            Course("C1", "Int ReqLab", "I1", "S1", requires_lab=1)  # type: ignore[arg-type]

    def test_timetable_entry_valid_guards_and_round_trip(self) -> None:
        """TimetableEntry validates all 6 non-empty ID fields and clones/round-trips."""
        entry = TimetableEntry("E1", "CSE-301", "UW", "R-201", "BSSE-5A", "MON-1")
        self.assertEqual(TimetableEntry.from_dict(entry.to_dict()), entry)
        cloned = entry.clone()
        cloned.room_id = "R-202"
        self.assertEqual(entry.room_id, "R-201")

        for idx in range(6):
            args: list[Any] = ["E1", "CSE-301", "UW", "R-201", "BSSE-5A", "MON-1"]
            args[idx] = "  "
            with self.assertRaises(ValueError):
                TimetableEntry(*args)
            args[idx] = 42
            with self.assertRaises(TypeError):
                TimetableEntry(*args)

    def test_schedule_policy_defaults_guards_and_round_trip(self) -> None:
        """SchedulePolicy defaults, Jummah overlap detection, guards, and round-trip."""
        policy = SchedulePolicy()
        self.assertFalse(policy.strict_lecture_room_separation)
        self.assertTrue(policy.avoid_friday_jummah)
        self.assertEqual(policy.jummah_start, "12:30")
        self.assertEqual(policy.jummah_end, "14:25")
        self.assertTrue(policy.treat_placeholder_faculty_as_warning)
        self.assertEqual(policy.term_type, TermType.FALL)
        self.assertEqual(SchedulePolicy.from_dict(policy.to_dict()), policy)

        fri_overlap = TimeSlot("F-1", "Friday", "11:30", "14:25", is_lab_slot=True)
        fri_before = TimeSlot("F-2", "Friday", "11:30", "12:25")
        fri_touch = TimeSlot("F-3", "Friday", "14:25", "15:20")
        mon_same = TimeSlot("M-1", "Monday", "12:30", "13:25")
        self.assertTrue(policy.overlaps_jummah(fri_overlap))
        self.assertFalse(policy.overlaps_jummah(fri_before))
        self.assertFalse(policy.overlaps_jummah(fri_touch))
        self.assertFalse(policy.overlaps_jummah(mon_same))

        with self.assertRaises(TypeError):
            policy.overlaps_jummah("Friday 12:30-14:25")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            SchedulePolicy(jummah_start="14:25", jummah_end="12:30")
        with self.assertRaises(ValueError):
            SchedulePolicy(jummah_start="12:30", jummah_end="12:30")
        with self.assertRaises(ValueError):
            SchedulePolicy(term_type="Winter")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            SchedulePolicy(avoid_friday_jummah=1)  # type: ignore[arg-type]

        # Post-init mutated invalid policy must raise consistently even on non-Friday slots
        mutated_reversed = SchedulePolicy()
        mutated_reversed.jummah_start = "15:00"
        mutated_reversed.jummah_end = "12:30"
        with self.assertRaises(ValueError):
            mutated_reversed.overlaps_jummah(mon_same)
        with self.assertRaises(ValueError):
            mutated_reversed.overlaps_jummah(fri_overlap)

        mutated_malformed = SchedulePolicy()
        mutated_malformed.jummah_start = "bad-time"
        with self.assertRaises(ValueError):
            mutated_malformed.overlaps_jummah(mon_same)

    def test_cross_enum_coercion_rejected_with_type_error(self) -> None:
        """Foreign Enum instances (even str-Enums with matching values) raise TypeError."""
        class _ForeignStrEnum(str, Enum):
            LECTURE = "lecture"
            DRAFT = "draft"
            FALL = "Fall"
            ERROR = "error"

        with self.assertRaises(TypeError):
            Classroom("R-1", 40, room_type=TimetableStatus.DRAFT)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Classroom("R-1", 40, room_type=_ForeignStrEnum.LECTURE)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Timetable("T-1", status=RoomType.LECTURE)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Timetable("T-1", status=_ForeignStrEnum.DRAFT)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            SchedulePolicy(term_type=TimetableStatus.DRAFT)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            SchedulePolicy(term_type=_ForeignStrEnum.FALL)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Conflict("C-01", "msg", severity=TimetableStatus.DRAFT)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Conflict("C-01", "msg", severity=_ForeignStrEnum.ERROR)  # type: ignore[arg-type]
        course = Course("CSE-301", "SC&D", "UW", "BSSE-5A")
        with self.assertRaises(TypeError):
            course.effective_weekly_sessions(_ForeignStrEnum.FALL)  # type: ignore[arg-type]


class TestTimetableAndDataset(unittest.TestCase):
    """Verify Timetable, ScheduleDataset CRUD, deep clone isolation, and JSON v1.0."""

    def _build_dataset(self) -> ScheduleDataset:
        """Create a populated UIT-style ScheduleDataset fixture."""
        ds = ScheduleDataset()
        slot_mon = TimeSlot("MON-0830", "Monday", "08:30", "09:25")
        slot_tue = TimeSlot("TUE-0830", "Tuesday", "08:30", "11:25", is_lab_slot=True)
        ds.add_time_slot(slot_tue)
        ds.add_time_slot(slot_mon)
        ds.add_section(StudentSection("BSSE-5A", "BS-SE 5A", 45, "BSSE", "5", "24SP"))
        ds.add_classroom(Classroom("R-201", 50, RoomType.LECTURE, "Room 201"))
        ds.add_classroom(Classroom("CL-II", 50, RoomType.COMPUTER_LAB, "Computing Lab-2"))
        ds.add_instructor(
            Instructor(
                "UW",
                "Engr. Usman Waheed",
                available_slot_ids=["MON-0830", "TUE-0830"],
                initials="UW",
                department="CS",
                preferred_slot_ids=["MON-0830"],
            )
        )
        ds.add_course(
            Course("CSE-301", "Software Construction", "UW", "BSSE-5A", weekly_sessions=2)
        )
        return ds

    def test_timetable_get_entry_clone_isolation_and_round_trip(self) -> None:
        """Timetable supports lookup, duplicate entry IDs, deep cloning, and JSON."""
        e1 = TimetableEntry("E1", "CSE-301", "UW", "R-201", "BSSE-5A", "MON-0830")
        e_dup = TimetableEntry("E1", "CSE-301", "UW", "CL-II", "BSSE-5A", "TUE-0830")
        orig_meta: dict[str, Any] = {"tags": ["fall", "bsse"], "nested": {"v": 1}}
        tt = Timetable(
            timetable_id="TT-FA26",
            entries=[e1, e_dup],
            status=TimetableStatus.DRAFT,
            term="Fall 2026",
            metadata=orig_meta,
        )
        orig_meta["tags"].append("mutated_external")
        self.assertEqual(tt.metadata["tags"], ["fall", "bsse"])

        self.assertEqual(tt.get_entry("E1"), e1)
        self.assertIsNone(tt.get_entry("MISSING"))
        self.assertIsNone(tt.get_entry("   "))
        with self.assertRaises(TypeError):
            tt.get_entry(123)  # type: ignore[arg-type]

        cloned = tt.clone()
        cloned.entries[0].room_id = "R-999"
        cloned.status = TimetableStatus.APPROVED
        cloned.metadata["tags"].append("clone_only")
        cloned.metadata["nested"]["v"] = 99
        self.assertEqual(tt.entries[0].room_id, "R-201")
        self.assertEqual(tt.status, TimetableStatus.DRAFT)
        self.assertEqual(tt.metadata["tags"], ["fall", "bsse"])
        self.assertEqual(tt.metadata["nested"]["v"], 1)

        serialized = json.loads(json.dumps(tt.to_dict()))
        self.assertEqual(Timetable.from_dict(serialized), tt)

        with self.assertRaises(ValueError):
            Timetable("")
        with self.assertRaises(ValueError):
            Timetable("TT-1", status="published")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Timetable("TT-1", metadata={1: "bad_key"})  # type: ignore[dict-item]
        with self.assertRaises(TypeError):
            Timetable("TT-1", metadata=["not", "a", "mapping"])  # type: ignore[arg-type]

    def test_timetable_mapping_proxy_metadata_normalization_and_isolation(self) -> None:
        """Timetable accepts nested MappingProxyType metadata and isolates plain dicts."""
        inner_list = ["a", "b"]
        nested_backing: dict[str, Any] = {"items": inner_list}
        nested_proxy: MappingProxyType[str, Any] = MappingProxyType(nested_backing)
        flag_proxy: MappingProxyType[str, Any] = MappingProxyType({"flag": True})
        proxy_meta: MappingProxyType[str, Any] = MappingProxyType(
            {
                "source": "uit",
                "nested": nested_proxy,
                "tuple_wrapped": (flag_proxy,),
            }
        )

        tt_direct = Timetable("TT-PROXY-1", metadata=proxy_meta)  # type: ignore[arg-type]
        tt_from_dict = Timetable.from_dict(
            {"timetable_id": "TT-PROXY-2", "metadata": proxy_meta}
        )

        # Mutate original backing structures after construction
        inner_list.append("mutated_external")
        nested_backing["extra"] = 123

        for tt in (tt_direct, tt_from_dict):
            self.assertIs(type(tt.metadata), dict)
            self.assertIs(type(tt.metadata["nested"]), dict)
            self.assertEqual(tt.metadata["nested"], {"items": ["a", "b"]})
            self.assertEqual(tt.metadata["tuple_wrapped"], ({"flag": True},))
            # JSON serialization & clone must succeed cleanly
            serialized = json.loads(json.dumps(tt.to_dict()))
            self.assertEqual(serialized["metadata"]["nested"]["items"], ["a", "b"])
            cloned = tt.clone()
            cloned.metadata["nested"]["items"].append("clone_only")
            self.assertEqual(tt.metadata["nested"]["items"], ["a", "b"])

        with self.assertRaises(TypeError):
            Timetable.from_dict(
                {"timetable_id": "TT-BAD", "metadata": MappingProxyType({1: "bad"})}
            )
        with self.assertRaises(TypeError):
            Timetable.from_dict({"timetable_id": "TT-BAD", "metadata": "not_mapping"})

    def test_timetable_temporary_mapping_views_no_id_recycling_corruption(self) -> None:
        """Temporary Mapping views never suffer id()-recycling overwrites or aliasing."""
        class _DynamicViewMapping(Mapping[str, Any]):
            def __init__(
                self,
                rows: dict[str, dict[str, Any]],
                view_factory: Any,
            ) -> None:
                self._rows = rows
                self._view_factory = view_factory

            def __getitem__(self, key: str) -> Any:
                return self._view_factory(self._rows[key])

            def __iter__(self) -> Iterator[str]:
                return iter(self._rows)

            def __len__(self) -> int:
                return len(self._rows)

        view_factories: tuple[tuple[str, Any], ...] = (
            ("MappingProxyType", MappingProxyType),
            ("UserDict", UserDict),
            ("OrderedDict", OrderedDict),
            ("ChainMap", ChainMap),
        )
        for label, factory in view_factories:
            rows: dict[str, dict[str, Any]] = {
                f"meta_{idx}": {"source": f"{label}-{idx}", "count": idx}
                for idx in range(6)
            }
            expected = {
                f"meta_{idx}": {"source": f"{label}-{idx}", "count": idx}
                for idx in range(6)
            }
            view = _DynamicViewMapping(rows, factory)

            tt_direct = Timetable(f"TT-{label}-1", metadata=view)  # type: ignore[arg-type]
            tt_from_dict = Timetable.from_dict(
                {"timetable_id": f"TT-{label}-2", "metadata": view}
            )
            tt_nested = Timetable(f"TT-{label}-3", metadata={"sections": view})
            tt_cloned = tt_direct.clone()
            dumped = tt_direct.to_dict()

            # Mutate original backing rows after construction
            rows["meta_0"]["count"] = -1
            rows["meta_2"]["count"] = -2

            for subject in (
                tt_direct.metadata,
                tt_from_dict.metadata,
                tt_nested.metadata["sections"],
                tt_cloned.metadata,
                dumped["metadata"],
            ):
                self.assertEqual(subject, expected)
                # All 6 child dicts must have distinct identities (no id()-reuse aliasing)
                self.assertEqual(len({id(v) for v in subject.values()}), 6)
                self.assertIsNot(subject["meta_2"], subject["meta_0"])
                self.assertIsNot(subject["meta_3"], subject["meta_1"])

            # Mutating one key must never corrupt any sibling key
            tt_direct.metadata["meta_2"]["count"] = 999
            self.assertEqual(tt_direct.metadata["meta_0"]["count"], 0)
            self.assertEqual(tt_cloned.metadata["meta_2"]["count"], 2)

            # Live to_dict() on a Timetable whose metadata holds a dynamic view directly
            tt_view_to_dict = Timetable(f"TT-{label}-4")
            dynamic_view: Any = _DynamicViewMapping(expected, factory)
            tt_view_to_dict.metadata = dynamic_view
            dict_out = tt_view_to_dict.to_dict()["metadata"]
            self.assertEqual(dict_out, expected)
            self.assertEqual(len({id(v) for v in dict_out.values()}), 6)

    def test_timetable_metadata_tuple_cycle_identity_and_hashable_mapping_in_set(self) -> None:
        """Timetable metadata preserves tuple-list cycle identity and hashable Mappings in sets."""
        # Tuple-list cycle identity (stdlib copy._deepcopy_tuple parity)
        cyc_list: list[Any] = []
        cyc_tuple: tuple[list[Any], ...] = (cyc_list,)
        cyc_list.append(cyc_tuple)

        tt_cyc = Timetable("TT-CYC", metadata={"cyc": cyc_tuple})
        cloned_t = tt_cyc.metadata["cyc"]
        self.assertIsNot(cloned_t, cyc_tuple)
        self.assertIsNot(cloned_t[0], cyc_list)
        self.assertIs(cloned_t[0][0], cloned_t)

        tt_cyc_clone = tt_cyc.clone()
        cloned_t2 = tt_cyc_clone.metadata["cyc"]
        self.assertIsNot(cloned_t2, cloned_t)
        self.assertIs(cloned_t2[0][0], cloned_t2)

        dumped_t = tt_cyc.to_dict()["metadata"]["cyc"]
        self.assertIsNot(dumped_t, cloned_t)
        self.assertIs(dumped_t[0][0], dumped_t)

        # Hashable custom Mapping preserved inside set, frozenset, and tuple-in-set
        class _HashableMapping(Mapping[str, Any]):
            def __init__(self, pairs: tuple[tuple[str, Any], ...]) -> None:
                self._items = pairs
                self._data = dict(pairs)

            def __getitem__(self, key: str) -> Any:
                return self._data[key]

            def __iter__(self) -> Iterator[str]:
                return iter(self._data)

            def __len__(self) -> int:
                return len(self._data)

            def __hash__(self) -> int:
                return hash(self._items)

            def __eq__(self, other: object) -> bool:
                if isinstance(other, _HashableMapping):
                    return self._items == other._items
                return super().__eq__(other)

        hm = _HashableMapping((("k", "v"), ("n", 1)))
        tt_hash_1 = Timetable(
            "TT-HASH-1",
            metadata={
                "as_dict": hm,
                "as_set": {hm},
                "as_frozenset": frozenset({hm}),
                "tuple_in_set": {(hm, "tag")},
            },
        )
        tt_hash_2 = Timetable(
            "TT-HASH-2",
            metadata={
                "as_set": {hm},
                "as_dict": hm,
                "as_frozenset": frozenset({hm}),
                "tuple_in_set": {(hm, "tag")},
            },
        )
        for tt_hash in (tt_hash_1, tt_hash_2):
            self.assertIs(type(tt_hash.metadata["as_dict"]), dict)
            self.assertEqual(tt_hash.metadata["as_dict"], {"k": "v", "n": 1})
            self.assertEqual(tt_hash.metadata["as_set"], {hm})
            self.assertEqual(tt_hash.metadata["as_frozenset"], frozenset({hm}))
            self.assertEqual(tt_hash.metadata["tuple_in_set"], {(hm, "tag")})
            cloned_hm = next(iter(tt_hash.metadata["as_set"]))
            self.assertIsInstance(cloned_hm, _HashableMapping)
            self.assertIsNot(cloned_hm, hm)
            tt_hash_clone = tt_hash.clone()
            self.assertEqual(tt_hash_clone.metadata["as_set"], {hm})
            self.assertEqual(tt_hash_clone.metadata["as_dict"], {"k": "v", "n": 1})

    def test_dataset_crud_all_five_entity_types(self) -> None:
        """All 15 CRUD helpers enforce duplicates, missing IDs, types, and refs."""
        ds = self._build_dataset()

        # DuplicateEntityError leaves existing records intact
        with self.assertRaises(DuplicateEntityError):
            ds.add_course(Course("CSE-301", "Other", "UW", "BSSE-5A"))
        self.assertEqual(ds.courses["CSE-301"].title, "Software Construction")

        with self.assertRaises(DuplicateEntityError):
            ds.add_instructor(Instructor("UW", "Duplicate"))
        with self.assertRaises(DuplicateEntityError):
            ds.add_classroom(Classroom("R-201", 60))
        with self.assertRaises(DuplicateEntityError):
            ds.add_section(StudentSection("BSSE-5A", "Dup", 20))
        with self.assertRaises(DuplicateEntityError):
            ds.add_time_slot(TimeSlot("MON-0830", "Monday", "08:30", "09:25"))

        # Update happy paths
        ds.update_course(Course("CSE-301", "SC&D Updated", "UW", "BSSE-5A"))
        self.assertEqual(ds.courses["CSE-301"].title, "SC&D Updated")
        ds.update_instructor(Instructor("UW", "Engr. Usman W.", ["MON-0830"]))
        ds.update_classroom(Classroom("R-201", 55))
        ds.update_section(StudentSection("BSSE-5A", "BS-SE 5A", 48))
        ds.update_time_slot(TimeSlot("MON-0830", "Monday", "08:30", "09:30"))

        # EntityNotFoundError on missing update/remove
        with self.assertRaises(EntityNotFoundError):
            ds.update_course(Course("NO-SUCH", "X", "UW", "BSSE-5A"))
        with self.assertRaises(EntityNotFoundError):
            ds.remove_course("NO-SUCH")
        with self.assertRaises(EntityNotFoundError):
            ds.update_instructor(Instructor("NO-SUCH", "X"))
        with self.assertRaises(EntityNotFoundError):
            ds.remove_instructor("NO-SUCH")
        with self.assertRaises(EntityNotFoundError):
            ds.update_classroom(Classroom("NO-SUCH", 30))
        with self.assertRaises(EntityNotFoundError):
            ds.remove_classroom("NO-SUCH")
        with self.assertRaises(EntityNotFoundError):
            ds.update_section(StudentSection("NO-SUCH", "X", 20))
        with self.assertRaises(EntityNotFoundError):
            ds.remove_section("NO-SUCH")
        with self.assertRaises(EntityNotFoundError):
            ds.update_time_slot(TimeSlot("NO-SUCH", "Monday", "09:00", "10:00"))
        with self.assertRaises(EntityNotFoundError):
            ds.remove_time_slot("NO-SUCH")

        # Referential integrity guards when validate_refs/check_references=True
        with self.assertRaises(ReferentialIntegrityError) as ref_ctx:
            ds.add_course(
                Course("BAD-REF", "Broken", "UNKNOWN-I", "UNKNOWN-S"),
                validate_refs=True,
            )
        self.assertEqual(len(ref_ctx.exception.conflicts), 2)
        self.assertNotIn("BAD-REF", ds.courses)

        with self.assertRaises(ReferentialIntegrityError):
            ds.add_instructor(
                Instructor("BAD-I", "Ghost", available_slot_ids=["NO-SLOT"]),
                validate_refs=True,
            )
        self.assertNotIn("BAD-I", ds.instructors)

        with self.assertRaises(ReferentialIntegrityError):
            ds.remove_instructor("UW", check_references=True)
        self.assertIn("UW", ds.instructors)

        with self.assertRaises(ReferentialIntegrityError):
            ds.remove_section("BSSE-5A", check_references=True)
        self.assertIn("BSSE-5A", ds.sections)

        with self.assertRaises(ReferentialIntegrityError):
            ds.remove_time_slot("MON-0830", check_references=True)
        self.assertIn("MON-0830", ds.time_slots)

        # Query helpers & chronological slot sort
        self.assertEqual([c.course_id for c in ds.get_courses_for_instructor("UW")], ["CSE-301"])
        self.assertEqual([c.course_id for c in ds.get_courses_for_section("BSSE-5A")], ["CSE-301"])
        self.assertEqual([s.slot_id for s in ds.sorted_time_slots()], ["MON-0830", "TUE-0830"])
        self.assertEqual(ds.validate_references(), [])

        # Wrong entity type guards
        with self.assertRaises(TypeError):
            ds.add_course("not-a-course")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            ds.add_instructor("not-an-instructor")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            ds.add_classroom("not-a-room")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            ds.add_section("not-a-section")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            ds.add_time_slot("not-a-slot")  # type: ignore[arg-type]

        # Successful removals
        removed_course = ds.remove_course("CSE-301")
        self.assertEqual(removed_course.course_id, "CSE-301")
        ds.remove_instructor("UW", check_references=True)
        ds.remove_section("BSSE-5A", check_references=True)
        ds.remove_classroom("R-201")
        ds.remove_time_slot("MON-0830", check_references=True)

    def test_dataset_clone_deep_isolation(self) -> None:
        """Cloning a ScheduleDataset isolates all mutable entities, lists, and policy."""
        ds = self._build_dataset()
        cloned = ds.clone()

        cloned.courses["CSE-301"].title = "Mutated"
        cloned.instructors["UW"].available_slot_ids.append("FRI-1430")
        cloned.classrooms["R-201"].capacity = 999
        cloned.sections["BSSE-5A"].size = 999
        cloned.working_days.append("Saturday")
        cloned.policy.term_type = TermType.SUMMER

        self.assertEqual(ds.courses["CSE-301"].title, "Software Construction")
        self.assertEqual(ds.instructors["UW"].available_slot_ids, ["MON-0830", "TUE-0830"])
        self.assertEqual(ds.classrooms["R-201"].capacity, 50)
        self.assertEqual(ds.sections["BSSE-5A"].size, 45)
        self.assertEqual(ds.working_days, list(DEFAULT_WORKING_DAYS))
        self.assertEqual(ds.policy.term_type, TermType.FALL)

    def test_dataset_json_serialization_round_trip(self) -> None:
        """ScheduleDataset round-trips cleanly through JSON v1.0 and keyed-dict input."""
        ds = self._build_dataset()
        ds.working_days = ["Monday", "Wednesday", "Friday", "Saturday"]
        ds.policy = SchedulePolicy(
            strict_lecture_room_separation=True,
            avoid_friday_jummah=True,
            term_type=TermType.SUMMER,
        )

        payload = json.loads(json.dumps(ds.to_dict()))
        self.assertEqual(payload["schema_version"], SCHEMA_VERSION)
        restored = ScheduleDataset.from_dict(payload)
        self.assertEqual(restored, ds)

        # Keyed-dict compatibility format
        dict_payload = {
            "schema_version": SCHEMA_VERSION,
            "working_days": ["Monday", "Monday", "Tuesday"],
            "sections": {"BSSE-5A": ds.sections["BSSE-5A"].to_dict()},
            "classrooms": {"R-201": ds.classrooms["R-201"].to_dict()},
            "instructors": {"UW": ds.instructors["UW"].to_dict()},
            "time_slots": {"MON-0830": ds.time_slots["MON-0830"].to_dict()},
            "courses": {"CSE-301": ds.courses["CSE-301"].to_dict()},
        }
        from_dict_ds = ScheduleDataset.from_dict(dict_payload)
        self.assertEqual(from_dict_ds.working_days, ["Monday", "Tuesday"])
        self.assertEqual(from_dict_ds.courses["CSE-301"], ds.courses["CSE-301"])

        # Schema & validation errors
        with self.assertRaises(ValueError):
            ScheduleDataset.from_dict({"schema_version": "9.9"})
        with self.assertRaises(TypeError):
            ScheduleDataset.from_dict({"schema_version": 1.0})
        with self.assertRaises(TypeError):
            ScheduleDataset.from_dict({"policy": None})
        with self.assertRaises(DuplicateEntityError):
            ScheduleDataset.from_dict(
                {
                    "sections": [
                        ds.sections["BSSE-5A"].to_dict(),
                        ds.sections["BSSE-5A"].to_dict(),
                    ]
                }
            )
        with self.assertRaises(ValueError):
            ScheduleDataset.from_dict(
                {"sections": {"WRONG-KEY": ds.sections["BSSE-5A"].to_dict()}}
            )
        with self.assertRaises(ValueError):
            ScheduleDataset(working_days=[])
        with self.assertRaises(TypeError):
            ScheduleDataset(working_days="Monday")  # type: ignore[arg-type]

    def test_dataset_whitespace_colliding_keys_rejected_all_five_collections(self) -> None:
        """Constructor and from_dict mapping mode reject whitespace-colliding keys."""
        s1 = StudentSection("S1", "Section A", 30)
        s2 = StudentSection("S1", "Section B", 60)
        r1 = Classroom("R1", 40, RoomType.LECTURE)
        r2 = Classroom("R1", 80, RoomType.AUDITORIUM)
        i1 = Instructor("I1", "Instructor A")
        i2 = Instructor("I1", "Instructor B")
        t1 = TimeSlot("T1", "Monday", "08:30", "09:25")
        t2 = TimeSlot("T1", "Tuesday", "09:30", "10:25")
        c1 = Course("C1", "Course A", "I1", "S1")
        c2 = Course("C1", "Course B", "I1", "S1")

        ctor_cases: tuple[tuple[str, str, Any], ...] = (
            ("StudentSection", "S1", lambda: ScheduleDataset(sections={"S1": s1, " S1 ": s2})),
            ("Classroom", "R1", lambda: ScheduleDataset(classrooms={"R1": r1, " R1 ": r2})),
            ("Instructor", "I1", lambda: ScheduleDataset(instructors={"I1": i1, " I1 ": i2})),
            ("TimeSlot", "T1", lambda: ScheduleDataset(time_slots={"T1": t1, " T1 ": t2})),
            ("Course", "C1", lambda: ScheduleDataset(courses={"C1": c1, " C1 ": c2})),
        )
        for expected_type, expected_id, builder in ctor_cases:
            with self.assertRaises(DuplicateEntityError) as ctor_ctx:
                builder()
            self.assertEqual(ctor_ctx.exception.entity_type, expected_type)
            self.assertEqual(ctor_ctx.exception.entity_id, expected_id)

        from_dict_cases: tuple[tuple[str, str, str, dict[str, Any]], ...] = (
            (
                "sections",
                "StudentSection",
                "S1",
                {
                    "S1": {"section_id": "S1", "name": "Section A", "size": 30},
                    " S1 ": {"section_id": " S1 ", "name": "Section B", "size": 60},
                },
            ),
            (
                "classrooms",
                "Classroom",
                "R1",
                {
                    "R1": {"room_id": "R1", "capacity": 40},
                    " R1 ": {"room_id": " R1 ", "capacity": 80},
                },
            ),
            (
                "instructors",
                "Instructor",
                "I1",
                {
                    "I1": {"instructor_id": "I1", "name": "Instructor A"},
                    " I1 ": {"instructor_id": " I1 ", "name": "Instructor B"},
                },
            ),
            (
                "time_slots",
                "TimeSlot",
                "T1",
                {
                    "T1": {
                        "slot_id": "T1",
                        "day": "Monday",
                        "start_time": "08:30",
                        "end_time": "09:25",
                    },
                    " T1 ": {
                        "slot_id": " T1 ",
                        "day": "Tuesday",
                        "start_time": "09:30",
                        "end_time": "10:25",
                    },
                },
            ),
            (
                "courses",
                "Course",
                "C1",
                {
                    "C1": {
                        "course_id": "C1",
                        "title": "Course A",
                        "instructor_id": "I1",
                        "section_id": "S1",
                    },
                    " C1 ": {
                        "course_id": " C1 ",
                        "title": "Course B",
                        "instructor_id": "I1",
                        "section_id": "S1",
                    },
                },
            ),
        )
        for field_name, expected_type, expected_id, colliding_json_map in from_dict_cases:
            raw = json.loads(
                json.dumps({"schema_version": SCHEMA_VERSION, field_name: colliding_json_map})
            )
            with self.assertRaises(DuplicateEntityError) as map_ctx:
                ScheduleDataset.from_dict(raw)
            self.assertEqual(map_ctx.exception.entity_type, expected_type)
            self.assertEqual(map_ctx.exception.entity_id, expected_id)

    def test_dataset_from_dict_accepts_tuple_collections(self) -> None:
        """ScheduleDataset.from_dict accepts tuple sequences consistently with list mode."""
        ds = self._build_dataset()
        tuple_payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "working_days": ("Monday", "Tuesday"),
            "sections": tuple(s.to_dict() for s in ds.sections.values()),
            "classrooms": tuple(r.to_dict() for r in ds.classrooms.values()),
            "instructors": tuple(i.to_dict() for i in ds.instructors.values()),
            "time_slots": tuple(t.to_dict() for t in ds.time_slots.values()),
            "courses": tuple(c.to_dict() for c in ds.courses.values()),
        }
        restored = ScheduleDataset.from_dict(tuple_payload)
        self.assertEqual(restored.working_days, ["Monday", "Tuesday"])
        self.assertEqual(restored.courses, ds.courses)
        self.assertEqual(restored.sections, ds.sections)
        self.assertEqual(restored.classrooms, ds.classrooms)
        self.assertEqual(restored.instructors, ds.instructors)
        self.assertEqual(restored.time_slots, ds.time_slots)

        with self.assertRaises(DuplicateEntityError):
            ScheduleDataset.from_dict(
                {
                    "sections": (
                        ds.sections["BSSE-5A"].to_dict(),
                        ds.sections["BSSE-5A"].to_dict(),
                    )
                }
            )


class TestM1WrapUpAdversarialRegressions(unittest.TestCase):
    """Regression tests for all 5 M1 wrap-up edge cases in iter4_challenger_1."""

    def test_defect_1_metadata_mapping_proxy_key_order_composite_deque_hashable(self) -> None:
        """_clone_metadata_value handles MappingProxyType symmetrically in all containers."""
        # 1A: Key-order independence with SimpleNamespace holding MappingProxyType
        ns = SimpleNamespace(brand=UIT_BRAND_COLORS)
        tt_ord1 = Timetable("T-ORD1", metadata={"brand": UIT_BRAND_COLORS, "ns": ns})
        tt_ord2 = Timetable("T-ORD2", metadata={"ns": ns, "brand": UIT_BRAND_COLORS})
        for tt in (tt_ord1, tt_ord2):
            self.assertEqual(tt.metadata["brand"], dict(UIT_BRAND_COLORS))
            self.assertIs(type(tt.metadata["brand"]), dict)
            self.assertIs(tt.metadata["ns"].brand, tt.metadata["brand"])
            self.assertIsNot(tt.metadata["ns"], ns)

        # 1B Case i: Timetable returned from @safe_operation(fallback=...) clones & serializes
        tt_safe = Timetable(
            "T-SAFE",
            entries=[TimetableEntry("E1", "C1", "I1", "R1", "S1", "SL1")],
        )
        tt_safe.metadata["ns"] = SimpleNamespace(brand=UIT_BRAND_COLORS)
        tt_safe.metadata["brand"] = UIT_BRAND_COLORS

        @safe_operation(fallback=tt_safe, reraise_domain=False)
        def fail_tt() -> Timetable:
            raise RuntimeError("boom")

        tt_fb = fail_tt()
        tt_fb_cloned = tt_fb.clone()
        self.assertEqual(tt_fb_cloned.metadata["brand"], dict(UIT_BRAND_COLORS))
        self.assertEqual(tt_fb_cloned.metadata["ns"].brand, dict(UIT_BRAND_COLORS))
        dumped_fb = tt_fb.to_dict()
        self.assertEqual(dumped_fb["metadata"]["brand"], dict(UIT_BRAND_COLORS))

        # 1B Case ii: Timetable with MappingProxyType from @safe_operation wrapped in metadata
        tt_simple = Timetable("T-SIMPLE")
        tt_simple.metadata["brand"] = UIT_BRAND_COLORS

        @safe_operation(fallback=tt_simple, reraise_domain=False)
        def fail_simple() -> Timetable:
            raise RuntimeError("x")

        tt_simple_fb = fail_simple()
        tt_wrap = Timetable("T-WRAP", metadata={"prev": tt_simple_fb})
        self.assertIsInstance(tt_wrap.metadata["prev"], Timetable)
        self.assertEqual(
            tt_wrap.metadata["prev"].metadata["brand"],
            dict(UIT_BRAND_COLORS),
        )

        # 1C: deque, set, frozenset, and dict-key holding MappingProxyType-backed objects
        class _HashableProxyMap(Mapping[str, Any]):
            def __init__(self, d: Mapping[str, Any]) -> None:
                self._p: MappingProxyType[str, Any] = MappingProxyType(dict(d))

            def __getitem__(self, k: str) -> Any:
                return self._p[k]

            def __iter__(self) -> Iterator[str]:
                return iter(self._p)

            def __len__(self) -> int:
                return len(self._p)

            def __hash__(self) -> int:
                return hash(tuple(sorted(self._p.items())))

            def __eq__(self, o: object) -> bool:
                return isinstance(o, _HashableProxyMap) and self._p == o._p

        hmp = _HashableProxyMap(UIT_BRAND_COLORS)
        dq_cyc: deque[Any] = deque([UIT_BRAND_COLORS], maxlen=3)
        dq_cyc.append(dq_cyc)

        tt1 = Timetable("T1", metadata={"dq": deque([UIT_BRAND_COLORS]), "dq_cyc": dq_cyc})
        tt2 = Timetable("T2", metadata={"s": {hmp}, "as_dict": hmp})
        tt3 = Timetable("T3", metadata={"fs": frozenset({hmp}), "as_dict": hmp})
        tt4 = Timetable("T4", metadata={"d": {hmp: UIT_BRAND_COLORS}})

        self.assertEqual(tt1.metadata["dq"][0], dict(UIT_BRAND_COLORS))
        self.assertIs(tt1.metadata["dq_cyc"][1], tt1.metadata["dq_cyc"])
        self.assertEqual(tt1.metadata["dq_cyc"].maxlen, 3)

        self.assertEqual(tt2.metadata["s"], {hmp})
        self.assertIs(type(tt2.metadata["as_dict"]), dict)
        cloned_hmp2 = next(iter(tt2.metadata["s"]))
        self.assertIsInstance(cloned_hmp2, _HashableProxyMap)
        self.assertIsInstance(cloned_hmp2._p, MappingProxyType)
        self.assertIsNot(cloned_hmp2, hmp)

        self.assertEqual(tt3.metadata["fs"], frozenset({hmp}))
        self.assertIs(type(tt3.metadata["as_dict"]), dict)
        self.assertEqual(tt4.metadata["d"], {hmp: dict(UIT_BRAND_COLORS)})

    def test_defect_2_timetable_clone_preserves_self_and_mutual_cycle_identity(self) -> None:
        """Timetable.clone preserves self-referential and mutually cyclic identity."""
        tt = Timetable(
            "T-CYC",
            entries=[TimetableEntry("E1", "C1", "I1", "R1", "S1", "SL1")],
        )
        tt.metadata["self_ref"] = tt
        tt.metadata["self_meta"] = tt.metadata

        cloned = tt.clone()
        self.assertIsNot(cloned, tt)
        self.assertIs(cloned.metadata["self_ref"], cloned)
        self.assertIs(cloned.metadata["self_meta"], cloned.metadata)
        self.assertIsNot(cloned.entries, tt.entries)
        cloned.entries[0].room_id = "R-CHANGED"
        self.assertEqual(tt.entries[0].room_id, "R1")
        self.assertEqual(cloned.metadata["self_ref"].entries[0].room_id, "R-CHANGED")

        # Mutual cycle across two Timetables (with MappingProxyType)
        tt1 = Timetable("T-M1", entries=[TimetableEntry("E1", "C1", "I1", "R1", "S1", "SL1")])
        tt2 = Timetable("T-M2", entries=[TimetableEntry("E2", "C2", "I2", "R2", "S2", "SL2")])
        tt1.metadata["peer"] = tt2
        tt2.metadata["peer"] = tt1
        tt2.metadata["brand"] = UIT_BRAND_COLORS

        tt1_c = tt1.clone()
        tt2_c = tt1_c.metadata["peer"]
        self.assertIsNot(tt1_c, tt1)
        self.assertIsNot(tt2_c, tt2)
        self.assertIs(tt2_c.metadata["peer"], tt1_c)
        self.assertIsNot(tt2_c.entries, tt2.entries)
        self.assertEqual(tt2_c.metadata["brand"], dict(UIT_BRAND_COLORS))

    def test_defect_3_require_int_over_4300_digit_bound_errors(self) -> None:
        """Integers exceeding 4,300 digits raise clean domain ValueError in _require_int."""
        huge_pos = 10**5000
        huge_neg = -(10**5000)

        checks: list[tuple[str, Any]] = [
            (
                "session_duration_minutes",
                lambda: Course(
                    "C1", "Title", "I1", "S1", session_duration_minutes=huge_pos
                ),
            ),
            ("student_gap_minutes", lambda: SoftMetrics(0.0, huge_neg, 0, 0, 0, 0, 0.5)),
            ("instructor_gap_minutes", lambda: SoftMetrics(0.0, 0, huge_neg, 0, 0, 0, 0.5)),
            ("jummah_violations", lambda: SoftMetrics(0.0, 0, 0, huge_neg, 0, 0, 0.5)),
            ("preference_matches", lambda: SoftMetrics(0.0, 0, 0, 0, huge_neg, 0, 0.5)),
            ("max_consecutive_hours", lambda: SoftMetrics(0.0, 0, 0, 0, 0, huge_neg, 0.5)),
            ("size", lambda: StudentSection("S1", "Name", huge_neg)),
            ("capacity", lambda: Classroom("R1", huge_neg)),
            ("section_size", lambda: Classroom("R1", 50).fits_section(huge_neg)),
        ]
        for field_name, builder in checks:
            with self.assertRaises(ValueError) as ctx:
                builder()
            msg = str(ctx.exception)
            self.assertIn(field_name, msg)
            self.assertIn("bits", msg)
            self.assertNotIn("4300", msg)
            self.assertNotIn("Exceeds the limit", msg)

    def test_defect_4_errors_normalize_broken_str_subclasses(self) -> None:
        """Validation/Duplicate/NotFound errors resist broken str subclasses."""
        class _BrokenStrSub(str):
            def strip(self, *args: Any, **kwargs: Any) -> Any:
                return 12345

            def __str__(self) -> str:
                raise RuntimeError("broken __str__")

            def __format__(self, spec: str) -> str:
                raise RuntimeError("broken __format__")

            def __repr__(self) -> str:
                raise RuntimeError("broken __repr__")

        class _ConflictWithBrokenStr:
            constraint_id = _BrokenStrSub("C-01")
            message = _BrokenStrSub("Instructor overlap")

        val_err = ValidationError(
            conflicts=[_ConflictWithBrokenStr()]  # type: ignore[list-item]
        )
        self.assertIs(type(str(val_err)), str)
        self.assertEqual(str(val_err), "[C-01] Instructor overlap")

        val_err_msg = ValidationError(
            message=_BrokenStrSub("Custom validation failure"),
            conflicts=[_ConflictWithBrokenStr()],  # type: ignore[list-item]
        )
        self.assertEqual(str(val_err_msg), "Custom validation failure")

        dup_err = DuplicateEntityError(
            entity_type=_BrokenStrSub("Course"),
            entity_id=_BrokenStrSub("CSE-301"),
        )
        self.assertIs(type(dup_err.entity_type), str)
        self.assertIs(type(dup_err.entity_id), str)
        self.assertEqual(str(dup_err), "Duplicate Course ID: 'CSE-301'.")

        dup_msg_err = DuplicateEntityError(
            message=_BrokenStrSub("Duplicate custom"),
            entity_type=_BrokenStrSub("Course"),
            entity_id=_BrokenStrSub("CSE-301"),
        )
        self.assertEqual(str(dup_msg_err), "Duplicate custom")

        nf_err = EntityNotFoundError(
            entity_type=_BrokenStrSub("Classroom"),
            entity_id=_BrokenStrSub("R-999"),
        )
        self.assertIs(type(nf_err.entity_type), str)
        self.assertIs(type(nf_err.entity_id), str)
        self.assertEqual(str(nf_err), "Classroom not found: 'R-999'.")

        nf_msg_err = EntityNotFoundError(
            message=_BrokenStrSub("Not found custom"),
            entity_type=_BrokenStrSub("Classroom"),
            entity_id=_BrokenStrSub("R-999"),
        )
        self.assertEqual(str(nf_msg_err), "Not found custom")

    def test_defect_5_c_layout_type_guards_reject_mocks_and_normalize_str_subclasses(self) -> None:
        """entities.py C-layout type guards reject Mock(spec=...) and normalize str subclasses."""
        class _BrokenStrSub(str):
            def strip(self, *args: Any, **kwargs: Any) -> Any:
                return 12345

            def __str__(self) -> str:
                raise RuntimeError("broken __str__")

            def __format__(self, spec: str) -> str:
                raise RuntimeError("broken __format__")

        class _SpoofStr:
            @property  # type: ignore[misc]
            def __class__(self) -> type:
                return str

        # Cross-module Conflict -> ValidationError consistency
        with self.assertRaises(TypeError):
            Conflict(Mock(spec=str), Mock(spec=str))  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Conflict(_SpoofStr(), "msg")  # type: ignore[arg-type]

        c_broken = Conflict(
            _BrokenStrSub(" C-01 "),
            _BrokenStrSub(" Instructor overlap "),
            details=((_BrokenStrSub(" k "), _BrokenStrSub(" v ")),),
        )
        self.assertIs(type(c_broken.constraint_id), str)
        self.assertEqual(c_broken.constraint_id, "C-01")
        self.assertIs(type(c_broken.message), str)
        self.assertEqual(c_broken.message, "Instructor overlap")
        self.assertEqual(c_broken.details, (("k", "v"),))
        verr = ValidationError(conflicts=[c_broken])
        self.assertEqual(str(verr), "[C-01] Instructor overlap")

        # Mock(spec=...) rejected cleanly with TypeError across entities
        with self.assertRaises(TypeError):
            TimeSlot(Mock(spec=str), "Monday", "08:30", "09:25")
        with self.assertRaises(TypeError):
            TimeSlot("S1", "Monday", Mock(spec=str), "09:25")
        with self.assertRaises(TypeError):
            TimeSlot("S1", "Monday", "08:30", "09:25", is_lab_slot=Mock(spec=bool))
        with self.assertRaises(TypeError):
            Classroom("R1", 40, room_type=Mock(spec=RoomType))
        with self.assertRaises(TypeError):
            Classroom("R1", Mock(spec=int))
        with self.assertRaises(TypeError):
            SoftMetrics(Mock(spec=float), 0, 0, 0, 0, 0, 0.5)
        with self.assertRaises(TypeError):
            Timetable("T1").get_entry(Mock(spec=str))
        with self.assertRaises(TypeError):
            ScheduleDataset.from_dict({"schema_version": Mock(spec=str)})

        # Broken str subclass normalized in entities and dataset deserialization
        slot = TimeSlot(
            _BrokenStrSub(" S1 "),
            _BrokenStrSub(" Monday "),
            _BrokenStrSub("08:30"),
            _BrokenStrSub("09:25"),
        )
        self.assertIs(type(slot.slot_id), str)
        self.assertIs(type(slot.day), str)
        self.assertIs(type(slot.start_time), str)
        self.assertIs(type(slot.end_time), str)

        room = Classroom(
            "R1",
            40,
            room_type=_BrokenStrSub(" computer_lab "),  # type: ignore[arg-type]
        )
        self.assertIs(room.room_type, RoomType.COMPUTER_LAB)

        tt = Timetable(
            "T1",
            entries=[TimetableEntry("E1", "C1", "I1", "R1", "S1", "S1")],
        )
        found = tt.get_entry(_BrokenStrSub(" E1 "))
        self.assertIsNotNone(found)
        self.assertEqual(found.entry_id if found else None, "E1")

        ds_from_broken = ScheduleDataset.from_dict(
            {"schema_version": _BrokenStrSub(" 1.0 ")}
        )
        self.assertIsInstance(ds_from_broken, ScheduleDataset)


class TestClosedLayeredArchitecture(unittest.TestCase):
    """AST-based enforcement of Closed Layered Architecture & public exports."""

    FORBIDDEN_TOP_MODULES = frozenset(
        {
            "PySide6",
            "PyQt6",
            "PyQt5",
            "shiboken6",
            "tkinter",
            "_tkinter",
            "customtkinter",
            "wx",
            "ttkbootstrap",
            "flet",
            "webview",
            "urllib",
            "urllib3",
            "requests",
            "httpx",
            "aiohttp",
            "socket",
            "http",
            "google",
        }
    )
    FORBIDDEN_UPPER_LAYERS = ("src.core", "src.services", "src.ai", "src.ui")

    def test_models_zero_gui_network_or_upper_layer_imports(self) -> None:
        """No module in src/models/ or src/__init__.py imports GUI, network, or upper layers."""
        repo_root = Path(__file__).resolve().parent.parent
        files_to_audit = [repo_root / "src" / "__init__.py"] + sorted(
            (repo_root / "src" / "models").glob("*.py")
        )
        self.assertGreaterEqual(len(files_to_audit), 6)

        for py_file in files_to_audit:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(
                            top,
                            self.FORBIDDEN_TOP_MODULES,
                            f"{py_file} imports forbidden module {alias.name!r}",
                        )
                        for upper in self.FORBIDDEN_UPPER_LAYERS:
                            self.assertFalse(
                                alias.name == upper
                                or alias.name.startswith(f"{upper}."),
                                f"{py_file} imports upper layer {alias.name!r}",
                            )
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    top = mod.split(".")[0]
                    self.assertNotIn(
                        top,
                        self.FORBIDDEN_TOP_MODULES,
                        f"{py_file} imports from forbidden module {mod!r}",
                    )
                    for upper in self.FORBIDDEN_UPPER_LAYERS:
                        self.assertFalse(
                            mod == upper or mod.startswith(f"{upper}."),
                            f"{py_file} imports from upper layer {mod!r}",
                        )

        probe = (
            "import json, sys, src.models; "
            "print(json.dumps(sorted(sys.modules.keys())))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=str(repo_root),
            check=True,
            capture_output=True,
            text=True,
        )
        loaded_modules = set(json.loads(proc.stdout))
        for forbidden_loaded in (
            "PySide6",
            "tkinter",
            "urllib",
            "requests",
            "httpx",
            "src.core",
            "src.services",
            "src.ai",
            "src.ui",
        ):
            self.assertNotIn(forbidden_loaded, loaded_modules)

    def test_models_package_public_exports(self) -> None:
        """src.models.__all__ is alphabetically sorted and exports all M1 contracts."""
        exported = models_pkg.__all__
        self.assertEqual(exported, sorted(exported))
        required_symbols = {
            "RoomType",
            "TimetableStatus",
            "TermType",
            "ConflictSeverity",
            "TimeSlot",
            "Conflict",
            "AIEditProposal",
            "SoftMetrics",
            "StudentSection",
            "Classroom",
            "Instructor",
            "Course",
            "TimetableEntry",
            "Timetable",
            "SchedulePolicy",
            "ScheduleDataset",
            "SparseOccupancyMatrix",
            "TimetableCommand",
            "TimetableUndoRedo",
            "TimetableError",
            "ValidationError",
            "ConflictError",
            "CapacityError",
            "RoomTypeError",
            "AvailabilityError",
            "ReferentialIntegrityError",
            "DuplicateEntityError",
            "EntityNotFoundError",
            "StorageError",
            "PDFImportError",
            "AIServiceError",
            "safe_operation",
            "WEEKDAYS_ORDER",
            "DEFAULT_WORKING_DAYS",
        }
        self.assertTrue(required_symbols.issubset(set(exported)))
        for sym in exported:
            self.assertTrue(hasattr(models_pkg, sym), f"Missing attribute {sym!r}")


if __name__ == "__main__":
    unittest.main()
