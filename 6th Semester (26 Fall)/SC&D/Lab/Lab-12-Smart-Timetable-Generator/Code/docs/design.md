# Software Design Document — UIT University Smart University Timetable Generator

**Course**: CSE-301 Software Construction & Development (Fall 2026 — Lab 12)  
**Architecture Style**: Closed Layered Architecture + Facade + Strategy + Command + Observer + Pipe-and-Filter  

---

## 1. Closed Layered Architecture

The system enforces a strict **Closed Layered Architecture** verified statically via AST checks:

```
┌─────────────────────────────────────────────────────────────────────────┐
│ Presentation Layer: src/ui/ (PySide6), src/main.py, src/cli.py          │
│  • Desktop GUI (MainWindow, TimetableGrid, CRUD Views, AI Panel,        │
│    EditEntryDialog, SettingsDialog, CalendarAndFacilitiesDialog,        │
│    QThreadPool Workers)                                                 │
│  • Headless CLI (validate, generate, edit, export, import-pdf,          │
│    ai-propose, crud; --json output; deterministic exit codes 0/1/2/3)   │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ delegates via Facade / Services
┌────────────────────────────────────▼────────────────────────────────────┐
│ Application & Intelligence Layer: src/core/, src/services/, src/ai/     │
│  • src/core/: SchedulerService (Facade), ConstraintValidator (Rules),   │
│    CSPBacktrackingStrategy, GreedyHeuristicStrategy,                    │
│    SimulatedAnnealingOptimizer, Undo/Redo Commands, TimetableObserver   │
│  • src/services/: JSONTimetableRepository (atomic os.replace),          │
│    SQLiteTimetableRepository, CSVExporter, PDFExporter,                 │
│    EduSmartzPDFAdapter (Pipe-and-Filter PDF parser)                     │
│  • src/ai/: AITimetableService (3-gate validator), GeminiAIProvider,    │
│    LocalDeterministicAIProvider, SecretManager                          │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ operates exclusively on Models & ADTs
┌────────────────────────────────────▼────────────────────────────────────┐
│ Domain & ADT Layer: src/models/                                         │
│  • entities.py: Frozen value objects (TimeSlot, Conflict, SoftMetrics,  │
│    AIEditProposal) + validated entities (Course, Instructor, Classroom, │
│    StudentSection, TimetableEntry, Timetable, SchedulePolicy,           │
│    ScheduleDataset)                                                     │
│  • adts.py: SparseOccupancyMatrix, TimetableCommand, TimetableUndoRedo  │
│  • errors.py: TimetableError hierarchy + @safe_operation decorator      │
│  • config.py: UIT institutional constants, palettes, presets, schema    │
└─────────────────────────────────────────────────────────────────────────┘
```

### Layer Isolation Invariants
- `src/models/`, `src/core/`, `src/services/`, and `src/ai/` contain **zero** imports from `PySide6`, `PyQt6`, `PyQt5`, `tkinter`, `customtkinter`, or `wx`.
- `src/models/` has zero dependencies on upper layers (`core`, `services`, `ai`, `ui`).
- `src/` contains zero `eval()`, `exec()`, `subprocess.*(..., shell=True)`, or `assert` statements (safe under `python3 -O`).

---

## 2. Domain Model & Formal Abstract Data Types (ADTs)

### 2.1 Immutable Value Objects & Entities (`src/models/entities.py`)
- **Value Objects (`@dataclass(frozen=True)`)**:
  - `TimeSlot`: 24-hour `"HH:MM"` representation (`start_minutes < end_minutes`), `duration_minutes`, `day_index`, and exact interval overlap check `overlaps(other)`.
  - `Conflict`: Structured diagnostic with `constraint_id` (`C-01`..`C-06`, `C-REF`, `C-DUP`, `C-W-PLACEHOLDER`), `message`, `entry_ids`, `severity` (`ERROR` | `WARNING`), and key-value `details`.
  - `AIEditProposal`: Immutable structured edit (`action` in `{"move", "reassign_room", "reassign_instructor", "add", "remove", "replace_timetable"}`).
  - `SoftMetrics`: Immutable quality vector (`total_score`, `student_gap_minutes`, `instructor_gap_minutes`, `jummah_violations`, `preference_matches`, `max_consecutive_hours`, `room_utilization_ratio`).
- **Mutable Domain Entities with Strict Type Guards**:
  - `StudentSection`, `Classroom`, `Instructor`, `Course`, `TimetableEntry`, `Timetable`, `SchedulePolicy`, and `ScheduleDataset`.
  - Guards reject `bool` disguised as `int`, `NaN`/`Inf` floats, empty required strings, broken `str` subclasses, and invalid enum values with explicit `TypeError`/`ValueError`.
  - `Timetable.clone()` and `ScheduleDataset.clone()` perform cycle-safe deep copying so failed mutations never corrupt live state.

### 2.2 Formal ADTs (`src/models/adts.py`)
1. **`SparseOccupancyMatrix`**:
   - Stores only non-empty `(resource_key, slot_id) -> list[TimetableEntry]` cells (Creator/Mutator/Observer/Producer operations: `set`, `clear`, `get`, `non_zero_count`, `density`, `transpose`, `copy`, `from_timetable`, `has_conflict`).
   - Resource keys are scoped by `room:`, `instructor:`, and `section:` prefixes. Rejects `bool` indices (`TypeError`) and negative/out-of-bounds indices (`IndexError`).
2. **`TimetableUndoRedo`**:
   - Dual-stack history manager (`_undo_stack`, `_redo_stack`) operating over `TimetableCommand` (`execute()`, `undo()`, `description`).
   - Clears `_redo_stack` on new command execution; preserves stack integrity if a command raises during execution.

---

## 3. Core Scheduling & Validation Engine (`src/core/`)

### 3.1 Pluggable Constraint Validation (`src/core/validator.py`)
- `ConstraintValidator` composes `ConstraintRule` ABC instances (`DuplicateEntryRule`, `ReferentialIntegrityRule`, `InstructorOverlapRule`, `RoomOverlapRule`, `SectionOverlapRule`, `InstructorAvailabilityRule`, `RoomCapacityRule`, `RoomTypeRule`).
- Evaluates all rules without short-circuiting so coordinators see every conflict at once.
- `score_soft_constraints(timetable, dataset) -> SoftMetrics` computes schedule quality using pure functional transformations (`map`, `filter`, `reduce`) without mutating the timetable.

### 3.2 Scheduling Strategies (`src/core/scheduler.py`)
- **`SchedulingStrategy(ABC)`**: Unified interface `generate(dataset, seed=None) -> GenerationResult`.
- **`CSPBacktrackingStrategy`**:
  - Expands each `Course` into `weekly_sessions` session variables.
  - Pre-filters candidate `(slot, room)` domains against availability (`C-04`), room capacity (`C-05`), room type (`C-06`), and lab/lecture duration compatibility.
  - Applies **MRV (Minimum Remaining Values) + Degree heuristic + Forward Checking** with deterministic seeded tie-breaking (`_DeterministicRNG`) and soft-preference ordering (day spread across same-course sessions, Friday Jummah avoidance).
  - Returns `GenerationResult(success=False, status=TimetableStatus.INVALID, unscheduled_course_ids=..., diagnostics=...)` when constraints make a dataset unsolvable.
- **`GreedyHeuristicStrategy`**: Fast MRV-ordered greedy assignment without backtracking, respecting all hard constraints.
- **`SimulatedAnnealingOptimizer`**: Wraps `CSPBacktrackingStrategy` (as `csp_opt` / `sa`) and exposes `optimize(timetable, dataset, max_iterations=500, seed=None)` to explore valid single-entry slot/room moves verified via `ConstraintValidator.validate_candidate_entry`, monotonically keeping the best-seen valid schedule.

### 3.3 Facade, Commands & Observer (`src/core/service.py`)
- `SchedulerService` coordinates `dataset`, `timetable`, `validator`, `undo_redo`, and `observers` (`TimetableObserver`).
- Every mutating operation (`edit_entry`, `add_entry`, `remove_entry`, `generate`) validates on `timetable.clone()` before pushing `EditEntryCommand`, `AddEntryCommand`, `RemoveEntryCommand`, or `ReplaceTimetableCommand` onto `TimetableUndoRedo`.
- `approve_timetable()` strictly enforces `ConstraintValidator.is_valid(...)` before transitioning `status` to `TimetableStatus.APPROVED`.

---

## 4. Data Persistence, Export & PDF Ingestion (`src/services/`)

### 4.1 Persistence (`src/services/persistence.py`)
- **`JSONTimetableRepository`**:
  - Serializes `{"schema_version": "1.0", "dataset": ..., "timetable": ...}`.
  - Writes to a temporary file in the target directory, calls `flush()` + `os.fsync()`, and commits atomically via `os.replace(tmp, target)` (with `save_checkpoint`/`load_checkpoint` recovery helpers).
  - Rejects saving a conflicted timetable with `status == TimetableStatus.APPROVED` by raising `ValidationError` before touching disk.
- **`SQLiteTimetableRepository`**:
  - Normalized relational tables (`metadata`, `sections`, `classrooms`, `instructors`, `time_slots`, `courses`, `timetable_entries`) updated inside a single transaction, enforcing the same `APPROVED` validation guard.

### 4.2 Exporters (`src/services/exporters.py`)
- **`CSVExporter`**: Supports chronological `mode="grid"` (`WEEKDAYS_ORDER` columns, `"Free"` empty cells) and `mode="flat"` row exports, with optional `section_id` filtering.
- **`PDFExporter`**: Generates UIT-branded landscape ReportLab PDFs with header banner, XML-escaped `Paragraph` timetable grid, `"Free"` empty slots, and a bottom course/instructor legend table.

### 4.3 Pipe-and-Filter PDF Importer (`src/services/pdf_importer.py`)
- `EduSmartzPDFAdapter` parses real UIT `eDU SMARTZ` PDFs via a multi-stage pipeline (Page Extraction → Section/Continuation Legend Parsing → Grid Cell Tokenization → Normalization & Disambiguation → Domain Assembly & Conflict Audit) handling all 9 real-world edge cases:
  1. 12-hour AM/PM slot disambiguation (`01:30`–`06:25` mapped to `13:30`–`18:25`).
  2. Multi-page continuation legends.
  3. Graceful skipping of `'Records Not Found'` pages.
  4. All 8 course-code formats & nested/stray parentheses.
  5. Dual Theory + Practical identical course codes and cross-section disambiguation.
  6. Blank visiting-faculty legends and placeholder faculty (`DT`, `TBC*`, numeric IDs).
  7. Case/whitespace normalization and chronological weekday re-ordering.
  8. Room aliases (`-B`, `-C`, `-D`, `(B)`) and generic term regex `(?:Fall|Spring|Summer)\s+\d{4}-` for future semesters.
  9. Post-import `ConstraintValidator` audit populating `conflicts` and `warnings`.

---

## 5. Desktop GUI & CLI (`src/ui/`, `src/main.py`, `src/cli.py`)

- **GUI (`PySide6-Essentials`)**: `MainWindow` hosts `nav_tabs`, chronological `QTableWidget` (`timetable_table`) using `setSpan()` for 3-hour lab blocks, drag-and-drop / click-to-edit dialogs (`EditEntryDialog`), live-refreshing CRUD tabs (`crud_views.py`), UIT Light/Dark QSS themes (`theme.py`, embedded SVG crest in `assets.py`), `QThreadPool` workers (`workers.py`) with safe teardown in `closeEvent`, AI review panel (`ai_panel.py`), masked API key & policy settings (`settings_dialog.py`), and UIT Fall 2026 Academic Calendar & Facilities reference (`CalendarAndFacilitiesDialog` in `calendar_dialog.py`).
- **Headless CLI (`src/cli.py`)**: Exposes `validate`, `generate`, `edit`, `export`, `import-pdf`, `ai-propose`, and `crud` with `--json` output and deterministic exit codes (`0` success, `1` error, `2` validation/confirmation rejection, `3` storage/IO/PDF error).

---

## 6. Risk Register

| ID | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| **R-01** | AI hallucinates overlapping slots, wrong room capacity, or non-existent IDs | High | High | 3-gate deterministic `ConstraintValidator` preview + explicit user confirmation + pre-commit re-validation (`apply_reviewed_proposal`). |
| **R-02** | Partial interval overlap missed between 55-min lectures and 175-min 3-hr labs | Medium | High | Exact minute-level overlap predicate `(A.start < B.end) and (B.start < A.end)` enforced in both `TimeSlot.overlaps` and `ConstraintValidator`. |
| **R-03** | Crash during JSON save corrupts approved timetable | Low | High | Temp-file + `flush()` + `os.fsync()` + atomic `os.replace()` write pattern. |
| **R-04** | API key leakage in URLs, logs, tracebacks, or Git | Medium | High | Header-only `"x-goog-api-key"` auth, `SecretManager.redact_secrets()` on all errors/diagnostics, `.gitignore` + `bandit` + regex scans. |
| **R-05** | External Gemini API unavailable, rate-limited, or missing key | High | Medium | 4-model fallback chain (`gemini-flash-lite-latest` → `gemini-3-flash-preview`), fail-fast on 400/401/403, and seamless fallback to offline `LocalDeterministicAIProvider`. |
| **R-06** | Future-semester PDF quirks or hardcoded Fall 2026 assumptions break import/CRUD | Medium | Medium | Generic term regex, dynamic UI/filter refreshes on CRUD events, and unknown-room/faculty safe defaults. |
| **R-07** | GUI freezes or crashes on rapid window close during background tasks | Medium | Medium | `QThreadPool`/`QRunnable` offloads heavy work; `MainWindow.closeEvent` cancels/drains workers and guards Qt callbacks. |
