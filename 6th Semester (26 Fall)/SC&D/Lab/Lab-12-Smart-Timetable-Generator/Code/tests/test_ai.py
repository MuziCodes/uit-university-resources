"""Black-box acceptance and regression tests for ``src.ai`` (M4).

Covers:
1. ``GeminiAIProvider`` via mocked ``urllib.request.urlopen`` (header-only
   ``x-goog-api-key`` auth, zero ``?key=`` query params, ``maxOutputTokens >= 1024``,
   ``thought: true`` part filtering, 4-model fallback on 404/429/503/timeout,
   fail-fast single call on 400 ``API_KEY_INVALID`` / 401 / 403 with secret
   redaction, and ``test_connection()``).
2. ``LocalDeterministicAIProvider`` offline behavior (target precedence,
   unspecified-dimension search, unparseable/empty prompt rejection,
   ``propose_generated_timetable``, ``propose_optimizations``, and dynamic
   elective/new-faculty prompt handling).
3. ``AITimetableService`` 3-gate ``apply_reviewed_proposal`` (rejecting
   ``user_confirmed=False``, rejecting ``is_valid=False``, rejecting stale
   reviews invalidated by concurrent edits, undoable commit via
   ``SchedulerService``) and Gemini -> Local fallback behavior.
"""

from __future__ import annotations

from io import BytesIO
import json
from typing import Any
import unittest
from unittest.mock import patch
import urllib.error

from src.ai.assistant import AIReviewResult, AITimetableService
from src.ai.providers import AIProvider, GeminiAIProvider, LocalDeterministicAIProvider
from src.core.service import SchedulerService, TimetableObserver
from src.models import (
    AIEditProposal,
    AIServiceError,
    Classroom,
    Course,
    GEMINI_API_KEY_HEADER,
    GEMINI_MIN_MAX_OUTPUT_TOKENS,
    GEMINI_MODEL_FALLBACK_CHAIN,
    Instructor,
    RoomType,
    ScheduleDataset,
    SchedulePolicy,
    SoftMetrics,
    StudentSection,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
    ValidationError,
)


def _runtime_dummy_key(tag: str = "AI_TEST") -> str:
    """Construct a runtime-only dummy key without static token literals."""
    return "_".join(["DUMMY", "TEST", "KEY", tag])


def _make_gemini_response(parts: list[dict[str, Any]]) -> Any:
    """Build a context-manager HTTP response stub mimicking Gemini REST JSON."""
    payload = json.dumps({"candidates": [{"content": {"parts": parts}}]}).encode("utf-8")

    class _FakeHTTPResponse:
        def __init__(self, body: bytes) -> None:
            self._buf = BytesIO(body)
            self.status = 200

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self) -> _FakeHTTPResponse:
            return self

        def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
            self._buf.close()
            return False

    return _FakeHTTPResponse(payload)


def _make_http_error(url: str, code: int, body_text: str) -> urllib.error.HTTPError:
    """Construct a ``urllib.error.HTTPError`` with a readable BytesIO body."""
    return urllib.error.HTTPError(
        url=url,
        code=code,
        msg=f"HTTP {code}",
        hdrs=None,  # type: ignore[arg-type]
        fp=BytesIO(body_text.encode("utf-8")),
    )


def _build_ai_dataset() -> ScheduleDataset:
    """Create a rich, conflict-free dataset for offline AI & 3-gate tests."""
    slots = {
        "MON_0830": TimeSlot("MON_0830", "Monday", "08:30", "09:25", is_lab_slot=False),
        "MON_0930": TimeSlot("MON_0930", "Monday", "09:30", "10:25", is_lab_slot=False),
        "MON_1130": TimeSlot("MON_1130", "Monday", "11:30", "12:25", is_lab_slot=False),
        "TUE_0830": TimeSlot("TUE_0830", "Tuesday", "08:30", "09:25", is_lab_slot=False),
        "TUE_0930": TimeSlot("TUE_0930", "Tuesday", "09:30", "10:25", is_lab_slot=False),
        "WED_0830": TimeSlot("WED_0830", "Wednesday", "08:30", "09:25", is_lab_slot=False),
        "THU_0830": TimeSlot("THU_0830", "Thursday", "08:30", "09:25", is_lab_slot=False),
        "FRI_0830": TimeSlot("FRI_0830", "Friday", "08:30", "09:25", is_lab_slot=False),
        "FRI_1230": TimeSlot("FRI_1230", "Friday", "12:30", "13:25", is_lab_slot=False),
        "THU_LAB_1330": TimeSlot(
            "THU_LAB_1330", "Thursday", "13:30", "16:25", is_lab_slot=True
        ),
    }
    all_slot_ids = list(slots.keys())
    instructors = {
        "I-1": Instructor(
            "I-1",
            "Dr. Ayesha Khan",
            available_slot_ids=list(all_slot_ids),
            initials="AK",
            preferred_slot_ids=["TUE_0830", "WED_0830"],
        ),
        "I-2": Instructor(
            "I-2",
            "Engr. Bilal Ahmed",
            available_slot_ids=list(all_slot_ids),
            initials="BA",
            preferred_slot_ids=["MON_0830", "THU_0830"],
        ),
    }
    classrooms = {
        "R-101": Classroom("R-101", capacity=50, room_type=RoomType.LECTURE),
        "R-201": Classroom("R-201", capacity=50, room_type=RoomType.LECTURE),
        "CL-I": Classroom("CL-I", capacity=72, room_type=RoomType.COMPUTER_LAB),
    }
    sections = {
        "SEC-A": StudentSection("SEC-A", "BSSE-5A", size=40),
        "SEC-B": StudentSection("SEC-B", "BSSE-5B", size=35),
    }
    courses = {
        "CSE-301": Course(
            "CSE-301",
            "Software Construction",
            instructor_id="I-1",
            section_id="SEC-A",
            weekly_sessions=2,
            requires_lab=False,
        ),
        "CSE-301L": Course(
            "CSE-301L",
            "Software Construction Lab",
            instructor_id="I-2",
            section_id="SEC-A",
            weekly_sessions=1,
            requires_lab=True,
            theory_credits=0,
            lab_credits=1,
            session_duration_minutes=175,
        ),
        "CSC-201": Course(
            "CSC-201",
            "Data Structures",
            instructor_id="I-2",
            section_id="SEC-B",
            weekly_sessions=1,
            requires_lab=False,
        ),
    }
    return ScheduleDataset(
        courses=courses,
        instructors=instructors,
        classrooms=classrooms,
        sections=sections,
        time_slots=slots,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        policy=SchedulePolicy(
            strict_lecture_room_separation=True,
            avoid_friday_jummah=True,
        ),
    )


def _build_valid_ai_timetable() -> Timetable:
    return Timetable(
        "TT-AI-BASE",
        status=TimetableStatus.DRAFT,
        entries=[
            TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
            TimetableEntry("E-2", "CSC-201", "I-2", "R-101", "SEC-B", "WED_0830"),
            TimetableEntry("E-3", "CSE-301L", "I-2", "CL-I", "SEC-A", "THU_LAB_1330"),
        ],
    )


class _CountingObserver(TimetableObserver):
    def __init__(self) -> None:
        self.events: list[str] = []

    def on_timetable_changed(self, timetable: Timetable, event: str) -> None:
        self.events.append(event)


class TestGeminiAIProviderMockedHTTP(unittest.TestCase):
    """Verify Gemini REST contract, header auth, thought filtering, and fallbacks."""

    def setUp(self) -> None:
        self.dataset = _build_ai_dataset()
        self.timetable = _build_valid_ai_timetable()
        self.dummy_key = _runtime_dummy_key("GEMINI_MOCK_99")
        self.provider = GeminiAIProvider(api_key=self.dummy_key)

    def _get_header_ci(self, req: Any, name: str) -> str | None:
        target = name.lower()
        for k, v in req.header_items():
            if k.lower() == target:
                return str(v)
        return None

    def test_header_only_auth_max_tokens_and_thought_filtering(self) -> None:
        captured_requests: list[Any] = []
        proposal_json = json.dumps(
            {
                "proposal_id": "P-GEMINI-1",
                "action": "move",
                "entry_id": "E-1",
                "target_slot_id": "TUE_0830",
                "target_room_id": "R-201",
                "rationale": "Move to Tuesday morning",
            }
        )

        def fake_urlopen(req: Any, timeout: float | None = None) -> Any:
            captured_requests.append(req)
            return _make_gemini_response(
                [
                    {"thought": True, "text": '{"action":"remove","entry_id":"E-999"}'},
                    {"text": f"```json\n{proposal_json}\n```"},
                ]
            )

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            proposal = self.provider.propose_nl_edit(
                "Move E-1 to Tuesday 08:30",
                self.timetable,
                self.dataset,
            )

        self.assertIsInstance(self.provider, AIProvider)
        self.assertEqual(len(captured_requests), 1)
        req = captured_requests[0]
        self.assertNotIn("?key=", req.full_url)
        self.assertNotIn("&key=", req.full_url)
        self.assertIn(GEMINI_MODEL_FALLBACK_CHAIN[0], req.full_url)
        self.assertEqual(self._get_header_ci(req, GEMINI_API_KEY_HEADER), self.dummy_key)

        body = json.loads(req.data.decode("utf-8"))
        gen_cfg = body.get("generationConfig", {})
        self.assertGreaterEqual(gen_cfg.get("maxOutputTokens", 0), GEMINI_MIN_MAX_OUTPUT_TOKENS)
        self.assertEqual(gen_cfg.get("responseMimeType"), "application/json")

        self.assertIsInstance(proposal, AIEditProposal)
        self.assertEqual(proposal.action, "move")
        self.assertEqual(proposal.entry_id, "E-1")
        self.assertEqual(proposal.target_slot_id, "TUE_0830")

    def test_four_model_fallback_across_404_429_503_and_timeout(self) -> None:
        self.assertEqual(len(GEMINI_MODEL_FALLBACK_CHAIN), 4)
        called_urls: list[str] = []
        valid_json = json.dumps(
            {
                "proposal_id": "P-FALLBACK-4",
                "action": "move",
                "entry_id": "E-1",
                "target_slot_id": "TUE_0830",
                "rationale": "Fallback 4th model succeeded",
            }
        )

        def fake_urlopen(req: Any, timeout: float | None = None) -> Any:
            called_urls.append(req.full_url)
            idx = len(called_urls)
            if idx == 1:
                raise _make_http_error(req.full_url, 404, '{"error": {"message": "Not found"}}')
            if idx == 2:
                raise _make_http_error(req.full_url, 429, '{"error": {"message": "Rate limit"}}')
            if idx == 3:
                raise _make_http_error(req.full_url, 503, '{"error": {"message": "Unavailable"}}')
            return _make_gemini_response([{"text": valid_json}])

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            proposal = self.provider.propose_nl_edit(
                "Move E-1 to Tuesday 08:30",
                self.timetable,
                self.dataset,
            )

        self.assertEqual(len(called_urls), 4)
        for model_name, url in zip(GEMINI_MODEL_FALLBACK_CHAIN, called_urls):
            self.assertIn(model_name, url)
            self.assertNotIn("?key=", url)
        self.assertEqual(proposal.target_slot_id, "TUE_0830")

    def test_timeout_triggers_model_fallback_and_exhaustion_sanitizes_key(self) -> None:
        called_urls: list[str] = []

        def fake_urlopen(req: Any, timeout: float | None = None) -> Any:
            called_urls.append(req.full_url)
            if len(called_urls) < 4:
                raise TimeoutError(f"Timed out with {self.dummy_key}")
            raise TimeoutError(f"All timed out with {self.dummy_key}")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(AIServiceError) as ctx:
                self.provider.propose_nl_edit(
                    "Move E-1 to Tuesday 08:30",
                    self.timetable,
                    self.dataset,
                )

        self.assertEqual(len(called_urls), 4)
        self.assertNotIn(self.dummy_key, str(ctx.exception))

    def test_fail_fast_on_400_api_key_invalid_401_403_single_call_and_sanitized(self) -> None:
        for status_code, err_body in (
            (
                400,
                (
                    '{"error":{"status":"INVALID_ARGUMENT",'
                    f'"message":"API_KEY_INVALID {self.dummy_key}"}}}}'
                ),
            ),
            (401, f'{{"error":{{"message":"Unauthorized key {self.dummy_key}"}}}}'),
            (403, f'{{"error":{{"message":"Forbidden key {self.dummy_key}"}}}}'),
        ):
            with self.subTest(status_code=status_code):
                calls = 0

                def fake_urlopen(req: Any, timeout: float | None = None) -> Any:
                    nonlocal calls
                    calls += 1
                    raise _make_http_error(req.full_url, status_code, err_body)

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    with self.assertRaises(AIServiceError) as ctx:
                        self.provider.propose_nl_edit(
                            "Move E-1 to Tuesday 08:30",
                            self.timetable,
                            self.dataset,
                        )
                self.assertEqual(calls, 1)
                self.assertNotIn(self.dummy_key, str(ctx.exception))

    def test_connection_check_success_and_sanitized_fail_fast(self) -> None:
        def ok_urlopen(req: Any, timeout: float | None = None) -> Any:
            self.assertEqual(self._get_header_ci(req, GEMINI_API_KEY_HEADER), self.dummy_key)
            self.assertNotIn("?key=", req.full_url)
            return _make_gemini_response(
                [
                    {"thought": True, "text": "checking"},
                    {"text": '{"status": "ok"}'},
                ]
            )

        with patch("urllib.request.urlopen", side_effect=ok_urlopen):
            ok, msg = self.provider.test_connection()
        self.assertTrue(ok)
        self.assertNotIn(self.dummy_key, msg)

        # Fail-fast 401 on test_connection() -> single call, sanitized message
        fail_calls = 0

        def fail_urlopen(req: Any, timeout: float | None = None) -> Any:
            nonlocal fail_calls
            fail_calls += 1
            raise _make_http_error(
                req.full_url,
                401,
                f'{{"error": {{"message": "Invalid {self.dummy_key}"}}}}',
            )

        with patch("urllib.request.urlopen", side_effect=fail_urlopen):
            ok, msg = self.provider.test_connection()
        self.assertFalse(ok)
        self.assertEqual(fail_calls, 1)
        self.assertNotIn(self.dummy_key, msg)


class TestLocalDeterministicAIProvider(unittest.TestCase):
    """Verify offline deterministic NL edits, generation, optimization, and dynamic data."""

    def setUp(self) -> None:
        self.dataset = _build_ai_dataset()
        self.timetable = _build_valid_ai_timetable()
        self.local = LocalDeterministicAIProvider()
        self.service = AITimetableService(
            provider=self.local,
            fallback_provider=self.local,
            offline=True,
        )

    def test_explicit_target_precedence_surfaces_conflict_for_validator(self) -> None:
        # E-2 is already in R-101 at WED_0830 -> explicit target must NOT silently dodge it.
        review = self.service.propose_nl_edit(
            "Move E-1 to Wednesday 08:30 in R-101",
            self.timetable,
            self.dataset,
        )
        self.assertFalse(review.is_valid)
        self.assertGreaterEqual(len(review.proposals), 1)
        proposal = review.proposals[0]
        self.assertEqual(proposal.entry_id, "E-1")
        self.assertEqual(proposal.target_slot_id, "WED_0830")
        self.assertEqual(proposal.target_room_id, "R-101")
        self.assertTrue(any(c.constraint_id == "C-02" for c in review.conflicts))

    def test_unspecified_dimension_picks_conflict_free_slot_preserving_room(self) -> None:
        review = self.service.propose_nl_edit(
            "Move E-1 to Tuesday morning",
            self.timetable,
            self.dataset,
        )
        self.assertTrue(review.is_valid, f"Unexpected conflicts: {review.conflicts}")
        self.assertGreaterEqual(len(review.proposals), 1)
        proposal = review.proposals[0]
        self.assertEqual(proposal.entry_id, "E-1")
        self.assertIsNotNone(proposal.target_slot_id)
        if proposal.target_slot_id is not None:
            chosen_slot = self.dataset.time_slots[proposal.target_slot_id]
            self.assertEqual(chosen_slot.day, "Tuesday")
            self.assertLess(chosen_slot.end_minutes, 12 * 60 + 1)
        # Room was unspecified, so E-1 remains in R-201 (or valid non-conflicting room)
        moved_entry = review.proposed_timetable.get_entry("E-1")
        self.assertIsNotNone(moved_entry)
        if moved_entry is not None:
            self.assertEqual(moved_entry.room_id, "R-201")

    def test_empty_blank_and_unparseable_prompts_marked_invalid(self) -> None:
        for bad_prompt in ("", "   ", "lorem ipsum banana quantum waffle 99999"):
            with self.subTest(prompt=bad_prompt):
                review = self.service.propose_nl_edit(
                    bad_prompt,
                    self.timetable,
                    self.dataset,
                )
                self.assertFalse(review.is_valid)
                self.assertEqual(review.proposed_timetable.status, TimetableStatus.INVALID)

    def test_empty_or_unparseable_prompt_on_approved_timetable_preserves_caller(self) -> None:
        approved_tt = _build_valid_ai_timetable()
        approved_tt.status = TimetableStatus.APPROVED
        snap_before = approved_tt.to_dict()
        offline_service = AITimetableService(offline=True)

        for bad_prompt in ("", "   ", "unparseable gibberish prompt xyz"):
            with self.subTest(prompt=bad_prompt):
                review = offline_service.propose_nl_edit(
                    bad_prompt,
                    approved_tt,
                    self.dataset,
                )
                self.assertFalse(review.is_valid)
                self.assertEqual(review.proposed_timetable.status, TimetableStatus.INVALID)
                self.assertEqual(approved_tt.status, TimetableStatus.APPROVED)
                self.assertEqual(approved_tt.to_dict(), snap_before)

    def test_propose_generated_timetable_and_optimizations(self) -> None:
        gen_review = self.service.propose_generated_timetable(
            self.dataset,
            preferences="morning avoid friday",
        )
        self.assertEqual(gen_review.mode, "generate")
        self.assertTrue(gen_review.is_valid)
        self.assertEqual(len(gen_review.conflicts), 0)
        self.assertNotEqual(gen_review.proposed_timetable.status, TimetableStatus.APPROVED)

        # Create a suboptimal valid timetable with a large student gap on Monday + Jummah
        suboptimal_tt = Timetable(
            "TT-SUBOPT",
            entries=[
                TimetableEntry("E-1", "CSE-301", "I-1", "R-201", "SEC-A", "MON_0830"),
                TimetableEntry("E-4", "CSE-301", "I-1", "R-201", "SEC-A", "FRI_1230"),
                TimetableEntry("E-2", "CSC-201", "I-2", "R-101", "SEC-B", "MON_1130"),
                TimetableEntry("E-3", "CSE-301L", "I-2", "CL-I", "SEC-A", "THU_LAB_1330"),
            ],
        )
        opt_review = self.service.propose_optimizations(
            suboptimal_tt,
            self.dataset,
            goal="minimize_gaps",
        )
        self.assertEqual(opt_review.mode, "optimize")
        self.assertTrue(opt_review.is_valid)
        self.assertIsInstance(opt_review.before_metrics, SoftMetrics)
        self.assertIsInstance(opt_review.after_metrics, SoftMetrics)
        if opt_review.before_metrics is not None and opt_review.after_metrics is not None:
            self.assertGreaterEqual(
                opt_review.after_metrics.total_score,
                opt_review.before_metrics.total_score,
            )

    def test_dynamic_elective_and_new_faculty_prompt_handling(self) -> None:
        # Dynamically add brand-new elective & faculty at runtime (not in any seed)
        self.dataset.add_instructor(
            Instructor(
                "I-ZARA",
                "Dr. Zara Malik",
                available_slot_ids=["MON_0830", "TUE_0830", "THU_0830"],
                initials="ZM",
            )
        )
        self.dataset.add_course(
            Course(
                "CS-499",
                "Quantum Software Engineering",
                instructor_id="I-ZARA",
                section_id="SEC-B",
                weekly_sessions=1,
                requires_lab=False,
            )
        )
        tt = self.timetable.clone()
        tt.entries.append(
            TimetableEntry("E-ELEC", "CS-499", "I-ZARA", "R-201", "SEC-B", "THU_0830")
        )

        review = self.service.propose_nl_edit(
            "Move CS-499 to Tuesday 08:30",
            tt,
            self.dataset,
        )
        self.assertTrue(review.is_valid, f"Unexpected conflicts: {review.conflicts}")
        moved = review.proposed_timetable.get_entry("E-ELEC")
        self.assertIsNotNone(moved)
        if moved is not None:
            self.assertEqual(moved.slot_id, "TUE_0830")

    def test_from_source_slot_to_target_honors_target_clause(self) -> None:
        # Case 1: explicit destination slot ID after "to" must not be shadowed by source slot.
        review_slot = self.service.propose_nl_edit(
            "Move CSE-301 from MON_0830 to TUE_0830",
            self.timetable,
            self.dataset,
        )
        self.assertTrue(
            review_slot.is_valid, f"Unexpected conflicts: {review_slot.conflicts}"
        )
        self.assertEqual(len(review_slot.proposals), 1)
        self.assertEqual(review_slot.proposals[0].target_slot_id, "TUE_0830")
        moved_slot = review_slot.proposed_timetable.get_entry("E-1")
        self.assertIsNotNone(moved_slot)
        if moved_slot is not None:
            self.assertEqual(moved_slot.slot_id, "TUE_0830")

        # Case 2: day/window phrase after "to" must not fall back to source slot in cleaned.
        review_window = self.service.propose_nl_edit(
            "Move CSE-301 from MON_0830 to Wednesday morning",
            self.timetable,
            self.dataset,
        )
        self.assertTrue(
            review_window.is_valid, f"Unexpected conflicts: {review_window.conflicts}"
        )
        self.assertEqual(len(review_window.proposals), 1)
        self.assertEqual(review_window.proposals[0].target_slot_id, "WED_0830")
        moved_window = review_window.proposed_timetable.get_entry("E-1")
        self.assertIsNotNone(moved_window)
        if moved_window is not None:
            self.assertEqual(moved_window.slot_id, "WED_0830")


class TestAITimetableServiceGatesAndFallback(unittest.TestCase):
    """Verify 3-gate ``apply_reviewed_proposal`` and Gemini -> Local fallback."""

    def setUp(self) -> None:
        self.dataset = _build_ai_dataset()
        self.base_tt = _build_valid_ai_timetable()
        self.local = LocalDeterministicAIProvider()

    def test_three_gate_apply_reviewed_proposal_and_undoable_commit(self) -> None:
        svc = SchedulerService(self.dataset, self.base_tt.clone())
        svc.approve_timetable()
        obs = _CountingObserver()
        svc.add_observer(obs)

        ai_svc = AITimetableService(
            provider=self.local,
            fallback_provider=self.local,
            offline=True,
        )
        snap_before = svc.timetable.to_dict()

        # Propose valid edit (must NOT mutate svc.timetable)
        valid_review = ai_svc.propose_nl_edit(
            "Move E-1 to Tuesday 08:30",
            svc.timetable,
            self.dataset,
        )
        self.assertTrue(valid_review.is_valid)
        self.assertEqual(svc.timetable.to_dict(), snap_before)

        # Gate 1: Rejects user_confirmed=False
        with self.assertRaises(ValidationError):
            ai_svc.apply_reviewed_proposal(valid_review, svc, user_confirmed=False)
        self.assertEqual(svc.timetable.to_dict(), snap_before)
        self.assertEqual(svc.timetable.status, TimetableStatus.APPROVED)
        self.assertEqual(obs.events, [])

        # Gate 2: Rejects is_valid=False even with user_confirmed=True
        invalid_review = ai_svc.propose_nl_edit(
            "Move E-1 to Wednesday 08:30 in R-101",
            svc.timetable,
            self.dataset,
        )
        self.assertFalse(invalid_review.is_valid)
        with self.assertRaises(ValidationError):
            ai_svc.apply_reviewed_proposal(invalid_review, svc, user_confirmed=True)
        self.assertEqual(svc.timetable.to_dict(), snap_before)
        self.assertEqual(obs.events, [])

        # Gate 3: Stale review invalidated by concurrent edit before apply
        stale_review = ai_svc.propose_nl_edit(
            "Move E-1 to Tuesday 08:30",
            svc.timetable,
            self.dataset,
        )
        self.assertTrue(stale_review.is_valid)
        # Concurrent edit occupies R-201 at TUE_0830 with E-2
        svc.edit_entry("E-2", new_slot_id="TUE_0830", new_room_id="R-201")
        snap_after_concurrent = svc.timetable.to_dict()
        obs_count_before_stale = len(obs.events)

        with self.assertRaises(ValidationError):
            ai_svc.apply_reviewed_proposal(stale_review, svc, user_confirmed=True)
        self.assertEqual(svc.timetable.to_dict(), snap_after_concurrent)
        self.assertEqual(len(obs.events), obs_count_before_stale)

        # Undo concurrent edit so TUE_0830 is free again, then commit valid_review
        self.assertTrue(svc.undo())
        committed = ai_svc.apply_reviewed_proposal(valid_review, svc, user_confirmed=True)
        committed_e1 = committed.get_entry("E-1")
        self.assertIsNotNone(committed_e1)
        if committed_e1 is not None:
            self.assertEqual(committed_e1.slot_id, "TUE_0830")
        self.assertTrue(svc.undo_redo.can_undo)

        # Undo/redo through SchedulerService works seamlessly
        self.assertTrue(svc.undo())
        reverted_e1 = svc.timetable.get_entry("E-1")
        self.assertIsNotNone(reverted_e1)
        if reverted_e1 is not None:
            self.assertEqual(reverted_e1.slot_id, "MON_0830")
        self.assertTrue(svc.redo())
        redone_e1 = svc.timetable.get_entry("E-1")
        self.assertIsNotNone(redone_e1)
        if redone_e1 is not None:
            self.assertEqual(redone_e1.slot_id, "TUE_0830")

    def test_apply_generated_and_optimized_reviews_are_undoable(self) -> None:
        svc = SchedulerService(self.dataset, self.base_tt.clone())
        ai_svc = AITimetableService(
            provider=self.local,
            fallback_provider=self.local,
            offline=True,
        )

        gen_review = ai_svc.propose_generated_timetable(self.dataset, preferences="morning")
        self.assertTrue(gen_review.is_valid)
        svc_tt = ai_svc.apply_reviewed_proposal(gen_review, svc, user_confirmed=True)
        self.assertGreaterEqual(len(svc_tt.entries), 3)
        self.assertTrue(svc.undo())
        self.assertEqual(svc.timetable.timetable_id, self.base_tt.timetable_id)

    def test_gemini_to_local_fallback_enabled_vs_disabled(self) -> None:
        dummy_key = _runtime_dummy_key("FALLBACK_CHECK")
        gemini = GeminiAIProvider(api_key=dummy_key)

        def always_fail(req: Any, timeout: float | None = None) -> Any:
            raise _make_http_error(
                req.full_url,
                429,
                f'{{"error": {{"message": "Quota exceeded for {dummy_key}"}}}}',
            )

        # 1. allow_local_fallback=True -> seamlessly uses local provider
        svc_with_fallback = AITimetableService(
            provider=gemini,
            fallback_provider=self.local,
            offline=False,
            allow_local_fallback=True,
        )
        with patch("urllib.request.urlopen", side_effect=always_fail):
            review = svc_with_fallback.propose_nl_edit(
                "Move E-1 to Tuesday morning",
                self.base_tt,
                self.dataset,
            )
        self.assertIsInstance(review, AIReviewResult)
        self.assertTrue(review.used_fallback)
        self.assertTrue(review.is_valid)
        self.assertNotIn(dummy_key, review.summary)

        # 2. allow_local_fallback=False -> raises sanitized AIServiceError
        svc_no_fallback = AITimetableService(
            provider=gemini,
            fallback_provider=self.local,
            offline=False,
            allow_local_fallback=False,
        )
        with patch("urllib.request.urlopen", side_effect=always_fail):
            with self.assertRaises(AIServiceError) as ctx:
                svc_no_fallback.propose_nl_edit(
                    "Move E-1 to Tuesday morning",
                    self.base_tt,
                    self.dataset,
                )
        self.assertNotIn(dummy_key, str(ctx.exception))

    def test_nl_replace_timetable_proposal_is_rejected_as_invalid(self) -> None:
        class _ReplaceProposalProvider(AIProvider):
            @property
            def name(self) -> str:
                return "stub_replace"

            def propose_nl_edit(
                self,
                prompt: str,
                timetable: Timetable,
                dataset: ScheduleDataset,
            ) -> AIEditProposal:
                return AIEditProposal(
                    proposal_id="P-BAD-REPLACE",
                    action="replace_timetable",
                    rationale="Unsupported full replace action in NL mode",
                    source="stub_replace",
                )

            def propose_generated_timetable(
                self,
                dataset: ScheduleDataset,
                preferences: str = "",
            ) -> Timetable:
                raise NotImplementedError

            def propose_optimizations(
                self,
                timetable: Timetable,
                dataset: ScheduleDataset,
                goal: str = "minimize_gaps",
            ) -> list[AIEditProposal]:
                raise NotImplementedError

            def test_connection(self) -> tuple[bool, str]:
                return (True, "ok")

        ai_svc = AITimetableService(
            provider=_ReplaceProposalProvider(),
            fallback_provider=self.local,
            offline=False,
            allow_local_fallback=False,
        )
        review = ai_svc.propose_nl_edit(
            "Move E-1 to Tuesday 08:30",
            self.base_tt,
            self.dataset,
        )
        self.assertFalse(review.is_valid)
        self.assertEqual(review.proposed_timetable.status, TimetableStatus.INVALID)
        self.assertTrue(any(c.constraint_id == "C-AI-PARSE" for c in review.conflicts))

    def test_tampered_review_with_invalid_timetable_status_rejected_at_gate2(
        self,
    ) -> None:
        svc = SchedulerService(self.dataset, self.base_tt.clone())
        svc.approve_timetable()
        snap_before = svc.timetable.to_dict()
        ai_svc = AITimetableService(
            provider=self.local,
            fallback_provider=self.local,
            offline=True,
        )

        invalid_status_tt = self.base_tt.clone()
        invalid_status_tt.status = TimetableStatus.INVALID
        tampered_review = AIReviewResult(
            is_valid=True,
            mode="nl",
            proposals=(
                AIEditProposal(
                    proposal_id="P-TAMPER",
                    action="move",
                    entry_id="E-1",
                    target_slot_id="TUE_0830",
                    rationale="Tampered review",
                    source="local",
                ),
            ),
            proposed_timetable=invalid_status_tt,
            conflicts=(),
            warnings=(),
            before_metrics=None,
            after_metrics=None,
            summary="Tampered",
            source="local",
            used_fallback=False,
        )
        with self.assertRaises(ValidationError):
            ai_svc.apply_reviewed_proposal(tampered_review, svc, user_confirmed=True)
        self.assertEqual(svc.timetable.to_dict(), snap_before)
        self.assertEqual(svc.timetable.status, TimetableStatus.APPROVED)


if __name__ == "__main__":
    unittest.main()
