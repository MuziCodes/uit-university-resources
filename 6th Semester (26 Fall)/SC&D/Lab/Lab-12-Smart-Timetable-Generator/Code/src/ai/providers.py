"""AI provider abstractions, Gemini REST client, and offline deterministic provider.

Implements ``AIProvider``, ``GeminiAIProvider``, and ``LocalDeterministicAIProvider``
per ``PROJECT.md`` Section 4 and ``SPEC.md`` §7.2:
- Header-only ``x-goog-api-key`` auth (never ``?key=`` in URLs)
- Verified 4-model fallback chain (``GEMINI_MODEL_FALLBACK_CHAIN``)
- Thinking-part filtering (skips ``part.get("thought") is True``)
- Fail-fast on HTTP 400 / 401 / 403; model-chain retry on 404/429/503/timeout/malformed
- 100% offline ``LocalDeterministicAIProvider`` with strict target precedence

Zero GUI, ``eval``, ``exec``, ``shell=True``, or ``assert`` statements.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
import json
import re
from typing import Any
import urllib.error
import urllib.request

from src.core.scheduler import (
    CSPBacktrackingStrategy,
    SimulatedAnnealingOptimizer,
)
from src.core.validator import ConstraintValidator
from src.models.config import (
    GEMINI_API_KEY_HEADER,
    GEMINI_DEFAULT_MAX_OUTPUT_TOKENS,
    GEMINI_DEFAULT_TIMEOUT_SECONDS,
    GEMINI_GENERATE_ENDPOINT_TEMPLATE,
    GEMINI_MIN_MAX_OUTPUT_TOKENS,
    GEMINI_MODEL_FALLBACK_CHAIN,
    VALID_AI_PROPOSAL_ACTIONS,
    WEEKDAYS_ORDER,
)
from src.models.entities import (
    AIEditProposal,
    Instructor,
    ScheduleDataset,
    SchedulePolicy,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)
from src.models.errors import AIServiceError

from .secrets_manager import SecretManager

_FAIL_FAST_HTTP_CODES: frozenset[int] = frozenset({400, 401, 403})

_DAY_ALIASES: dict[str, str] = {
    "monday": "Monday",
    "mon": "Monday",
    "tuesday": "Tuesday",
    "tue": "Tuesday",
    "tues": "Tuesday",
    "wednesday": "Wednesday",
    "wed": "Wednesday",
    "thursday": "Thursday",
    "thu": "Thursday",
    "thur": "Thursday",
    "thurs": "Thursday",
    "friday": "Friday",
    "fri": "Friday",
    "saturday": "Saturday",
    "sat": "Saturday",
    "sunday": "Sunday",
    "sun": "Sunday",
}

_DAY_WORD_RE: re.Pattern[str] = re.compile(
    r"\b(" + "|".join(sorted(_DAY_ALIASES.keys(), key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)
_CLOCK_TIME_RE: re.Pattern[str] = re.compile(
    r"\b(\d{1,2}):(\d{2})(?:\s*(am|pm))?\b",
    re.IGNORECASE,
)
_PHANTOM_ROOM_RE: re.Pattern[str] = re.compile(
    r"\b(?:to|in|room)\s+((?:R|CL|CR|LH|LAB)-[A-Za-z0-9_-]+)\b",
    re.IGNORECASE,
)
_CODE_FENCE_RE: re.Pattern[str] = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def _strip_code_fences(text: str) -> str:
    """Remove optional surrounding markdown code fences."""
    match = _CODE_FENCE_RE.match(text.strip())
    if match:
        return match.group(1).strip()
    return text.strip()


def _extract_non_thought_text(payload: object) -> str:
    """Extract concatenated non-thought text parts from a Gemini response payload."""
    if not isinstance(payload, dict):
        raise ValueError("Gemini response JSON root must be an object.")
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("Gemini response contained no candidates.")
    first = candidates[0]
    if not isinstance(first, dict):
        raise ValueError("Gemini candidate[0] must be an object.")
    content = first.get("content")
    if not isinstance(content, dict):
        raise ValueError("Gemini candidate[0].content must be an object.")
    parts = content.get("parts")
    if not isinstance(parts, list) or not parts:
        raise ValueError("Gemini candidate[0].content.parts must be a non-empty list.")

    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought") is True:
            continue
        text = part.get("text")
        if isinstance(text, str) and text.strip():
            chunks.append(text.strip())

    if not chunks:
        raise ValueError("Gemini response contained no non-thought text parts.")
    return _strip_code_fences("\n".join(chunks))


def _contains_token(text: str, token: str) -> bool:
    """Check whether ``token`` appears in ``text`` respecting identifier boundaries."""
    if not token:
        return False
    pattern = re.compile(
        r"(?<![A-Za-z0-9_-])" + re.escape(token) + r"(?![A-Za-z0-9_-])",
        re.IGNORECASE,
    )
    return pattern.search(text) is not None


def _parse_clock_minutes(text: str) -> int | None:
    """Parse explicit ``HH:MM`` (with optional AM/PM) into minutes since midnight."""
    match = _CLOCK_TIME_RE.search(text)
    if match is None:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    meridiem = (match.group(3) or "").lower()
    if minute < 0 or minute > 59:
        return None
    if meridiem == "pm" and 1 <= hour <= 11:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    if hour < 0 or hour > 23:
        return None
    return (hour * 60) + minute


def _serialize_dataset_context(
    dataset: ScheduleDataset,
    timetable: Timetable | None = None,
) -> dict[str, Any]:
    """Build a compact JSON-serializable snapshot for Gemini prompts."""
    context: dict[str, Any] = {
        "working_days": list(dataset.working_days),
        "policy": dataset.policy.to_dict(),
        "time_slots": [slot.to_dict() for slot in dataset.sorted_time_slots()],
        "classrooms": [room.to_dict() for room in dataset.classrooms.values()],
        "instructors": [inst.to_dict() for inst in dataset.instructors.values()],
        "sections": [sec.to_dict() for sec in dataset.sections.values()],
        "courses": [course.to_dict() for course in dataset.courses.values()],
    }
    if timetable is not None:
        context["timetable"] = timetable.to_dict()
    return context


class AIProvider(ABC):
    """Abstract provider interface for cloud and local deterministic AI assistants."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable identifier for this AI provider."""

    @abstractmethod
    def propose_nl_edit(
        self,
        prompt: str,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> AIEditProposal:
        """Interpret a natural-language edit request into a structured proposal."""

    @abstractmethod
    def propose_generated_timetable(
        self,
        dataset: ScheduleDataset,
        preferences: str = "",
    ) -> Timetable:
        """Generate a candidate ``Timetable`` guided by optional ``preferences``."""

    @abstractmethod
    def propose_optimizations(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
        goal: str = "minimize_gaps",
    ) -> list[AIEditProposal]:
        """Propose soft-constraint optimization edits for ``timetable``."""

    @abstractmethod
    def test_connection(self) -> tuple[bool, str]:
        """Verify provider connectivity and return ``(ok, sanitized_message)``."""


class GeminiAIProvider(AIProvider):
    """Google Gemini REST API provider with header auth and 4-model fallback chain."""

    def __init__(
        self,
        api_key: str | None = None,
        secret_manager: SecretManager | None = None,
        models: Sequence[str] | None = None,
        timeout: float = GEMINI_DEFAULT_TIMEOUT_SECONDS,
        max_output_tokens: int = GEMINI_DEFAULT_MAX_OUTPUT_TOKENS,
    ) -> None:
        self._secret_manager = secret_manager or SecretManager()
        self._explicit_api_key = (
            api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        )
        chain = tuple(models) if models is not None else GEMINI_MODEL_FALLBACK_CHAIN
        if not chain:
            raise ValueError("models fallback chain must not be empty.")
        self._models: tuple[str, ...] = chain
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise TypeError("timeout must be numeric.")
        if float(timeout) <= 0:
            raise ValueError("timeout must be > 0.")
        self._timeout = float(timeout)
        if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int):
            raise TypeError("max_output_tokens must be an int.")
        self._max_output_tokens = max(
            GEMINI_MIN_MAX_OUTPUT_TOKENS, max_output_tokens
        )

    @property
    def name(self) -> str:
        return "gemini"

    def _resolve_api_key(self) -> str:
        key = self._explicit_api_key or self._secret_manager.get_gemini_api_key()
        if not key:
            raise AIServiceError("Gemini API key is not configured.")
        return key

    def _sanitize(self, text: str, api_key: str | None) -> str:
        extras = (api_key,) if api_key else ()
        return self._secret_manager.redact_secrets(text, extra_secrets=extras)

    def _build_request(
        self,
        model: str,
        api_key: str,
        prompt_text: str,
        *,
        response_mime_type: str | None = "application/json",
    ) -> urllib.request.Request:
        url = GEMINI_GENERATE_ENDPOINT_TEMPLATE.format(model=model)
        gen_config: dict[str, Any] = {
            "maxOutputTokens": max(
                GEMINI_MIN_MAX_OUTPUT_TOKENS, self._max_output_tokens
            ),
        }
        if response_mime_type is not None:
            gen_config["responseMimeType"] = response_mime_type
        body = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": gen_config,
        }
        return urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                GEMINI_API_KEY_HEADER: api_key,
            },
            method="POST",
        )

    def _call_with_fallback(
        self,
        prompt_text: str,
        *,
        expect_json: bool = True,
    ) -> tuple[Any, str]:
        api_key = self._resolve_api_key()
        last_error = "No models attempted."
        response_mime = "application/json" if expect_json else None

        for model in self._models:
            req = self._build_request(
                model,
                api_key,
                prompt_text,
                response_mime_type=response_mime,
            )
            if not req.full_url.startswith("https://"):
                raise AIServiceError("Gemini endpoint must use HTTPS.")
            try:
                urlopen_fn = getattr(urllib.request, "urlopen")
                with urlopen_fn(req, timeout=self._timeout) as resp:
                    raw_bytes = resp.read()
                decoded = json.loads(raw_bytes.decode("utf-8"))
                extracted_text = _extract_non_thought_text(decoded)
                if expect_json:
                    parsed = json.loads(extracted_text)
                    return parsed, model
                return extracted_text, model
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    raw_err = exc.read()
                    err_body = raw_err.decode("utf-8", errors="replace")
                except Exception:
                    err_body = str(exc)
                sanitized_detail = self._sanitize(
                    f"HTTP {exc.code}: {err_body}", api_key
                )
                if exc.code in _FAIL_FAST_HTTP_CODES:
                    raise AIServiceError(
                        f"Gemini authentication/request error ({sanitized_detail})"
                    ) from exc
                last_error = sanitized_detail
                continue
            except (
                urllib.error.URLError,
                TimeoutError,
                OSError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                ValueError,
                KeyError,
                TypeError,
            ) as exc:
                last_error = self._sanitize(str(exc), api_key)
                continue

        raise AIServiceError(
            self._sanitize(
                f"All Gemini models failed ({last_error})", api_key
            )
        )

    def _parse_proposal_dict(
        self,
        raw: Any,
        *,
        model_used: str,
        default_id: str,
        default_action: str = "move",
    ) -> AIEditProposal:
        if not isinstance(raw, dict):
            raise ValueError("Proposal JSON must be an object.")
        action = raw.get("action") or default_action
        if not isinstance(action, str) or action not in VALID_AI_PROPOSAL_ACTIONS:
            raise ValueError(f"Unsupported proposal action: {action!r}")
        proposal_id = str(raw.get("proposal_id") or default_id).strip() or default_id
        return AIEditProposal(
            proposal_id=proposal_id,
            action=action,
            entry_id=raw.get("entry_id"),
            target_slot_id=raw.get("target_slot_id"),
            target_room_id=raw.get("target_room_id"),
            target_instructor_id=raw.get("target_instructor_id"),
            course_id=raw.get("course_id"),
            rationale=str(raw.get("rationale") or ""),
            source=f"gemini:{model_used}",
        )

    def propose_nl_edit(
        self,
        prompt: str,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> AIEditProposal:
        if not isinstance(prompt, str):
            raise TypeError(f"prompt must be a string, got {type(prompt).__name__}.")
        if not prompt.strip():
            raise AIServiceError("Prompt must not be empty.")
        if not isinstance(timetable, Timetable):
            raise TypeError("timetable must be a Timetable.")
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset.")

        instruction = (
            "You are a university timetable scheduling assistant. "
            "Convert the user's request into a single JSON object matching:\n"
            '{"proposal_id": "gemini-nl-1", '
            '"action": "move|reassign_room|reassign_instructor|add|remove|replace_timetable", '
            '"entry_id": "<entry_id or null>", '
            '"target_slot_id": "<slot_id or null>", '
            '"target_room_id": "<room_id or null>", '
            '"target_instructor_id": "<instructor_id or null>", '
            '"course_id": "<course_id or null>", '
            '"rationale": "<short explanation>"}\n'
            f"User request: {prompt.strip()}\n"
            f"Context JSON: {json.dumps(_serialize_dataset_context(dataset, timetable))}"
        )
        parsed, model_used = self._call_with_fallback(instruction, expect_json=True)
        if isinstance(parsed, dict) and "proposal" in parsed and isinstance(
            parsed["proposal"], dict
        ):
            parsed = parsed["proposal"]
        elif isinstance(parsed, list) and parsed:
            parsed = parsed[0]
        try:
            return self._parse_proposal_dict(
                parsed,
                model_used=model_used,
                default_id="gemini-nl-1",
            )
        except (TypeError, ValueError) as exc:
            raise AIServiceError(f"Invalid proposal structure from Gemini: {exc}") from exc

    def propose_generated_timetable(
        self,
        dataset: ScheduleDataset,
        preferences: str = "",
    ) -> Timetable:
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset.")
        if not isinstance(preferences, str):
            raise TypeError("preferences must be a string.")

        instruction = (
            "You are a university timetable generator. Produce a conflict-free "
            "schedule as JSON matching:\n"
            '{"timetable_id": "tt-ai-gemini", "entries": ['
            '{"entry_id": "...", "course_id": "...", "instructor_id": "...", '
            '"room_id": "...", "section_id": "...", "slot_id": "..."}]}\n'
            f"Preferences: {preferences.strip() or 'None'}\n"
            f"Dataset JSON: {json.dumps(_serialize_dataset_context(dataset))}"
        )
        parsed, _ = self._call_with_fallback(instruction, expect_json=True)
        if isinstance(parsed, dict) and isinstance(parsed.get("timetable"), dict):
            tt_dict = dict(parsed["timetable"])
        elif isinstance(parsed, dict):
            tt_dict = dict(parsed)
        else:
            raise AIServiceError("Invalid timetable JSON returned by Gemini.")

        tt_dict.setdefault("timetable_id", "tt-ai-gemini")
        tt_dict.setdefault("status", TimetableStatus.DRAFT.value)
        tt_dict.setdefault("term", f"{dataset.policy.term_type.value} Schedule")
        try:
            tt = Timetable.from_dict(tt_dict)
            if tt.status == TimetableStatus.APPROVED:
                tt.status = TimetableStatus.DRAFT
            return tt
        except (TypeError, ValueError) as exc:
            raise AIServiceError(f"Invalid timetable structure from Gemini: {exc}") from exc

    def propose_optimizations(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
        goal: str = "minimize_gaps",
    ) -> list[AIEditProposal]:
        if not isinstance(timetable, Timetable):
            raise TypeError("timetable must be a Timetable.")
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset.")
        if not isinstance(goal, str):
            raise TypeError("goal must be a string.")

        instruction = (
            "You are a university timetable optimizer. Propose conflict-free edit "
            "moves as JSON matching:\n"
            '{"proposals": [{"proposal_id": "gemini-opt-1", "action": "move", '
            '"entry_id": "...", "target_slot_id": "...", "target_room_id": "...", '
            '"rationale": "..."}]}\n'
            f"Optimization goal: {goal.strip() or 'minimize_gaps'}\n"
            f"Context JSON: {json.dumps(_serialize_dataset_context(dataset, timetable))}"
        )
        parsed, model_used = self._call_with_fallback(instruction, expect_json=True)
        raw_list: Any
        if isinstance(parsed, dict) and "proposals" in parsed:
            raw_list = parsed["proposals"]
        elif isinstance(parsed, list):
            raw_list = parsed
        elif isinstance(parsed, dict) and "action" in parsed:
            raw_list = [parsed]
        else:
            raise AIServiceError("Invalid optimization proposals JSON from Gemini.")

        if not isinstance(raw_list, list):
            raise AIServiceError("Gemini proposals field must be a list.")

        proposals: list[AIEditProposal] = []
        for idx, item in enumerate(raw_list, start=1):
            try:
                proposals.append(
                    self._parse_proposal_dict(
                        item,
                        model_used=model_used,
                        default_id=f"gemini-opt-{idx}",
                    )
                )
            except (TypeError, ValueError) as exc:
                raise AIServiceError(
                    f"Invalid optimization proposal[{idx}] from Gemini: {exc}"
                ) from exc
        return proposals

    def test_connection(self) -> tuple[bool, str]:
        """Verify live Gemini connectivity using header-only authentication."""
        api_key: str | None = None
        try:
            api_key = self._resolve_api_key()
            text, model = self._call_with_fallback(
                "Reply with OK",
                expect_json=False,
            )
            cleaned_text = self._sanitize(str(text), api_key).strip()
            preview = cleaned_text[:40] if cleaned_text else "OK"
            return (True, f"Connected ({model}): {preview}")
        except AIServiceError as exc:
            return (False, self._sanitize(str(exc), api_key))
        except Exception as exc:
            return (False, self._sanitize(str(exc), api_key))


class LocalDeterministicAIProvider(AIProvider):
    """100% offline deterministic AI provider using rule parsing, CSP, and SA."""

    def __init__(self, validator: ConstraintValidator | None = None) -> None:
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        self._validator = validator or ConstraintValidator()

    @property
    def name(self) -> str:
        return "local_deterministic"

    def _split_source_and_target(self, prompt: str) -> tuple[str, str]:
        """Split ``'... from X to Y'`` / ``'... to Y'`` so source and target stay distinct."""
        match = re.search(r"\bto\b", prompt, re.IGNORECASE)
        if match is None:
            return prompt, prompt
        return prompt[: match.start()], prompt[match.end() :]

    def _find_target_entry(
        self,
        prompt: str,
        source_clause: str,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> tuple[TimetableEntry | None, str | None]:
        """Locate the referenced ``TimetableEntry`` (and optional ``course_id``)."""
        entries = timetable.entries
        if not entries:
            for cid in sorted(dataset.courses.keys(), key=len, reverse=True):
                if _contains_token(prompt, cid):
                    return None, cid
            return None, None

        # 1. Exact entry_id match (longest ID first).
        for entry in sorted(entries, key=lambda e: len(e.entry_id), reverse=True):
            if _contains_token(source_clause, entry.entry_id) or _contains_token(
                prompt, entry.entry_id
            ):
                return entry, entry.course_id

        # 2. Course ID or Course Title match (longest ID first, e.g., CSE-301L before CSE-301).
        matched_course_id: str | None = None
        for cid in sorted(dataset.courses.keys(), key=len, reverse=True):
            if _contains_token(source_clause, cid) or _contains_token(prompt, cid):
                matched_course_id = cid
                break
        if matched_course_id is None:
            for course in sorted(
                dataset.courses.values(), key=lambda c: len(c.title), reverse=True
            ):
                if course.title and _contains_token(prompt, course.title):
                    matched_course_id = course.course_id
                    break

        if matched_course_id is not None:
            matching_entries = [
                e for e in entries if e.course_id == matched_course_id
            ]
            if not matching_entries:
                return None, matched_course_id
            day_match = _DAY_WORD_RE.search(source_clause)
            if day_match is not None:
                src_day = _DAY_ALIASES[day_match.group(1).lower()]
                for e in matching_entries:
                    slot = dataset.time_slots.get(e.slot_id)
                    if slot is not None and slot.day == src_day:
                        return e, matched_course_id
            return matching_entries[0], matched_course_id

        # 3. Instructor match in source clause.
        for inst in sorted(
            dataset.instructors.values(),
            key=lambda i: len(i.name),
            reverse=True,
        ):
            if (
                _contains_token(source_clause, inst.instructor_id)
                or (inst.name and _contains_token(source_clause, inst.name))
                or (inst.initials and _contains_token(source_clause, inst.initials))
            ):
                for e in entries:
                    if e.instructor_id == inst.instructor_id:
                        return e, e.course_id

        return None, None

    def _extract_target_room(
        self,
        target_clause: str,
        prompt: str,
        dataset: ScheduleDataset,
    ) -> str | None:
        search_area = target_clause if target_clause != prompt else prompt
        for room_id in sorted(dataset.classrooms.keys(), key=len, reverse=True):
            if _contains_token(search_area, room_id):
                return room_id
        for room in sorted(
            dataset.classrooms.values(), key=lambda r: len(r.name), reverse=True
        ):
            if room.name and _contains_token(search_area, room.name):
                return room.room_id
        phantom = _PHANTOM_ROOM_RE.search(prompt)
        if phantom is not None:
            return phantom.group(1)
        return None

    def _extract_target_instructor(
        self,
        target_clause: str,
        source_clause: str,
        dataset: ScheduleDataset,
    ) -> str | None:
        if target_clause == source_clause:
            return None
        for inst in sorted(
            dataset.instructors.values(),
            key=lambda i: len(i.instructor_id),
            reverse=True,
        ):
            if _contains_token(target_clause, inst.instructor_id):
                return inst.instructor_id
        for inst in sorted(
            dataset.instructors.values(), key=lambda i: len(i.name), reverse=True
        ):
            if inst.name and _contains_token(target_clause, inst.name):
                return inst.instructor_id
        for inst in sorted(
            dataset.instructors.values(), key=lambda i: len(i.initials), reverse=True
        ):
            if inst.initials and _contains_token(target_clause, inst.initials):
                return inst.instructor_id
        return None

    def _slot_chronological_key(self, slot: TimeSlot) -> tuple[int, int, int, str]:
        day_idx = (
            WEEKDAYS_ORDER.index(slot.day)
            if slot.day in WEEKDAYS_ORDER
            else len(WEEKDAYS_ORDER)
        )
        return (day_idx, slot.start_minutes, slot.end_minutes, slot.slot_id)

    def propose_nl_edit(
        self,
        prompt: str,
        timetable: Timetable,
        dataset: ScheduleDataset,
    ) -> AIEditProposal:
        if not isinstance(prompt, str):
            raise TypeError(f"prompt must be a string, got {type(prompt).__name__}.")
        if not isinstance(timetable, Timetable):
            raise TypeError("timetable must be a Timetable.")
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset.")

        cleaned = prompt.strip()
        if not cleaned:
            raise AIServiceError("Prompt must not be empty.")

        lower = cleaned.lower()
        source_clause, target_clause = self._split_source_and_target(cleaned)
        entry, matched_course_id = self._find_target_entry(
            cleaned, source_clause, timetable, dataset
        )

        # Explicit remove request.
        if any(tok in lower for tok in ("remove ", "delete ", "drop ")) and entry is not None:
            return AIEditProposal(
                proposal_id="local-nl-remove",
                action="remove",
                entry_id=entry.entry_id,
                course_id=entry.course_id,
                rationale=f"Remove entry {entry.entry_id} per request.",
                source="local",
            )

        if entry is None:
            # Support explicit add when course exists and prompt requests adding/scheduling.
            if (
                matched_course_id is not None
                and any(tok in lower for tok in ("add ", "schedule ", "create "))
            ):
                course = dataset.courses[matched_course_id]
                slot_id = self._pick_slot_for_unspecified(
                    course_requires_lab=course.requires_lab,
                    current_slot_id=None,
                    target_day=self._extract_day(target_clause),
                    time_window=self._extract_time_window(target_clause),
                    clock_minutes=_parse_clock_minutes(target_clause),
                    timetable=timetable,
                    dataset=dataset,
                    entry=TimetableEntry(
                        entry_id="__ADD_PROBE__",
                        course_id=course.course_id,
                        instructor_id=course.instructor_id,
                        room_id=next(iter(dataset.classrooms.keys()), "R-1"),
                        section_id=course.section_id,
                        slot_id=next(iter(dataset.time_slots.keys()), "S-1"),
                    ),
                    room_id=self._extract_target_room(target_clause, cleaned, dataset)
                    or next(iter(dataset.classrooms.keys()), ""),
                    instructor_id=course.instructor_id,
                )
                room_id = self._extract_target_room(target_clause, cleaned, dataset)
                if room_id is None:
                    for room in dataset.classrooms.values():
                        if course.requires_lab and not room.room_type.is_lab:
                            continue
                        room_id = room.room_id
                        break
                if slot_id is not None and room_id is not None:
                    return AIEditProposal(
                        proposal_id="local-nl-add",
                        action="add",
                        entry_id=f"AI-{course.course_id}-{len(timetable.entries) + 1}",
                        target_slot_id=slot_id,
                        target_room_id=room_id,
                        target_instructor_id=course.instructor_id,
                        course_id=course.course_id,
                        rationale=f"Schedule {course.course_id} at {slot_id} in {room_id}.",
                        source="local",
                    )
            raise AIServiceError(
                "Could not identify an existing timetable entry or course in prompt."
            )

        course_obj = dataset.courses.get(entry.course_id)
        requires_lab = course_obj.requires_lab if course_obj is not None else False

        sorted_slot_ids = sorted(dataset.time_slots.keys(), key=len, reverse=True)
        explicit_slot_id: str | None = None
        for sid in sorted_slot_ids:
            if _contains_token(target_clause, sid):
                explicit_slot_id = sid
                break
        if explicit_slot_id is None and target_clause == cleaned:
            for sid in sorted_slot_ids:
                if _contains_token(cleaned, sid):
                    explicit_slot_id = sid
                    break

        explicit_day = self._extract_day(target_clause)
        explicit_clock_minutes = _parse_clock_minutes(target_clause)
        explicit_window = self._extract_time_window(target_clause)
        explicit_room = self._extract_target_room(target_clause, cleaned, dataset)
        explicit_instructor = self._extract_target_instructor(
            target_clause, source_clause, dataset
        )

        if (
            explicit_slot_id is None
            and explicit_day is None
            and explicit_clock_minutes is None
            and explicit_window is None
            and explicit_room is None
            and explicit_instructor is None
        ):
            raise AIServiceError(
                "Prompt did not specify any target slot, day, time, room, or instructor."
            )

        # Target Precedence: honor explicit slot/day+clock/room/instructor verbatim!
        target_room_id = explicit_room if explicit_room is not None else entry.room_id
        target_instructor_id = (
            explicit_instructor
            if explicit_instructor is not None
            else entry.instructor_id
        )
        target_slot_id: str | None = None

        if explicit_slot_id is not None:
            target_slot_id = explicit_slot_id
        elif explicit_day is not None and explicit_clock_minutes is not None:
            matching_exact = [
                slot
                for slot in dataset.time_slots.values()
                if slot.day == explicit_day
                and slot.start_minutes == explicit_clock_minutes
            ]
            if not matching_exact:
                raise AIServiceError(
                    f"No time slot matches {explicit_day} at "
                    f"{explicit_clock_minutes // 60:02d}:"
                    f"{explicit_clock_minutes % 60:02d}."
                )
            matching_exact.sort(
                key=lambda s: (
                    0 if s.is_lab_slot == requires_lab else 1,
                    self._slot_chronological_key(s),
                )
            )
            target_slot_id = matching_exact[0].slot_id
        elif (
            explicit_day is not None
            or explicit_clock_minutes is not None
            or explicit_window is not None
        ):
            target_slot_id = self._pick_slot_for_unspecified(
                course_requires_lab=requires_lab,
                current_slot_id=entry.slot_id,
                target_day=explicit_day,
                time_window=explicit_window,
                clock_minutes=explicit_clock_minutes,
                timetable=timetable,
                dataset=dataset,
                entry=entry,
                room_id=target_room_id,
                instructor_id=target_instructor_id,
            )
            if target_slot_id is None:
                raise AIServiceError(
                    "No time slot in dataset satisfies the requested day/time criteria."
                )

        if target_slot_id is not None and target_slot_id != entry.slot_id:
            action = "move"
        elif explicit_room is not None and explicit_room != entry.room_id:
            action = "reassign_room"
        elif (
            explicit_instructor is not None
            and explicit_instructor != entry.instructor_id
        ):
            action = "reassign_instructor"
        else:
            action = "move"

        return AIEditProposal(
            proposal_id=f"local-nl-{entry.entry_id}",
            action=action,
            entry_id=entry.entry_id,
            target_slot_id=target_slot_id if action == "move" else None,
            target_room_id=explicit_room,
            target_instructor_id=explicit_instructor,
            course_id=entry.course_id,
            rationale=(
                f"Parsed local edit for {entry.entry_id} ({entry.course_id}): "
                f"slot={target_slot_id or entry.slot_id}, "
                f"room={target_room_id}, instructor={target_instructor_id}."
            ),
            source="local",
        )

    def _extract_day(self, clause: str) -> str | None:
        match = _DAY_WORD_RE.search(clause)
        if match is None:
            return None
        return _DAY_ALIASES.get(match.group(1).lower())

    def _extract_time_window(self, clause: str) -> str | None:
        lower = clause.lower()
        if "morning" in lower:
            return "morning"
        if "afternoon" in lower:
            return "afternoon"
        if "evening" in lower:
            return "evening"
        return None

    def _pick_slot_for_unspecified(
        self,
        *,
        course_requires_lab: bool,
        current_slot_id: str | None,
        target_day: str | None,
        time_window: str | None,
        clock_minutes: int | None,
        timetable: Timetable,
        dataset: ScheduleDataset,
        entry: TimetableEntry,
        room_id: str,
        instructor_id: str,
    ) -> str | None:
        working_days = frozenset(dataset.working_days)
        candidates: list[TimeSlot] = []
        for slot in dataset.sorted_time_slots():
            if slot.day not in working_days:
                continue
            if target_day is not None and slot.day != target_day:
                continue
            if clock_minutes is not None and slot.start_minutes != clock_minutes:
                continue
            if time_window == "morning" and slot.start_minutes >= 12 * 60:
                continue
            if time_window == "afternoon" and not (
                12 * 60 <= slot.start_minutes < 17 * 60
            ):
                continue
            if time_window == "evening" and slot.start_minutes < 17 * 60:
                continue
            candidates.append(slot)

        if not candidates:
            return None

        # Prefer slots matching course lab/lecture type and different from current_slot_id.
        type_matched = [
            s for s in candidates if s.is_lab_slot == course_requires_lab
        ]
        pool = type_matched if type_matched else candidates
        if current_slot_id is not None:
            other_pool = [s for s in pool if s.slot_id != current_slot_id]
            if other_pool:
                pool = other_pool

        instructor = dataset.instructors.get(instructor_id)
        ordered_pool = sorted(
            pool,
            key=lambda s: (
                0 if (instructor is not None and instructor.prefers_slot(s.slot_id)) else 1,
                1
                if (
                    dataset.policy.avoid_friday_jummah
                    and dataset.policy.overlaps_jummah(s)
                )
                else 0,
                self._slot_chronological_key(s),
            ),
        )

        # Search for first conflict-free candidate across unspecified dimensions.
        for slot in ordered_pool:
            trial = TimetableEntry(
                entry_id=entry.entry_id,
                course_id=entry.course_id,
                instructor_id=instructor_id,
                room_id=room_id,
                section_id=entry.section_id,
                slot_id=slot.slot_id,
            )
            conflicts = self._validator.validate_candidate_entry(
                trial,
                timetable,
                dataset,
                exclude_entry_id=entry.entry_id,
            )
            if not any(c.is_error for c in conflicts):
                return slot.slot_id

        # If every candidate in the requested window conflicts, return the top matching
        # slot so ConstraintValidator surfaces the concrete conflict accurately.
        return ordered_pool[0].slot_id

    def propose_generated_timetable(
        self,
        dataset: ScheduleDataset,
        preferences: str = "",
    ) -> Timetable:
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset.")
        if not isinstance(preferences, str):
            raise TypeError("preferences must be a string.")

        working_ds = dataset.clone()
        lower = preferences.lower()

        if any(
            phrase in lower
            for phrase in ("avoid friday", "no friday", "avoid jummah", "jummah")
        ):
            policy = working_ds.policy
            working_ds.policy = SchedulePolicy(
                strict_lecture_room_separation=policy.strict_lecture_room_separation,
                avoid_friday_jummah=True,
                jummah_start=policy.jummah_start,
                jummah_end=policy.jummah_end,
                treat_placeholder_faculty_as_warning=(
                    policy.treat_placeholder_faculty_as_warning
                ),
                term_type=policy.term_type,
            )

        prefer_morning = "morning" in lower
        prefer_afternoon = "afternoon" in lower
        if prefer_morning or prefer_afternoon:
            preferred_ids = [
                slot.slot_id
                for slot in working_ds.sorted_time_slots()
                if (prefer_morning and slot.start_minutes < 12 * 60)
                or (prefer_afternoon and slot.start_minutes >= 12 * 60)
            ]
            if preferred_ids:
                for inst_id, inst in list(working_ds.instructors.items()):
                    merged_prefs = list(
                        dict.fromkeys(list(inst.preferred_slot_ids) + preferred_ids)
                    )
                    working_ds.instructors[inst_id] = Instructor(
                        instructor_id=inst.instructor_id,
                        name=inst.name,
                        available_slot_ids=list(inst.available_slot_ids),
                        initials=inst.initials,
                        department=inst.department,
                        preferred_slot_ids=merged_prefs,
                        is_placeholder=inst.is_placeholder,
                    )

        csp = CSPBacktrackingStrategy(validator=self._validator)
        gen_result = csp.generate(working_ds, seed=42)
        if not gen_result.success:
            return gen_result.timetable

        optimizer = SimulatedAnnealingOptimizer(validator=self._validator)
        opt_tt, _, _, _ = optimizer.optimize(
            gen_result.timetable,
            working_ds,
            max_iterations=200,
            seed=42,
        )
        opt_tt.status = TimetableStatus.DRAFT
        return opt_tt

    def propose_optimizations(
        self,
        timetable: Timetable,
        dataset: ScheduleDataset,
        goal: str = "minimize_gaps",
    ) -> list[AIEditProposal]:
        if not isinstance(timetable, Timetable):
            raise TypeError("timetable must be a Timetable.")
        if not isinstance(dataset, ScheduleDataset):
            raise TypeError("dataset must be a ScheduleDataset.")
        if not isinstance(goal, str):
            raise TypeError("goal must be a string.")

        optimizer = SimulatedAnnealingOptimizer(validator=self._validator)
        _, proposals, _, _ = optimizer.optimize(
            timetable,
            dataset,
            max_iterations=500,
            seed=42,
        )
        return proposals

    def test_connection(self) -> tuple[bool, str]:
        return (True, "Local deterministic AI provider ready (offline mode).")


LocalAIProvider = LocalDeterministicAIProvider

__all__ = [
    "AIProvider",
    "GeminiAIProvider",
    "LocalAIProvider",
    "LocalDeterministicAIProvider",
]
