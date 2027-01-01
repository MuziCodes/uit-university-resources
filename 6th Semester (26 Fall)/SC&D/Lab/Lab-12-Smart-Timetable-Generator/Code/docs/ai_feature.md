# AI Enhancement Architecture — Guarded AI Timetable Assistant

**Course**: CSE-301 Software Construction & Development (Fall 2026 — Lab 12 §6 & §11)  
**Module**: `src/ai/` (`secrets_manager.py`, `providers.py`, `assistant.py`)  

---

## 1. Design Philosophy: AI Assists, Deterministic Logic Governs

Per Lab 12 Section 6 (*"Never trust an AI-generated timetable or edit without validating it against all applicable constraints. AI suggestions must be reviewable and must not silently overwrite an approved timetable."*), AI components in this application are **advisory only**. No AI provider can mutate `SchedulerService.timetable` directly or bypass `ConstraintValidator`.

### Clear Separation of Responsibilities

| Responsibility | Performed By | Mechanism |
|---|---|---|
| Natural-language intent parsing & schedule suggestions | **AI Layer (`AIProvider`)** | `GeminiAIProvider` (Google Gemini REST API) or offline `LocalDeterministicAIProvider` |
| Constraint verification (`C-01`–`C-06`, `C-REF`, `C-DUP`) | **Deterministic Core (`ConstraintValidator`)** | Exact interval overlap, availability, capacity, room-type, and referential checks |
| Soft-constraint quality evaluation | **Deterministic Core (`score_soft_constraints`)** | Functional `SoftMetrics` computation (idle gaps, Jummah window, preferences, utilization) |
| Proposal preview, diff & conflict reporting | **AI Service (`AITimetableService`)** | Clones active timetable, applies proposed edits to clone, validates, builds `AIReviewResult` |
| Schedule mutation & Undo/Redo history | **Core Facade (`SchedulerService`)** | Commits only after 3-gate approval via `TimetableUndoRedo` commands |

---

## 2. Dual-Provider Architecture (`src/ai/providers.py`)

`AIProvider(ABC)` defines a common interface (`propose_nl_edit`, `propose_generated_timetable`, `propose_optimizations`, `test_connection`) implemented by two interchangeable providers:

### 2.1 Live Cloud Provider: `GeminiAIProvider`
- **Endpoint**: `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`
- **Authentication**: Uses the `"x-goog-api-key"` HTTP request header exclusively — **never** `?key=` or `&key=` query parameters in URLs.
- **Model Fallback Chain** (`GEMINI_MODEL_FALLBACK_CHAIN`):
  1. `gemini-flash-lite-latest`
  2. `gemini-3.1-flash-lite`
  3. `gemini-3.5-flash-lite`
  4. `gemini-3-flash-preview`
- **Generation Config**: Requests `responseMimeType: "application/json"` with `maxOutputTokens >= 1024` (default `2048`) so internal reasoning tokens never truncate JSON output.
- **Response Parsing**: Iterates `candidates[0].content.parts`, explicitly skipping any part with `"thought": true`, and strips optional Markdown code fences before JSON decoding.
- **Resilient Error Policy**:
  - **Fail-Fast**: HTTP `400` (`API_KEY_INVALID` / invalid request), `401`, or `403` stops immediately without wasting retries across fallback models and raises a secret-redacted `AIServiceError`.
  - **Model Fallback Retry**: HTTP `404`, `429`, `503`, `TimeoutError`, `URLError`, or malformed/empty responses automatically retry the next model in the fallback chain.

### 2.2 Offline Provider: `LocalDeterministicAIProvider`
- **100% Offline & Zero Network Dependency**: Works without an internet connection or Gemini API key.
- **Natural-Language Parser**: Uses structured regex and entity matching against `dataset` courses, entries, weekdays, time-of-day phrases (`"morning"`, `"afternoon"`, explicit `"HH:MM"`), rooms, and instructors.
  - *Target Precedence*: Explicit targets in the prompt (e.g., `"Move E-1 to Wednesday 08:30 in R-101"`) are honored verbatim so `ConstraintValidator` surfaces real conflicts rather than silently rewriting user intent. Unspecified dimensions search conflict-free candidates.
  - Empty or unparseable prompts raise `AIServiceError`, producing `AIReviewResult(is_valid=False)`.
- **Preference-Guided Generation**: Wraps `CSPBacktrackingStrategy` with soft preference scoring (e.g., morning preference, avoiding Friday).
- **Optimization**: Wraps `SimulatedAnnealingOptimizer.optimize()` to return concrete, conflict-free `AIEditProposal` improvements with before/after `SoftMetrics`.

---

## 3. Mandatory 3-Gate AI Correctness & Confirmation Rule

`AITimetableService.apply_reviewed_proposal(review, service, user_confirmed)` enforces **three non-bypassable gates** before any edit reaches `service.timetable`:

1. **Gate 1 — Explicit User Confirmation**: If `user_confirmed` is `False` (or CLI `--apply` lacks `--confirm`, or GUI `btn_ai_reject` is clicked), raises `ValidationError` and leaves `service.timetable` untouched.
2. **Gate 2 — Review Validity**: If `not review.is_valid` or `review.conflicts` contains any `ERROR`, raises `ValidationError(conflicts=...)` and refuses commit (`btn_ai_confirm` stays disabled in GUI).
3. **Gate 3 — Fresh Pre-Commit Re-Validation**: Clones the *current* `service.timetable` and re-validates the proposed mutation right before execution. This catches stale reviews if the user edited the timetable manually between preview and confirmation.

Only when all three gates pass is the change committed via `SchedulerService` (`EditEntryCommand`, `AddEntryCommand`, `RemoveEntryCommand`, or `ReplaceTimetableCommand`), making every AI edit fully undoable with `Ctrl+Z` / `btn_undo`.

---

## 4. Credential Hygiene (`src/ai/secrets_manager.py`)

`SecretManager` resolves `GEMINI_API_KEY` in strict priority order:
1. Environment variable `GEMINI_API_KEY`
2. Local gitignored `.env` file (safe line-by-line parser, no `eval`)
3. OS user configuration file (`~/.config/uit-timetable-generator/secrets.json` on Linux; `%APPDATA%\UITTimetableGenerator\secrets.json` on Windows) written atomically with `0o700` directory and `0o600` file permissions.

All error messages, HTTP failures, and AI summaries pass through `SecretManager.redact_secrets()`, replacing any token patterns or caller-supplied secrets with `"[REDACTED]"`.

---

## 5. Prompt Examples & Failure Modes

### Example Prompts
- **Natural-Language Edit**:
  - `"Move CSE-301 lecture to Tuesday morning"` → Resolves entry for `CSE-301`, searches Tuesday slots before `12:00`, validates via `ConstraintValidator`, previews new slot + soft-score diff.
  - `"Reassign CSC-102L to CL-II"` → Proposes `reassign_room` to `CL-II`, validates `C-02` room overlap, `C-05` capacity (`50`), and `C-06` lab type (`COMPUTER_LAB`).
  - `"Move E-1 to Wednesday 08:30 in R-101"` → Proposes exact target; if `R-101` is occupied, reports `C-02` in `AIReviewResult` with `is_valid=False` and blocks apply.
- **AI-Assisted Generation**:
  - Preferences: `"morning preferred, avoid Friday afternoons"` → Generates full schedule via provider, validates all hard constraints, displays summary + `SoftMetrics` for confirmation.
- **AI Optimization**:
  - Goal: `"minimize_gaps"` → Runs `SimulatedAnnealingOptimizer` or Gemini optimization proposal, compares `before_metrics` vs. `after_metrics`, validates zero hard conflicts.

### Failure Modes & Mitigations

| Failure Mode | System Behavior |
|---|---|
| No API key configured / Offline mode | Automatically uses `LocalDeterministicAIProvider`; sets `source="local"` and `used_fallback=True` when falling back from primary. |
| Invalid API key (HTTP 400/401/403) | Fails fast without wasting retries, redacts key from message, raises `AIServiceError` (or falls back when `allow_local_fallback=True`). |
| Rate limit / transient 404/429/503/timeout | Rotates through `GEMINI_MODEL_FALLBACK_CHAIN`; falls back to `LocalDeterministicAIProvider` if all cloud models fail. |
| Prompt injection / malformed JSON from LLM | Strict JSON schema extraction + `AIEditProposal` field validation + `ConstraintValidator` rejects invalid/non-existent IDs before preview is marked valid. |
| Conflicted proposal or unconfirmed `--apply` | Blocked by 3-gate validator (`ValidationError`, CLI exit code `2`), preserving active and `APPROVED` timetables untouched. |
