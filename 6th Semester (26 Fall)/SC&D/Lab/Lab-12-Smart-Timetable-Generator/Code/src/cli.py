"""Headless Command-Line Interface for the UIT Smart University Timetable Generator.

Implements the CLI contract specified in ``PROJECT.md`` Section 5 and ``SPEC.md``
Section 8.1 (``python3 -m src.cli <subcommand> ...``):

- Exit codes:
  - ``0``: Success
  - ``1``: General / unexpected error
  - ``2``: Domain validation, conflict, unsolvable schedule, confirmation gate,
           or invalid entity/CRUD error
  - ``3``: Storage / I/O / PDF import error
- ``--json`` supported on ALL subcommands (both success and structured error paths).
- Zero ``eval``, ``exec``, ``shell=True``, ``assert``, raw Python tracebacks, or
  GUI imports. All stdout/stderr strings are sanitized via ``SecretManager``.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
import os
import sys
from typing import Any, NoReturn

from src.ai.assistant import AIReviewResult, AITimetableService
from src.ai.secrets_manager import SecretManager
from src.core.service import SchedulerService
from src.core.validator import ConstraintValidator
from src.models.config import GEMINI_API_KEY_ENV_VAR
from src.models.entities import (
    Classroom,
    Conflict,
    Course,
    Instructor,
    ScheduleDataset,
    SoftMetrics,
    StudentSection,
    TimeSlot,
)
from src.models.errors import (
    AIServiceError,
    DuplicateEntityError,
    EntityNotFoundError,
    PDFImportError,
    ReferentialIntegrityError,
    StorageError,
    TimetableError,
    ValidationError,
)
from src.services.exporters import CSVExporter, PDFExporter
from src.services.pdf_importer import EduSmartzPDFAdapter
from src.services.persistence import JSONTimetableRepository

EXIT_SUCCESS: int = 0
EXIT_GENERAL_ERROR: int = 1
EXIT_VALIDATION_ERROR: int = 2
EXIT_STORAGE_ERROR: int = 3

_VALID_STRATEGIES: tuple[str, ...] = ("csp", "greedy", "csp_opt", "sa")
_VALID_EXPORT_FORMATS: tuple[str, ...] = ("csv", "pdf")
_VALID_EXPORT_MODES: tuple[str, ...] = ("grid", "flat")
_VALID_AI_MODES: tuple[str, ...] = ("nl", "generate", "optimize")
_VALID_CRUD_ENTITIES: tuple[str, ...] = (
    "course",
    "instructor",
    "classroom",
    "section",
    "slot",
)
_VALID_CRUD_ACTIONS: tuple[str, ...] = ("add", "update", "remove", "list")


class _CLIUsageError(Exception):
    """Internal exception raised for invalid CLI arguments."""


class _CLIParser(argparse.ArgumentParser):
    """ArgumentParser subclass converting parse errors into controlled exceptions."""

    def error(self, message: str) -> NoReturn:
        raise _CLIUsageError(message)


def _extra_secrets(secret_manager: SecretManager) -> tuple[str, ...]:
    """Collect active secret values so they are always redacted from outputs."""
    collected: list[str] = []
    env_key = os.environ.get(GEMINI_API_KEY_ENV_VAR, "").strip()
    if env_key:
        collected.append(env_key)
    try:
        resolved = secret_manager.get_gemini_api_key()
    except (OSError, ValueError, TypeError, TimetableError):
        resolved = None
    if resolved and resolved.strip():
        collected.append(resolved.strip())
    return tuple(dict.fromkeys(collected))


def _redact_text(
    text: str,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> str:
    return secret_manager.redact_secrets(text, extra_secrets=extras)


def _redact_value(
    value: Any,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> Any:
    """Recursively redact all string values in a JSON-serializable payload."""
    if isinstance(value, str):
        return _redact_text(value, secret_manager, extras)
    if isinstance(value, dict):
        return {
            _redact_text(str(k), secret_manager, extras): _redact_value(
                v, secret_manager, extras
            )
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, secret_manager, extras) for item in value]
    return value


def _serialize_conflict(conflict: Conflict) -> dict[str, Any]:
    return conflict.to_dict()


def _serialize_metrics(metrics: SoftMetrics | None) -> dict[str, Any] | None:
    if metrics is None:
        return None
    return metrics.to_dict()


def _emit_json(
    payload: dict[str, Any],
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> None:
    sanitized = _redact_value(payload, secret_manager, extras)
    sys.stdout.write(json.dumps(sanitized, indent=2, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _emit_error(
    *,
    command: str,
    exit_code: int,
    error_type: str,
    message: str,
    json_mode: bool,
    secret_manager: SecretManager,
    extras: Sequence[str],
    conflicts: Sequence[Conflict] = (),
    warnings: Sequence[Conflict] = (),
    extra_fields: dict[str, Any] | None = None,
) -> int:
    clean_msg = _redact_text(message, secret_manager, extras)
    if json_mode:
        payload: dict[str, Any] = {
            "ok": False,
            "success": False,
            "command": command,
            "exit_code": exit_code,
            "error_type": error_type,
            "error": clean_msg,
            "conflicts": [_serialize_conflict(c) for c in conflicts],
            "conflict_count": len(conflicts),
            "warnings": [_serialize_conflict(w) for w in warnings],
            "warning_count": len(warnings),
        }
        if extra_fields:
            payload.update(extra_fields)
        _emit_json(payload, secret_manager, extras)
    else:
        sys.stderr.write(f"Error ({error_type}): {clean_msg}\n")
        for conflict in conflicts:
            line = _redact_text(
                f"  [{conflict.constraint_id}] ({conflict.severity.value}) "
                f"{conflict.message}",
                secret_manager,
                extras,
            )
            sys.stderr.write(f"{line}\n")
        sys.stderr.flush()
    return exit_code


def _emit_human_lines(
    lines: Sequence[str],
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> None:
    for line in lines:
        sys.stdout.write(_redact_text(line, secret_manager, extras) + "\n")
    sys.stdout.flush()


def _build_parser() -> _CLIParser:
    parser = _CLIParser(
        prog="python3 -m src.cli",
        description="UIT University Smart University Timetable Generator CLI",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # validate
    p_val = subparsers.add_parser(
        "validate",
        help="Validate a JSON dataset and timetable against hard constraints.",
    )
    p_val.add_argument("--input", required=True, help="Path to input JSON file.")
    p_val.add_argument("--json", action="store_true", help="Emit JSON output.")

    # generate
    p_gen = subparsers.add_parser(
        "generate",
        help="Generate a conflict-free timetable using CSP, Greedy, or SA.",
    )
    p_gen.add_argument("--input", required=True, help="Path to input JSON file.")
    p_gen.add_argument("--output", required=True, help="Path to output JSON file.")
    p_gen.add_argument(
        "--strategy",
        default="csp",
        help="Scheduling strategy: csp, greedy, or csp_opt (default: csp).",
    )
    p_gen.add_argument(
        "--approve",
        action="store_true",
        help="Mark generated valid timetable as APPROVED before saving.",
    )
    p_gen.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional integer RNG seed for deterministic generation.",
    )
    p_gen.add_argument("--json", action="store_true", help="Emit JSON output.")

    # edit
    p_edit = subparsers.add_parser(
        "edit",
        help="Validate and apply a manual edit to an existing timetable entry.",
    )
    p_edit.add_argument("--input", required=True, help="Path to input JSON file.")
    p_edit.add_argument("--entry-id", required=True, help="Entry ID to edit.")
    p_edit.add_argument("--slot", default=None, help="New TimeSlot ID.")
    p_edit.add_argument("--room", default=None, help="New Classroom room_id.")
    p_edit.add_argument("--instructor", default=None, help="New Instructor ID.")
    p_edit.add_argument("--output", required=True, help="Path to output JSON file.")
    p_edit.add_argument("--json", action="store_true", help="Emit JSON output.")

    # export
    p_exp = subparsers.add_parser(
        "export",
        help="Export timetable to CSV (grid/flat) or UIT-branded PDF.",
    )
    p_exp.add_argument("--input", required=True, help="Path to input JSON file.")
    p_exp.add_argument(
        "--format",
        required=True,
        help="Export format: csv or pdf.",
    )
    p_exp.add_argument("--output", required=True, help="Path to output CSV/PDF.")
    p_exp.add_argument(
        "--section",
        default=None,
        help="Optional student section_id filter.",
    )
    p_exp.add_argument(
        "--mode",
        default="grid",
        help="CSV export mode: grid or flat (default: grid).",
    )
    p_exp.add_argument("--json", action="store_true", help="Emit JSON output.")

    # import-pdf
    p_imp = subparsers.add_parser(
        "import-pdf",
        help="Import a UIT e-du Smartz PDF timetable into JSON.",
    )
    p_imp.add_argument("--pdf", required=True, help="Path to input UIT PDF file.")
    p_imp.add_argument("--output", required=True, help="Path to output JSON file.")
    p_imp.add_argument("--json", action="store_true", help="Emit JSON output.")

    # ai-propose
    p_ai = subparsers.add_parser(
        "ai-propose",
        help="Preview or apply (with --confirm) an AI timetable proposal.",
    )
    p_ai.add_argument("--input", required=True, help="Path to input JSON file.")
    p_ai.add_argument(
        "--mode",
        required=True,
        help="AI proposal mode: nl, generate, or optimize.",
    )
    p_ai.add_argument(
        "--prompt",
        default="",
        help="Natural-language prompt or generation preferences.",
    )
    p_ai.add_argument(
        "--goal",
        default="minimize_gaps",
        help="Optimization goal for --mode optimize (default: minimize_gaps).",
    )
    p_ai.add_argument(
        "--offline",
        action="store_true",
        help="Force LocalDeterministicAIProvider (zero network calls).",
    )
    p_ai.add_argument(
        "--apply",
        action="store_true",
        help="Apply validated proposal (requires --confirm).",
    )
    p_ai.add_argument(
        "--confirm",
        action="store_true",
        help="Explicit user confirmation required with --apply.",
    )
    p_ai.add_argument(
        "--output",
        default=None,
        help="Path to output JSON when --apply succeeds (defaults to --input).",
    )
    p_ai.add_argument("--json", action="store_true", help="Emit JSON output.")

    # crud
    p_crud = subparsers.add_parser(
        "crud",
        help="Manage courses, instructors, classrooms, sections, or time slots.",
    )
    p_crud.add_argument("--input", required=True, help="Path to input JSON file.")
    p_crud.add_argument(
        "--entity",
        required=True,
        help="Entity: course, instructor, classroom, section, or slot.",
    )
    p_crud.add_argument(
        "--action",
        required=True,
        help="CRUD action: add, update, remove, or list.",
    )
    p_crud.add_argument(
        "--payload",
        default="{}",
        help="JSON object payload for add/update/remove (default: '{}').",
    )
    p_crud.add_argument(
        "--output",
        default=None,
        help="Output JSON path for mutating actions (defaults to --input).",
    )
    p_crud.add_argument("--json", action="store_true", help="Emit JSON output.")

    return parser


def _handle_validate(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    repo = JSONTimetableRepository()
    dataset, timetable = repo.load(args.input)
    validator = ConstraintValidator()
    all_conflicts = validator.validate_timetable(timetable, dataset)
    errors = [c for c in all_conflicts if c.is_error]
    warnings = [c for c in all_conflicts if c.is_warning]
    is_valid = len(errors) == 0

    if not is_valid:
        return _emit_error(
            command="validate",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValidationError",
            message=(
                f"Timetable validation failed with {len(errors)} error(s) "
                f"and {len(warnings)} warning(s)."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
            conflicts=errors,
            warnings=warnings,
            extra_fields={
                "is_valid": False,
                "status": timetable.status.value,
                "entries_count": len(timetable.entries),
            },
        )

    if args.json:
        _emit_json(
            {
                "ok": True,
                "success": True,
                "command": "validate",
                "is_valid": True,
                "status": timetable.status.value,
                "entries_count": len(timetable.entries),
                "conflicts": [],
                "conflict_count": 0,
                "warnings": [_serialize_conflict(w) for w in warnings],
                "warning_count": len(warnings),
            },
            secret_manager,
            extras,
        )
    else:
        lines = [
            f"Valid timetable ({len(timetable.entries)} entries, "
            f"status={timetable.status.value}, warnings={len(warnings)})."
        ]
        for warn in warnings:
            lines.append(f"  [{warn.constraint_id}] (warning) {warn.message}")
        _emit_human_lines(lines, secret_manager, extras)
    return EXIT_SUCCESS


def _handle_generate(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    strategy = str(args.strategy).strip().lower()
    if strategy not in _VALID_STRATEGIES:
        return _emit_error(
            command="generate",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValueError",
            message=(
                f"Invalid strategy {args.strategy!r}. "
                f"Expected one of: {', '.join(_VALID_STRATEGIES)}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    repo = JSONTimetableRepository()
    dataset, timetable = repo.load(args.input)
    service = SchedulerService(dataset, timetable)
    optimize_flag = strategy == "csp_opt"
    result = service.generate(
        strategy=strategy,
        optimize=optimize_flag,
        seed=args.seed,
    )

    if not result.success:
        errors = [c for c in result.conflicts if c.is_error]
        warnings = [c for c in result.conflicts if c.is_warning]
        return _emit_error(
            command="generate",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="GenerationFailed",
            message=(
                f"Failed to generate conflict-free timetable using strategy "
                f"{strategy!r}; output file not modified."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
            conflicts=errors,
            warnings=warnings,
            extra_fields={
                "strategy": result.strategy_name,
                "unscheduled_course_ids": list(result.unscheduled_course_ids),
                "diagnostics": list(result.diagnostics),
                "elapsed_ms": result.elapsed_ms,
            },
        )

    if args.approve:
        service.approve_timetable()

    repo.save(
        args.output,
        service.dataset,
        service.timetable,
        validator=service.validator,
    )

    if args.json:
        _emit_json(
            {
                "ok": True,
                "success": True,
                "command": "generate",
                "output": str(args.output),
                "strategy": result.strategy_name,
                "status": service.timetable.status.value,
                "entries_count": len(service.timetable.entries),
                "elapsed_ms": result.elapsed_ms,
                "metrics": _serialize_metrics(result.metrics),
                "diagnostics": list(result.diagnostics),
                "conflicts": [],
                "conflict_count": 0,
            },
            secret_manager,
            extras,
        )
    else:
        _emit_human_lines(
            [
                f"Generated {len(service.timetable.entries)} session(s) using "
                f"{result.strategy_name} (status={service.timetable.status.value}) "
                f"-> {args.output}"
            ],
            secret_manager,
            extras,
        )
    return EXIT_SUCCESS


def _handle_edit(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    repo = JSONTimetableRepository()
    dataset, timetable = repo.load(args.input)
    service = SchedulerService(dataset, timetable)

    updated = service.edit_entry(
        args.entry_id,
        new_slot_id=args.slot,
        new_room_id=args.room,
        new_instructor_id=args.instructor,
    )
    repo.save(
        args.output,
        service.dataset,
        service.timetable,
        validator=service.validator,
    )

    if args.json:
        _emit_json(
            {
                "ok": True,
                "success": True,
                "command": "edit",
                "output": str(args.output),
                "status": service.timetable.status.value,
                "entry": updated.to_dict(),
            },
            secret_manager,
            extras,
        )
    else:
        _emit_human_lines(
            [
                f"Updated entry {updated.entry_id}: slot={updated.slot_id}, "
                f"room={updated.room_id}, instructor={updated.instructor_id} "
                f"-> {args.output}"
            ],
            secret_manager,
            extras,
        )
    return EXIT_SUCCESS


def _handle_export(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    fmt = str(args.format).strip().lower()
    if fmt not in _VALID_EXPORT_FORMATS:
        return _emit_error(
            command="export",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValueError",
            message=(
                f"Unsupported export format {args.format!r}. "
                f"Expected one of: {', '.join(_VALID_EXPORT_FORMATS)}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    mode = str(args.mode).strip().lower()
    if fmt == "csv" and mode not in _VALID_EXPORT_MODES:
        return _emit_error(
            command="export",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValueError",
            message=(
                f"Unsupported CSV export mode {args.mode!r}. "
                f"Expected one of: {', '.join(_VALID_EXPORT_MODES)}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    repo = JSONTimetableRepository()
    dataset, timetable = repo.load(args.input)

    if fmt == "csv":
        out_path = CSVExporter().export(
            args.output,
            timetable,
            dataset,
            mode=mode,
            section_id=args.section,
        )
    else:
        out_path = PDFExporter().export(
            args.output,
            timetable,
            dataset,
            section_id=args.section,
        )

    if args.json:
        _emit_json(
            {
                "ok": True,
                "success": True,
                "command": "export",
                "format": fmt,
                "mode": mode if fmt == "csv" else "pdf",
                "section": args.section,
                "output": str(out_path),
            },
            secret_manager,
            extras,
        )
    else:
        _emit_human_lines(
            [f"Exported {fmt.upper()} timetable -> {out_path}"],
            secret_manager,
            extras,
        )
    return EXIT_SUCCESS


def _handle_import_pdf(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    adapter = EduSmartzPDFAdapter()
    result = adapter.import_pdf(args.pdf)
    repo = JSONTimetableRepository()
    repo.save(args.output, result.dataset, result.timetable)

    if args.json:
        _emit_json(
            {
                "ok": True,
                "success": True,
                "command": "import-pdf",
                "pdf": str(args.pdf),
                "output": str(args.output),
                "sessions_imported": result.sessions_imported,
                "pages_parsed": result.pages_parsed,
                "pages_skipped": result.pages_skipped,
                "courses_count": len(result.dataset.courses),
                "instructors_count": len(result.dataset.instructors),
                "sections_count": len(result.dataset.sections),
                "conflicts": [_serialize_conflict(c) for c in result.conflicts],
                "conflict_count": len(result.conflicts),
                "warnings": [_serialize_conflict(w) for w in result.warnings],
                "warning_count": len(result.warnings),
            },
            secret_manager,
            extras,
        )
    else:
        _emit_human_lines(
            [
                f"Imported {result.sessions_imported} session(s) across "
                f"{result.pages_parsed} page(s) (skipped {result.pages_skipped}) "
                f"with {len(result.conflicts)} conflict(s) and "
                f"{len(result.warnings)} warning(s) -> {args.output}"
            ],
            secret_manager,
            extras,
        )
    return EXIT_SUCCESS


def _serialize_review(review: AIReviewResult) -> dict[str, Any]:
    return {
        "is_valid": review.is_valid,
        "mode": review.mode,
        "summary": review.summary,
        "source": review.source,
        "used_fallback": review.used_fallback,
        "proposals": [p.to_dict() for p in review.proposals],
        "proposed_entries_count": len(review.proposed_timetable.entries),
        "conflicts": [_serialize_conflict(c) for c in review.conflicts],
        "conflict_count": len(review.conflicts),
        "warnings": [_serialize_conflict(w) for w in review.warnings],
        "warning_count": len(review.warnings),
        "before_metrics": _serialize_metrics(review.before_metrics),
        "after_metrics": _serialize_metrics(review.after_metrics),
    }


def _handle_ai_propose(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    mode = str(args.mode).strip().lower()
    if mode not in _VALID_AI_MODES:
        return _emit_error(
            command="ai-propose",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValueError",
            message=(
                f"Invalid AI mode {args.mode!r}. "
                f"Expected one of: {', '.join(_VALID_AI_MODES)}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    repo = JSONTimetableRepository()
    dataset, timetable = repo.load(args.input)
    service = SchedulerService(dataset, timetable)
    ai_service = AITimetableService(offline=bool(args.offline))

    if mode == "nl":
        review = ai_service.propose_nl_edit(args.prompt, timetable, dataset)
    elif mode == "generate":
        review = ai_service.propose_generated_timetable(
            dataset, preferences=args.prompt
        )
    else:
        review = ai_service.propose_optimizations(
            timetable, dataset, goal=args.goal
        )

    review_data = _serialize_review(review)

    if args.apply:
        if not args.confirm:
            return _emit_error(
                command="ai-propose",
                exit_code=EXIT_VALIDATION_ERROR,
                error_type="ConfirmationRequired",
                message=(
                    "Applying an AI proposal requires explicit --confirm; "
                    "no files were modified."
                ),
                json_mode=bool(args.json),
                secret_manager=secret_manager,
                extras=extras,
                conflicts=review.conflicts,
                warnings=review.warnings,
                extra_fields={"review": review_data, "applied": False},
            )

        updated_tt = ai_service.apply_reviewed_proposal(
            review,
            service,
            user_confirmed=True,
        )
        target_out = args.output if args.output is not None else args.input
        repo.save(
            target_out,
            service.dataset,
            updated_tt,
            validator=service.validator,
        )

        if args.json:
            _emit_json(
                {
                    "ok": True,
                    "success": True,
                    "command": "ai-propose",
                    "applied": True,
                    "output": str(target_out),
                    "status": updated_tt.status.value,
                    **review_data,
                },
                secret_manager,
                extras,
            )
        else:
            _emit_human_lines(
                [
                    f"Applied AI {mode} proposal ({review.source}) -> {target_out}: "
                    f"{review.summary}"
                ],
                secret_manager,
                extras,
            )
        return EXIT_SUCCESS

    if args.json:
        _emit_json(
            {
                "ok": True,
                "success": True,
                "command": "ai-propose",
                "applied": False,
                **review_data,
            },
            secret_manager,
            extras,
        )
    else:
        _emit_human_lines(
            [
                f"AI {mode} preview (valid={review.is_valid}, "
                f"source={review.source}): {review.summary}"
            ],
            secret_manager,
            extras,
        )
    return EXIT_SUCCESS


def _extract_id(payload: dict[str, Any], primary_key: str) -> str:
    raw = payload.get(primary_key)
    if raw is None:
        raw = payload.get("id")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(
            f"Payload must include non-empty string {primary_key!r}."
        )
    return raw.strip()


def _execute_crud_action(
    dataset: ScheduleDataset,
    entity: str,
    action: str,
    payload: dict[str, Any],
) -> tuple[str, Any]:
    if entity == "course":
        if action == "list":
            return "listed", [c.to_dict() for c in dataset.courses.values()]
        if action == "add":
            course = Course.from_dict(payload)
            return "added", dataset.add_course(course, validate_refs=True).to_dict()
        if action == "update":
            course = Course.from_dict(payload)
            return "updated", dataset.update_course(course, validate_refs=True).to_dict()
        course_id = _extract_id(payload, "course_id")
        return "removed", dataset.remove_course(course_id).to_dict()

    if entity == "instructor":
        if action == "list":
            return "listed", [i.to_dict() for i in dataset.instructors.values()]
        if action == "add":
            inst = Instructor.from_dict(payload)
            return "added", dataset.add_instructor(inst, validate_refs=True).to_dict()
        if action == "update":
            inst = Instructor.from_dict(payload)
            return "updated", dataset.update_instructor(inst, validate_refs=True).to_dict()
        inst_id = _extract_id(payload, "instructor_id")
        return (
            "removed",
            dataset.remove_instructor(inst_id, check_references=True).to_dict(),
        )

    if entity == "classroom":
        if action == "list":
            return "listed", [r.to_dict() for r in dataset.classrooms.values()]
        if action == "add":
            room = Classroom.from_dict(payload)
            return "added", dataset.add_classroom(room).to_dict()
        if action == "update":
            room = Classroom.from_dict(payload)
            return "updated", dataset.update_classroom(room).to_dict()
        room_id = _extract_id(payload, "room_id")
        return "removed", dataset.remove_classroom(room_id).to_dict()

    if entity == "section":
        if action == "list":
            return "listed", [s.to_dict() for s in dataset.sections.values()]
        if action == "add":
            sec = StudentSection.from_dict(payload)
            return "added", dataset.add_section(sec).to_dict()
        if action == "update":
            sec = StudentSection.from_dict(payload)
            return "updated", dataset.update_section(sec).to_dict()
        sec_id = _extract_id(payload, "section_id")
        return (
            "removed",
            dataset.remove_section(sec_id, check_references=True).to_dict(),
        )

    # entity == "slot"
    if action == "list":
        return "listed", [s.to_dict() for s in dataset.sorted_time_slots()]
    if action == "add":
        slot = TimeSlot.from_dict(payload)
        return "added", dataset.add_time_slot(slot).to_dict()
    if action == "update":
        slot = TimeSlot.from_dict(payload)
        return "updated", dataset.update_time_slot(slot).to_dict()
    slot_id = _extract_id(payload, "slot_id")
    return (
        "removed",
        dataset.remove_time_slot(slot_id, check_references=True).to_dict(),
    )


def _handle_crud(
    args: argparse.Namespace,
    secret_manager: SecretManager,
    extras: Sequence[str],
) -> int:
    entity = str(args.entity).strip().lower()
    if entity not in _VALID_CRUD_ENTITIES:
        return _emit_error(
            command="crud",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValueError",
            message=(
                f"Invalid entity {args.entity!r}. "
                f"Expected one of: {', '.join(_VALID_CRUD_ENTITIES)}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    action = str(args.action).strip().lower()
    if action not in _VALID_CRUD_ACTIONS:
        return _emit_error(
            command="crud",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="ValueError",
            message=(
                f"Invalid CRUD action {args.action!r}. "
                f"Expected one of: {', '.join(_VALID_CRUD_ACTIONS)}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    try:
        parsed_payload: Any = json.loads(args.payload)
    except json.JSONDecodeError as exc:
        return _emit_error(
            command="crud",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="InvalidJSONPayload",
            message=f"Malformed JSON --payload: {exc}",
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    if not isinstance(parsed_payload, dict):
        return _emit_error(
            command="crud",
            exit_code=EXIT_VALIDATION_ERROR,
            error_type="InvalidPayloadType",
            message=(
                f"--payload must decode to a JSON object, got "
                f"{type(parsed_payload).__name__}."
            ),
            json_mode=bool(args.json),
            secret_manager=secret_manager,
            extras=extras,
        )

    repo = JSONTimetableRepository()
    dataset, timetable = repo.load(args.input)
    verb, item_data = _execute_crud_action(dataset, entity, action, parsed_payload)

    target_out: str | None = None
    if action in ("add", "update", "remove"):
        target_out = args.output if args.output is not None else args.input
        repo.save(target_out, dataset, timetable)

    if args.json:
        response: dict[str, Any] = {
            "ok": True,
            "success": True,
            "command": "crud",
            "entity": entity,
            "action": action,
            "status": verb,
        }
        if action == "list":
            response["items"] = item_data
            response["count"] = len(item_data)
        else:
            response["item"] = item_data
            if target_out is not None:
                response["output"] = str(target_out)
        _emit_json(response, secret_manager, extras)
    else:
        if action == "list":
            _emit_human_lines(
                [f"Listed {len(item_data)} {entity} record(s)."],
                secret_manager,
                extras,
            )
        else:
            _emit_human_lines(
                [f"{verb.capitalize()} {entity} -> {target_out}"],
                secret_manager,
                extras,
            )
    return EXIT_SUCCESS


def _detect_json_flag(argv: Sequence[str]) -> bool:
    return "--json" in argv


def _detect_command_name(argv: Sequence[str]) -> str:
    for token in argv:
        if not token.startswith("-"):
            return token
    return "cli"


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    secret_manager = SecretManager()
    extras = _extra_secrets(secret_manager)
    json_mode = _detect_json_flag(raw_argv)
    fallback_cmd = _detect_command_name(raw_argv)

    parser = _build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_SUCCESS
        return code
    except _CLIUsageError as exc:
        return _emit_error(
            command=fallback_cmd,
            exit_code=EXIT_GENERAL_ERROR,
            error_type="CLIUsageError",
            message=str(exc),
            json_mode=json_mode,
            secret_manager=secret_manager,
            extras=extras,
        )

    cmd = str(getattr(args, "command", fallback_cmd))
    use_json = bool(getattr(args, "json", json_mode))

    try:
        if cmd == "validate":
            return _handle_validate(args, secret_manager, extras)
        if cmd == "generate":
            return _handle_generate(args, secret_manager, extras)
        if cmd == "edit":
            return _handle_edit(args, secret_manager, extras)
        if cmd == "export":
            return _handle_export(args, secret_manager, extras)
        if cmd == "import-pdf":
            return _handle_import_pdf(args, secret_manager, extras)
        if cmd == "ai-propose":
            return _handle_ai_propose(args, secret_manager, extras)
        if cmd == "crud":
            return _handle_crud(args, secret_manager, extras)
        return _emit_error(
            command=cmd,
            exit_code=EXIT_GENERAL_ERROR,
            error_type="UnknownCommand",
            message=f"Unknown CLI subcommand {cmd!r}.",
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )
    except (StorageError, PDFImportError) as exc:
        return _emit_error(
            command=cmd,
            exit_code=EXIT_STORAGE_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )
    except ValidationError as exc:
        errors = [c for c in exc.conflicts if c.is_error]
        warnings = [c for c in exc.conflicts if c.is_warning]
        return _emit_error(
            command=cmd,
            exit_code=EXIT_VALIDATION_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
            conflicts=errors,
            warnings=warnings,
        )
    except (
        DuplicateEntityError,
        EntityNotFoundError,
        ReferentialIntegrityError,
        TypeError,
        ValueError,
        KeyError,
    ) as exc:
        return _emit_error(
            command=cmd,
            exit_code=EXIT_VALIDATION_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )
    except AIServiceError as exc:
        return _emit_error(
            command=cmd,
            exit_code=EXIT_GENERAL_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )
    except TimetableError as exc:
        return _emit_error(
            command=cmd,
            exit_code=EXIT_GENERAL_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )
    except OSError as exc:
        return _emit_error(
            command=cmd,
            exit_code=EXIT_STORAGE_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )
    except Exception as exc:
        return _emit_error(
            command=cmd,
            exit_code=EXIT_GENERAL_ERROR,
            error_type=type(exc).__name__,
            message=str(exc),
            json_mode=use_json,
            secret_manager=secret_manager,
            extras=extras,
        )


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "EXIT_GENERAL_ERROR",
    "EXIT_STORAGE_ERROR",
    "EXIT_SUCCESS",
    "EXIT_VALIDATION_ERROR",
    "main",
]
