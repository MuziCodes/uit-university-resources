# Software Requirements Specification — UIT University Smart University Timetable Generator

**Course**: CSE-301 Software Construction & Development (Fall 2026 — Lab 12)  
**Institution**: UIT University, Department of Computer Science (Karachi)  
**Document Version**: 1.0  

---

## 1. Problem Statement & Purpose

Universities prepare weekly academic timetables across dozens of courses, instructors, classrooms, laboratories, and student sections. Manual spreadsheet or portal-assisted scheduling is error-prone and frequently produces double-booked instructors, overlapping room allocations, section clashes, capacity overflows, or mismatched laboratory assignments. Additionally, existing university exports (such as `eDU SMARTZ` PDFs) display weekdays alphabetically (`Friday, Monday, Saturday, ...`) and lack automated constraint auditing or safe interactive editing.

The **Smart University Timetable Generator** solves this by providing:
1. Structured, strongly validated management of courses, instructors, classrooms, student sections, and configurable time slots.
2. Deterministic, automated conflict-free timetable generation using Constraint Satisfaction (CSP Backtracking with MRV + Forward Checking), Greedy Heuristic, and Simulated Annealing soft-constraint optimization.
3. Interactive desktop GUI (`PySide6-Essentials`) and scriptable headless CLI (`src.cli`) editing with pre-commit clone validation and multi-step Undo/Redo.
4. Atomic JSON & transactional SQLite persistence, CSV/PDF export, and real UIT `eDU SMARTZ` PDF ingestion.
5. A guarded AI assistant supporting Natural-Language edits, AI-assisted generation, and optimization — strictly governed by deterministic validation and explicit user confirmation.

---

## 2. Stakeholders & System Actors

| Actor / Stakeholder | Role & Responsibilities | Primary Interactions |
|---|---|---|
| **Academic Coordinator / Timetable Officer** | Primary operator who configures campus data, generates schedules, resolves conflicts, approves final timetables, and publishes exports. | Manage courses/rooms/faculty/sections/slots; run CSP/SA generation; edit entries; approve; save/export CSV & PDF; import `eDU SMARTZ` PDFs. |
| **Department Chair / Head of CS** | Governance stakeholder reviewing workload balance, lab utilization, Friday Jummah compliance, and academic calendar alignment. | Inspect section/faculty views, conflict reports, soft-constraint metrics, and approved PDFs. |
| **Faculty / Instructors** | Provide slot availability and scheduling preferences; receive conflict-free teaching schedules. | Availability & preference profiles (`available_slot_ids`, `preferred_slot_ids`), instructor-filtered views. |
| **Students / Student Sections** | Consume clash-free weekly timetables with minimal idle gaps and properly sized rooms/labs. | Section-filtered grid views and exported CSV/PDF timetables. |
| **AI Service Provider (External / Local)** | Advisory intelligence (`GeminiAIProvider` REST API or offline `LocalDeterministicAIProvider`) proposing structured edits/schedules. | Receives sanitized schedule context + user prompt; returns structured proposals (never commits directly). |

---

## 3. Functional Requirements (FR-01 – FR-11)

| ID | Requirement | Detailed Specification |
|---|---|---|
| **FR-01** | **Manage Courses** | Full CRUD (`add`, `view`, `update`, `remove`) for `Course` records (`course_id`, `title`, `theory_credits`, `lab_credits`, `weekly_sessions`, `session_duration_minutes`, `instructor_id`, `section_id`, `requires_lab`). Rejects duplicate IDs, non-positive session counts, `bool`-as-`int` spoofing, and invalid entity references. Supports dynamic elective additions/swaps without restart. |
| **FR-02** | **Manage Instructors** | Full CRUD for `Instructor` records (`instructor_id`, `name`, `initials`, `department`, `available_slot_ids`, `preferred_slot_ids`, `is_placeholder`). Provides an interactive availability matrix in GUI and slot-ID updates in CLI. Supports onboarding new permanent/visiting faculty and reassigning courses dynamically. |
| **FR-03** | **Manage Classrooms** | Full CRUD for `Classroom` records (`room_id`, `name`, `capacity`, `room_type` in `{LECTURE, COMPUTER_LAB, HARDWARE_LAB, AUDITORIUM}`, `building`). Pre-grounded defaults support UIT City Campus facilities (`CL-I=72`, `CL-II=50`, `CL-III=57`, `CL-IV=50`, `CL-V=30`, `CL-VI=48`, `CL-VII=40`, `CL-LIB=37`, `FYP LAB=12`, `AUDI=200`) while allowing arbitrary new rooms. |
| **FR-04** | **Define Scheduling Slots & Policy** | Configurable `working_days` (default `Monday`–`Friday`; supports `Saturday`/`Sunday`) and `TimeSlot` intervals (`slot_id`, `day`, 24-hour `"HH:MM"` `start_time` < `end_time`, `is_lab_slot`). Supports both Lab 12 baseline 60-min slots and UIT 55-min lecture + overlapping 175-min (3-hr) lab blocks, `SchedulePolicy` toggles (`strict_lecture_room_separation`, `avoid_friday_jummah` `12:30–14:25`, `treat_placeholder_faculty_as_warning`, `TermType` `Fall`/`Spring`/`Summer`). |
| **FR-05** | **Generate Timetable** | Automatically generate a weekly schedule from dataset entities and policies using selectable strategies (`CSPBacktrackingStrategy`, `GreedyHeuristicStrategy`, `SimulatedAnnealingOptimizer`). Produces 100% conflict-free schedules on solvable inputs or returns `GenerationResult(success=False, status=INVALID)` with explicit `unscheduled_course_ids` and blocking-constraint diagnostics. |
| **FR-06** | **View & Filter Timetable** | Display a readable chronological weekly grid (`Monday` → `Saturday`/`Sunday`, never alphabetical) with native multi-row spanning for 3-hour labs, explicit `"Free"` labels for unoccupied slots, conflict highlighting, and interactive AND-filtered views by Section, Instructor, Room, or Day, showing course, instructor, classroom, section, day, and time. |
| **FR-07** | **Edit Timetable with Undo/Redo** | Allow manual modification of day/time slot, room, or instructor (via edit dialog, drag-and-drop, or CLI `edit`) and entry addition/removal. Validates proposed edits on a cloned timetable before committing; rejects invalid changes leaving the active/approved schedule untouched. Supports multi-step `TimetableUndoRedo`. |
| **FR-08** | **Validate Timetable** | Deterministic `ConstraintValidator` checking all hard constraints (`C-01`–`C-06`), `C-REF`, `C-DUP`, and `C-W-PLACEHOLDER` warnings in a single non-short-circuiting pass. Never marks an invalid timetable `APPROVED` and blocks saving conflicted schedules with `TimetableStatus.APPROVED`. |
| **FR-09** | **Save, Load & Export** | Persist datasets and timetables atomically to versioned JSON (`schema_version="1.0"`) and transactional SQLite (`JSONTimetableRepository`, `SQLiteTimetableRepository`). Export weekly grids or flat tables to CSV (`CSVExporter`) and UIT-branded landscape PDF (`PDFExporter`) with bottom course/faculty legend. |
| **FR-10** | **Manage Student Sections** | Full CRUD for `StudentSection` cohorts (`section_id`, `name`, `size`, `program`, `semester`, `batch`) to enforce room capacity (`C-05`) and section clash exclusivity (`C-03`). |
| **FR-11** | **AI Assistant & UIT PDF Import** | (a) `AITimetableService` supporting natural-language edit requests, preference-guided AI generation, and soft-constraint optimization via Gemini API or offline `LocalDeterministicAIProvider`, strictly gated by deterministic validation + explicit confirmation. (b) `EduSmartzPDFAdapter` importing real UIT `eDU SMARTZ` Fall/Spring/Summer PDFs across all 9 documented edge cases. |

---

## 4. Scheduling Constraints

### 4.1 Hard Constraints (Zero Tolerance — Must Hold for Valid / Approved Status)

| Code | Constraint | Formal Rule |
|---|---|---|
| **C-01** | **Instructor Overlap** | An instructor cannot teach two distinct entries in overlapping time slots. Exact 24-hour partial overlap rule: `(A.day == B.day) and (A.start_minutes < B.end_minutes) and (B.start_minutes < A.end_minutes)`. *(When `instructor.is_placeholder` is `True` and `policy.treat_placeholder_faculty_as_warning` is `True`, emits `C-W-PLACEHOLDER` `WARNING` instead of `C-01` `ERROR`.)* |
| **C-02** | **Classroom Overlap** | Two distinct entries cannot occupy the same `room_id` in overlapping time intervals. |
| **C-03** | **Student Section Overlap** | A student section (`section_id`) cannot attend two distinct entries in overlapping time intervals. |
| **C-04** | **Instructor Availability** | Every scheduled entry's `slot_id` must belong to `instructor.available_slot_ids` (an empty list denotes zero available slots). |
| **C-05** | **Room Capacity** | Assigned `classroom.capacity >= section.size` for every entry. |
| **C-06** | **Room Type Suitability** | A course with `requires_lab=True` must be assigned to a room where `classroom.room_type.is_lab` is `True` (`COMPUTER_LAB` or `HARDWARE_LAB`). When `policy.strict_lecture_room_separation` is `True`, lecture courses (`requires_lab=False`) are also disallowed from lab rooms. |
| **C-REF** | **Referential Integrity** | Every entry's `course_id`, `instructor_id`, `room_id`, `section_id`, and `slot_id` must exist in `ScheduleDataset`, and `slot.day` must be in `dataset.working_days`. |
| **C-DUP** | **Unique Entry IDs** | All `entry_id` values within a `Timetable` must be unique. |

### 4.2 Soft Constraints (`SoftMetrics`)

Soft constraints measure schedule quality without blocking validity:
- **Student & Instructor Idle Gaps**: Minimize positive idle gap minutes between consecutive classes on the same day (`student_gap_minutes`, `instructor_gap_minutes`).
- **Friday Jummah Window**: Avoid scheduling during `12:30–14:25` on `Friday` when `policy.avoid_friday_jummah=True` (`jummah_violations`).
- **Instructor Slot Preferences**: Reward matching `instructor.preferred_slot_ids` (`preference_matches`).
- **Consecutive Teaching/Study Load**: Track and limit `max_consecutive_hours` per day.
- **Room Utilization**: Compute `room_utilization_ratio` in `[0.0, 1.0]` across campus rooms and time slots.

---

## 5. Non-Functional Requirements (NFRs)

| Category | Requirement | Verification Target |
|---|---|---|
| **Performance** | Baseline and department datasets (>= 6 courses, 20+ slots) solve via CSP in < 2 seconds; full validation passes in < 50 ms; GUI remains responsive via `QThreadPool` background workers during CSP solving, PDF import/export, and AI calls. | Automated timing in unit/E2E tests & `QRunnable` async execution. |
| **Reliability & Atomicity** | JSON writes use temp-file + `flush()` + `os.fsync()` + `os.replace()` to prevent corruption on crash. Failed edits, unconfirmed AI proposals, and invalid saves leave active/approved data byte-identical. | `JSONTimetableRepository`, `SQLiteTimetableRepository`, `SchedulerService` clone-before-commit tests. |
| **Security & Secret Hygiene** | Zero hardcoded API keys, passwords, or query-string `?key=` credentials in source, tests, docs, or VCS. Gemini API authentication uses the `"x-goog-api-key"` HTTP header exclusively. Keys stored locally use `0o600` POSIX permissions; logs/errors run through `SecretManager.redact_secrets()`. Zero `eval()`, `exec()`, or `shell=True`. | `bandit`, AST checks, `SecretManager` & E2E secret-scan tests. |
| **Architecture & Testability** | Strict Closed Layered Architecture: `src/models/`, `src/core/`, `src/services/`, and `src/ai/` have zero GUI imports (`PySide6`, `PyQt*`, `tkinter`). All core logic runs headlessly under `unittest` and `python3 -O` (no `assert` statements in `src/`). | AST layer checks, `unittest` (`-O`), `flake8`, `mypy --strict`. |
| **Usability & Portability** | Native Windows 10/11 & Linux Qt 6 (`PySide6-Essentials`) desktop UI with Light/Dark UIT University branding, clear status badges (`DRAFT` / `APPROVED` / `INVALID`), actionable conflict messages, and 100% offline operation without internet or Gemini credentials. | `pytest-qt` (`offscreen` & `xcb`), Windows PyInstaller `.spec` + CI build. |

---

## 6. Domain Rules, Assumptions & Minimum Dataset

1. **100% Data-Driven Configuration**: No Fall 2026 course codes, faculty names, or room allowlists are hardcoded in application logic. Bundled `data/*.json` files serve purely as starter seeds; future terms (`Spring 2027`, etc.), swapped electives, and newly onboarded instructors work dynamically without code changes.
2. **Carnegie Credit & Summer Rules**: Regular semesters span 16 weeks (1 hr theory = 1 session, 1 credit lab = 3 contact hours); `TermType.SUMMER` doubles weekly session multipliers in course metadata helpers (`Course.effective_weekly_sessions`).
3. **Lab 12 §9 Minimum Dataset**: Starter `data/sample_data.json` exceeds the minimum requirement (>= 6 courses including >= 2 lab courses, >= 4 instructors, >= 4 rooms including computer labs, >= 2 student sections, Mon–Fri >= 4 slots/day) and `data/conflict_demo.json` demonstrates multi-constraint conflict detection.
