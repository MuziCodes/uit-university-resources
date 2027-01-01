"""AI Assistant orchestration layer with deterministic 3-gate validation.

Implements ``AIReviewResult`` and ``AITimetableService`` per ``PROJECT.md``
Section 4 and ``SPEC.md`` §7.3:
- Natural-language edit proposals, preference-guided generation, and optimization
- Zero caller ``Timetable`` / ``ScheduleDataset`` mutation during proposal review
- Automatic graceful fallback to ``LocalDeterministicAIProvider`` when allowed
- Secret redaction across all summaries, proposals, and error messages
- Hard 3-gate ``apply_reviewed_proposal`` (``user_confirmed=True``, ``is_valid``,
  and fresh re-validation on ``service.timetable.clone()`` before committing)

Zero GUI, ``eval``, ``exec``, ``shell=True``, or ``assert`` statements.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.core.service import ReplaceTimetableCommand, SchedulerService
from src.core.validator import ConstraintValidator
from src.models.config import VALID_AI_PROPOSAL_ACTIONS
from src.models.entities import (
    AIEditProposal,
    Conflict,
    ConflictSeverity,
    ScheduleDataset,
    SoftMetrics,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)
from src.models.errors import AIServiceError, ValidationError

from .providers import (
    AIProvider,
    GeminiAIProvider,
    LocalDeterministicAIProvider,
)
from .secrets_manager import SecretManager


@dataclass(frozen=True)
class AIReviewResult:
    """Immutable deterministic validation preview for an AI timetable proposal."""

    is_valid: bool
    mode: str
    proposals: tuple[AIEditProposal, ...]
    proposed_timetable: Timetable
    conflicts: tuple[Conflict, ...]
    warnings: tuple[Conflict, ...]
    before_metrics: SoftMetrics | None
    after_metrics: SoftMetrics | None
    summary: str
    source: str
    used_fallback: bool = False


class AITimetableService:
    """Coordinates AI providers with deterministic ``ConstraintValidator`` gates."""

    def __init__(
        self,
        provider: AIProvider | None = None,
        fallback_provider: AIProvider | None = None,
        validator: ConstraintValidator | None = None,
        *,
        offline: bool = False,
        config_path: Path | str | None = None,
        allow_local_fallback: bool = True,
    ) -> None:
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        if type(offline) is not bool:
            raise TypeError(f"offline must be a bool, got {type(offline).__name__}.")
        if type(allow_local_fallback) is not bool:
            raise TypeError(
                "allow_local_fallback must be a bool, "
                f"got {type(allow_local_fallback).__name__}."
            )

        self._validator: ConstraintValidator = validator or ConstraintValidator()
        self._secret_manager = SecretManager()
        self._offline = offline
        self._allow_local_fallback = allow_local_fallback
        self._config_path = Path(config_path) if config_path is not None else None
        self._fallback_provider: AIProvider = (
            fallback_provider
            if fallback_provider is not None
            else LocalDeterministicAIProvider(validator=self._validator)
        )

        if provider is not None:
            self._provider: AIProvider = provider
        elif offline:
            self._provider = self._fallback_provider
        else:
            api_key = self._secret_manager.get_gemini_api_key(
                config_path=self._config_path
            )
            if api_key:
                self._provider = GeminiAIProvider(
                    api_key=api_key,
                    secret_manager=self._secret_manager,
                )
            else:
                self._provider = self._fallback_provider

    @property
    def provider(self) -> AIProvider:
        """Return the active primary AI provider."""
        return self._provider

    @property
    def fallback_provider(self) -> AIProvider:
        """Return the offline fallback AI provider."""
        return self._fallback_provider

    @property
    def validator(self) -> ConstraintValidator:
        """Return the deterministic constraint validator."""
        return self._validator

    def _sanitize(self, text: str) -> str:
        """Redact any known secrets from diagnostic/summary strings."""
        extras: list[str] = []
        explicit_key = getattr(self._provider, "_explicit_api_key", None)
        if isinstance(explicit_key, str) and explicit_key.strip():
            extras.append(explicit_key.strip())
        return self._secret_manager.redact_secrets(text, extra_secrets=extras)

    def _sanitize_proposal(self, proposal: AIEditProposal) -> AIEditProposal:
        return AIEditProposal(
            proposal_id=self._sanitize(proposal.proposal_id),
            action=proposal.action,
            entry_id=proposal.entry_id,
            target_slot_id=proposal.target_slot_id,
            target_room_id=proposal.target_room_id,
            target_instructor_id=proposal.target_instructor_id,
            course_id=proposal.course_id,
            rationale=self._sanitize(proposal.rationale),
            source=self._sanitize(proposal.source),
        )

    def _coerce_proposal(
        self,
        raw: Any,
        *,
        default_source: str,
        idx: int = 1,
    ) -> AIEditProposal:
        if isinstance(raw, AIEditProposal):
            return self._sanitize_proposal(raw)
        if isinstance(raw, str):
            import json

            raw = json.loads(raw)
        if isinstance(raw, dict):
            payload = dict(raw)
            payload.setdefault("proposal_id", f"ai-prop-{idx}")
            payload.setdefault("source", default_source)
            action = payload.get("action")
            if not isinstance(action, str) or action not in VALID_AI_PROPOSAL_ACTIONS:
                raise ValueError(f"Invalid proposal action: {action!r}")
            return self._sanitize_proposal(AIEditProposal.from_dict(payload))
        raise TypeError(f"Unsupported proposal output type: {type(raw).__name__}")

    def _coerce_proposals_list(
        self,
        raw: Any,
        *,
        default_source: str,
    ) -> tuple[AIEditProposal, ...]:
        if isinstance(raw, AIEditProposal):
            return (self._sanitize_proposal(raw),)
        if isinstance(raw, str):
            import json

            raw = json.loads(raw)
        if isinstance(raw, dict):
            if "proposals" in raw and isinstance(raw["proposals"], list):
                raw = raw["proposals"]
            else:
                return (self._coerce_proposal(raw, default_source=default_source, idx=1),)
        if isinstance(raw, (list, tuple)):
            return tuple(
                self._coerce_proposal(item, default_source=default_source, idx=idx)
                for idx, item in enumerate(raw, start=1)
            )
        raise TypeError(f"Unsupported proposals list output: {type(raw).__name__}")

    def _coerce_timetable(self, raw: Any) -> Timetable:
        if isinstance(raw, Timetable):
            cloned = raw.clone()
            if cloned.status == TimetableStatus.APPROVED:
                cloned.status = TimetableStatus.DRAFT
            return cloned
        if isinstance(raw, str):
            import json

            raw = json.loads(raw)
        if isinstance(raw, dict):
            tt = Timetable.from_dict(raw)
            if tt.status == TimetableStatus.APPROVED:
                tt.status = TimetableStatus.DRAFT
            return tt
        raise TypeError(f"Unsupported timetable output type: {type(raw).__name__}")

    def _build_entry_for_add(
        self,
        proposal: AIEditProposal,
        existing_entries: Sequence[TimetableEntry],
        dataset: ScheduleDataset,
    ) -> tuple[TimetableEntry | None, str | None]:
        course_id = proposal.course_id
        course = dataset.courses.get(course_id) if course_id is not None else None
        instructor_id = proposal.target_instructor_id or (
            course.instructor_id if course is not None else None
        )
        section_id = course.section_id if course is not None else None
        room_id = proposal.target_room_id
        slot_id = proposal.target_slot_id
        entry_id = proposal.entry_id or f"AI-ADD-{len(existing_entries) + 1}"

        if not all([course_id, instructor_id, section_id, room_id, slot_id]):
            return (
                None,
                f"Proposal {proposal.proposal_id!r} ('add') is missing required fields.",
            )
        try:
            entry = TimetableEntry(
                entry_id=entry_id,
                course_id=str(course_id),
                instructor_id=str(instructor_id),
                room_id=str(room_id),
                section_id=str(section_id),
                slot_id=str(slot_id),
            )
            return (entry, None)
        except (TypeError, ValueError) as exc:
            return (None, str(exc))

    def _apply_proposals_to_timetable(
        self,
        proposals: Sequence[AIEditProposal],
        base_timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> tuple[Timetable, list[Conflict]]:
        candidate = base_timetable.clone()
        if candidate.status == TimetableStatus.INVALID:
            candidate.status = TimetableStatus.DRAFT
        apply_errors: list[Conflict] = []

        for prop in proposals:
            if prop.action == "replace_timetable":
                apply_errors.append(
                    Conflict(
                        constraint_id="C-AI-PARSE",
                        message=(
                            f"Proposal {prop.proposal_id!r} action 'replace_timetable' "
                            "is not supported for single-entry edits."
                        ),
                        severity=ConflictSeverity.ERROR,
                    )
                )
                continue
            if prop.action in ("move", "reassign_room", "reassign_instructor"):
                if not prop.entry_id:
                    apply_errors.append(
                        Conflict(
                            constraint_id="C-REF",
                            message=f"Proposal {prop.proposal_id!r} missing entry_id.",
                            severity=ConflictSeverity.ERROR,
                        )
                    )
                    continue
                found_idx = -1
                for idx, item in enumerate(candidate.entries):
                    if item.entry_id == prop.entry_id:
                        found_idx = idx
                        break
                if found_idx == -1:
                    apply_errors.append(
                        Conflict(
                            constraint_id="C-REF",
                            message=(
                                f"Target entry {prop.entry_id!r} no longer exists "
                                "in timetable."
                            ),
                            entry_ids=(prop.entry_id,),
                            severity=ConflictSeverity.ERROR,
                        )
                    )
                    continue
                cur = candidate.entries[found_idx]
                candidate.entries[found_idx] = TimetableEntry(
                    entry_id=cur.entry_id,
                    course_id=cur.course_id,
                    instructor_id=(
                        prop.target_instructor_id
                        if prop.target_instructor_id is not None
                        else cur.instructor_id
                    ),
                    room_id=(
                        prop.target_room_id
                        if prop.target_room_id is not None
                        else cur.room_id
                    ),
                    section_id=cur.section_id,
                    slot_id=(
                        prop.target_slot_id
                        if prop.target_slot_id is not None
                        else cur.slot_id
                    ),
                )
            elif prop.action == "add":
                new_entry, err = self._build_entry_for_add(
                    prop, candidate.entries, dataset
                )
                if new_entry is None:
                    apply_errors.append(
                        Conflict(
                            constraint_id="C-REF",
                            message=err or "Invalid add proposal.",
                            severity=ConflictSeverity.ERROR,
                        )
                    )
                    continue
                candidate.entries.append(new_entry)
            elif prop.action == "remove":
                if not prop.entry_id:
                    apply_errors.append(
                        Conflict(
                            constraint_id="C-REF",
                            message=f"Remove proposal {prop.proposal_id!r} missing entry_id.",
                            severity=ConflictSeverity.ERROR,
                        )
                    )
                    continue
                prev_len = len(candidate.entries)
                candidate.entries = [
                    item for item in candidate.entries if item.entry_id != prop.entry_id
                ]
                if len(candidate.entries) == prev_len:
                    apply_errors.append(
                        Conflict(
                            constraint_id="C-REF",
                            message=(
                                f"Target entry {prop.entry_id!r} no longer exists "
                                "in timetable."
                            ),
                            entry_ids=(prop.entry_id,),
                            severity=ConflictSeverity.ERROR,
                        )
                    )

        return candidate, apply_errors

    def _split_diagnostics(
        self,
        raw_conflicts: Sequence[Conflict],
        extra_errors: Sequence[Conflict] = (),
    ) -> tuple[tuple[Conflict, ...], tuple[Conflict, ...]]:
        errors = [c for c in raw_conflicts if c.is_error]
        errors.extend(c for c in extra_errors if c.is_error)
        warnings = [c for c in raw_conflicts if c.is_warning]
        return tuple(errors), tuple(warnings)

    def propose_nl_edit(
        self,
        prompt: str,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> AIReviewResult:
        """Interpret an NL prompt, preview on cloned timetable, and validate."""
        if not isinstance(prompt, str):
            raise TypeError(f"prompt must be a string, got {type(prompt).__name__}.")
        if not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable, got {type(timetable).__name__}."
            )
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError(
                f"dataset must be a ScheduleDataset, got {type(dataset).__name__}."
            )

        before_metrics = self._validator.score_soft_constraints(timetable, dataset)

        def _make_invalid_nl_review(
            *,
            constraint_id: str,
            message: str,
            summary: str,
            source: str,
            used_fallback: bool,
        ) -> AIReviewResult:
            invalid_tt = timetable.clone()
            invalid_tt.status = TimetableStatus.INVALID
            return AIReviewResult(
                is_valid=False,
                mode="nl",
                proposals=(),
                proposed_timetable=invalid_tt,
                conflicts=(
                    Conflict(
                        constraint_id=constraint_id,
                        message=message,
                        severity=ConflictSeverity.ERROR,
                    ),
                ),
                warnings=(),
                before_metrics=before_metrics,
                after_metrics=before_metrics,
                summary=summary,
                source=self._sanitize(source),
                used_fallback=used_fallback,
            )

        if not prompt.strip():
            return _make_invalid_nl_review(
                constraint_id="C-AI-INPUT",
                message="Empty natural-language prompt.",
                summary="Empty natural-language prompt; no changes proposed.",
                source="assistant",
                used_fallback=False,
            )

        used_fallback = False
        source = self._provider.name
        raw_output: Any = None
        try:
            raw_output = self._provider.propose_nl_edit(prompt, timetable, dataset)
        except Exception as primary_exc:
            sanitized_err = self._sanitize(str(primary_exc))
            if (
                self._allow_local_fallback
                and self._provider is not self._fallback_provider
            ):
                try:
                    raw_output = self._fallback_provider.propose_nl_edit(
                        prompt, timetable, dataset
                    )
                    used_fallback = True
                    source = f"{self._fallback_provider.name} (fallback)"
                except AIServiceError as fb_exc:
                    fb_msg = self._sanitize(str(fb_exc))
                    return _make_invalid_nl_review(
                        constraint_id="C-AI-PARSE",
                        message=fb_msg or "Unable to interpret AI edit request.",
                        summary=f"Could not produce a valid edit proposal: {fb_msg}",
                        source=f"{self._fallback_provider.name} (fallback)",
                        used_fallback=True,
                    )
            elif isinstance(self._provider, LocalDeterministicAIProvider) and isinstance(
                primary_exc, AIServiceError
            ):
                return _make_invalid_nl_review(
                    constraint_id="C-AI-PARSE",
                    message=sanitized_err or "Unable to interpret AI edit request.",
                    summary=f"Could not interpret prompt: {sanitized_err}",
                    source=source,
                    used_fallback=False,
                )
            else:
                raise AIServiceError(sanitized_err) from primary_exc

        if isinstance(raw_output, Timetable):
            proposed_tt = self._coerce_timetable(raw_output)
            proposals: tuple[AIEditProposal, ...] = (
                AIEditProposal(
                    proposal_id="ai-nl-replace",
                    action="replace_timetable",
                    rationale="Full timetable update proposed.",
                    source=self._sanitize(source),
                ),
            )
            apply_errors: list[Conflict] = []
        else:
            proposals = self._coerce_proposals_list(
                raw_output, default_source=self._sanitize(source)
            )
            proposed_tt, apply_errors = self._apply_proposals_to_timetable(
                proposals, timetable, dataset
            )

        raw_conflicts = self._validator.validate_timetable(proposed_tt, dataset)
        errors, warnings = self._split_diagnostics(raw_conflicts, apply_errors)
        is_valid = len(errors) == 0 and proposed_tt.status != TimetableStatus.INVALID
        if not is_valid:
            proposed_tt.status = TimetableStatus.INVALID
        elif proposed_tt.status == TimetableStatus.APPROVED:
            proposed_tt.status = TimetableStatus.DRAFT

        after_metrics = self._validator.score_soft_constraints(proposed_tt, dataset)
        summary = self._sanitize(
            f"{'Valid' if is_valid else 'Conflicting'} NL edit proposal "
            f"from {source} ({len(proposals)} change(s), {len(errors)} error(s))."
        )
        return AIReviewResult(
            is_valid=is_valid,
            mode="nl",
            proposals=proposals,
            proposed_timetable=proposed_tt,
            conflicts=errors,
            warnings=warnings,
            before_metrics=before_metrics,
            after_metrics=after_metrics,
            summary=summary,
            source=self._sanitize(source),
            used_fallback=used_fallback,
        )

    def propose_generated_timetable(
        self,
        dataset: ScheduleDataset,
        preferences: str = "",
    ) -> AIReviewResult:
        """Generate a candidate timetable via provider (or fallback) and validate it."""
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError(
                f"dataset must be a ScheduleDataset, got {type(dataset).__name__}."
            )
        if not isinstance(preferences, str):
            raise TypeError(
                f"preferences must be a string, got {type(preferences).__name__}."
            )

        used_fallback = False
        source = self._provider.name
        raw_output: Any = None
        try:
            raw_output = self._provider.propose_generated_timetable(
                dataset, preferences
            )
        except Exception as primary_exc:
            sanitized_err = self._sanitize(str(primary_exc))
            if (
                self._allow_local_fallback
                and self._provider is not self._fallback_provider
            ):
                raw_output = self._fallback_provider.propose_generated_timetable(
                    dataset, preferences
                )
                used_fallback = True
                source = f"{self._fallback_provider.name} (fallback)"
            else:
                raise AIServiceError(sanitized_err) from primary_exc

        proposed_tt = self._coerce_timetable(raw_output)
        raw_conflicts = self._validator.validate_timetable(proposed_tt, dataset)
        extra_errors: list[Conflict] = []
        if proposed_tt.status == TimetableStatus.INVALID and not any(
            c.is_error for c in raw_conflicts
        ):
            extra_errors.append(
                Conflict(
                    constraint_id="C-SOLVER",
                    message="Generated timetable is incomplete or infeasible.",
                    severity=ConflictSeverity.ERROR,
                )
            )
        errors, warnings = self._split_diagnostics(raw_conflicts, extra_errors)
        is_valid = len(errors) == 0 and proposed_tt.status != TimetableStatus.INVALID
        if not is_valid:
            proposed_tt.status = TimetableStatus.INVALID
        else:
            proposed_tt.status = TimetableStatus.DRAFT

        after_metrics = self._validator.score_soft_constraints(proposed_tt, dataset)
        proposal = AIEditProposal(
            proposal_id="ai-generate-1",
            action="replace_timetable",
            rationale=self._sanitize(
                f"Generated {len(proposed_tt.entries)} session(s) via {source}."
            ),
            source=self._sanitize(source),
        )
        summary = self._sanitize(
            f"{'Valid' if is_valid else 'Invalid'} AI-generated schedule "
            f"({len(proposed_tt.entries)} sessions, {len(errors)} error(s))."
        )
        return AIReviewResult(
            is_valid=is_valid,
            mode="generate",
            proposals=(proposal,),
            proposed_timetable=proposed_tt,
            conflicts=errors,
            warnings=warnings,
            before_metrics=None,
            after_metrics=after_metrics,
            summary=summary,
            source=self._sanitize(source),
            used_fallback=used_fallback,
        )

    def propose_optimizations(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
        goal: str = "minimize_gaps",
    ) -> AIReviewResult:
        """Propose soft-constraint improvements on cloned timetable and validate."""
        if not isinstance(timetable, Timetable):
            raise TypeError(
                f"timetable must be a Timetable, got {type(timetable).__name__}."
            )
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError(
                f"dataset must be a ScheduleDataset, got {type(dataset).__name__}."
            )
        if not isinstance(goal, str):
            raise TypeError(f"goal must be a string, got {type(goal).__name__}.")

        before_metrics = self._validator.score_soft_constraints(timetable, dataset)
        used_fallback = False
        source = self._provider.name
        raw_output: Any = None
        try:
            raw_output = self._provider.propose_optimizations(
                timetable, dataset, goal
            )
        except Exception as primary_exc:
            sanitized_err = self._sanitize(str(primary_exc))
            if (
                self._allow_local_fallback
                and self._provider is not self._fallback_provider
            ):
                raw_output = self._fallback_provider.propose_optimizations(
                    timetable, dataset, goal
                )
                used_fallback = True
                source = f"{self._fallback_provider.name} (fallback)"
            else:
                raise AIServiceError(sanitized_err) from primary_exc

        if isinstance(raw_output, Timetable):
            proposed_tt = self._coerce_timetable(raw_output)
            proposals: tuple[AIEditProposal, ...] = (
                AIEditProposal(
                    proposal_id="ai-opt-replace",
                    action="replace_timetable",
                    rationale=self._sanitize(f"Optimization ({goal}) via {source}."),
                    source=self._sanitize(source),
                ),
            )
            apply_errors: list[Conflict] = []
        else:
            proposals = self._coerce_proposals_list(
                raw_output, default_source=self._sanitize(source)
            )
            proposed_tt, apply_errors = self._apply_proposals_to_timetable(
                proposals, timetable, dataset
            )

        raw_conflicts = self._validator.validate_timetable(proposed_tt, dataset)
        errors, warnings = self._split_diagnostics(raw_conflicts, apply_errors)
        is_valid = len(errors) == 0 and proposed_tt.status != TimetableStatus.INVALID
        if not is_valid:
            proposed_tt.status = TimetableStatus.INVALID
        elif proposed_tt.status == TimetableStatus.APPROVED:
            proposed_tt.status = TimetableStatus.DRAFT

        after_metrics = self._validator.score_soft_constraints(proposed_tt, dataset)
        summary = self._sanitize(
            f"{'Valid' if is_valid else 'Conflicting'} optimization review ({goal}) "
            f"via {source}: score {before_metrics.total_score:.2f} -> "
            f"{after_metrics.total_score:.2f} ({len(proposals)} move(s))."
        )
        return AIReviewResult(
            is_valid=is_valid,
            mode="optimize",
            proposals=proposals,
            proposed_timetable=proposed_tt,
            conflicts=errors,
            warnings=warnings,
            before_metrics=before_metrics,
            after_metrics=after_metrics,
            summary=summary,
            source=self._sanitize(source),
            used_fallback=used_fallback,
        )

    def apply_reviewed_proposal(
        self,
        review: AIReviewResult,
        service: SchedulerService,
        user_confirmed: bool,
    ) -> Timetable:
        """Apply a validated ``AIReviewResult`` after enforcing the 3-gate invariant.

        Gate 1: ``user_confirmed`` must be strictly ``True``.
        Gate 2: ``review.is_valid`` must be ``True`` with zero error conflicts.
        Gate 3: Fresh re-validation against ``service.timetable.clone()`` must
        pass with zero error conflicts before committing via ``service``.
        """
        if not isinstance(review, AIReviewResult):
            raise TypeError(
                f"review must be an AIReviewResult, got {type(review).__name__}."
            )
        if not isinstance(service, SchedulerService):
            raise TypeError(
                f"service must be a SchedulerService, got {type(service).__name__}."
            )
        if type(user_confirmed) is not bool:
            raise TypeError(
                f"user_confirmed must be a bool, got {type(user_confirmed).__name__}."
            )

        # Gate 1: Explicit human confirmation required.
        if not user_confirmed:
            raise ValidationError(
                "Explicit user confirmation (user_confirmed=True) is required "
                "before applying any AI proposal."
            )

        # Gate 2: Review must have passed deterministic preview validation.
        review_errors = [c for c in review.conflicts if c.is_error]
        if (
            not review.is_valid
            or review_errors
            or review.proposed_timetable.status == TimetableStatus.INVALID
        ):
            raise ValidationError(
                "Cannot apply an invalid or conflicting AI proposal.",
                conflicts=review_errors or None,
            )

        # Gate 3: Fresh re-validation on service.timetable.clone() before commit.
        is_full_replace = review.mode == "generate" or any(
            prop.action == "replace_timetable" for prop in review.proposals
        )
        if is_full_replace:
            candidate = review.proposed_timetable.clone()
            if candidate.status == TimetableStatus.APPROVED:
                candidate.status = TimetableStatus.DRAFT
            fresh = service.validator.validate_timetable(candidate, service.dataset)
            fresh_errors = [c for c in fresh if c.is_error]
            if fresh_errors or candidate.status == TimetableStatus.INVALID:
                raise ValidationError(
                    "Stale or conflicting AI timetable rejected upon re-validation.",
                    conflicts=fresh_errors or None,
                )
            cmd = ReplaceTimetableCommand(
                service,
                candidate,
                description=f"Apply AI {review.mode} ({review.source})",
            )
            service.undo_redo.execute(cmd)
            service.notify_observers("ai_applied")
            return service.timetable

        if not review.proposals:
            fresh = service.validator.validate_timetable(
                service.timetable.clone(), service.dataset
            )
            fresh_errors = [c for c in fresh if c.is_error]
            if fresh_errors:
                raise ValidationError(conflicts=fresh_errors)
            return service.timetable

        replayed, apply_errors = self._apply_proposals_to_timetable(
            review.proposals, service.timetable, service.dataset
        )
        if apply_errors:
            raise ValidationError(
                "Stale AI proposal could not be applied to current timetable.",
                conflicts=apply_errors,
            )

        fresh = service.validator.validate_timetable(replayed, service.dataset)
        fresh_errors = [c for c in fresh if c.is_error]
        if fresh_errors:
            raise ValidationError(
                "AI proposal introduces conflicts against current timetable state.",
                conflicts=fresh_errors,
            )

        # Commit cleanly through SchedulerService so Undo/Redo & Observers stay consistent.
        if len(review.proposals) == 1:
            prop = review.proposals[0]
            if prop.action in ("move", "reassign_room", "reassign_instructor"):
                service.edit_entry(
                    str(prop.entry_id),
                    new_slot_id=prop.target_slot_id,
                    new_room_id=prop.target_room_id,
                    new_instructor_id=prop.target_instructor_id,
                )
                return service.timetable
            if prop.action == "add":
                entry, err = self._build_entry_for_add(
                    prop, service.timetable.entries, service.dataset
                )
                if entry is None:
                    raise ValidationError(err or "Invalid add proposal.")
                service.add_entry(entry)
                return service.timetable
            if prop.action == "remove":
                service.remove_entry(str(prop.entry_id))
                return service.timetable

        cmd = ReplaceTimetableCommand(
            service,
            replayed,
            description=f"Apply AI {review.mode} ({len(review.proposals)} edits)",
        )
        service.undo_redo.execute(cmd)
        service.notify_observers("ai_applied")
        return service.timetable


__all__ = [
    "AIReviewResult",
    "AITimetableService",
]
