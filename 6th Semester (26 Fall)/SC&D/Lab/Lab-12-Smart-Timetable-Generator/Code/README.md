# UIT University Smart University Timetable Generator (CSE-301 Lab 12)

A modular, data-driven university timetable generation, validation, and editing platform built for **UIT University — Department of Computer Science (CSE-301 Software Construction & Development, Fall 2026)**.

The application pairs a deterministic constraint-satisfaction scheduling engine with a native **PySide6 (Qt 6)** desktop GUI, a scriptable **headless CLI**, real **UIT `eDU SMARTZ` PDF ingestion**, atomic JSON/SQLite persistence, CSV/PDF export, and a **3-gate guarded AI assistant** (supporting both Google Gemini REST API and 100% offline deterministic execution).

---

## Key Features

- **100% Data-Driven Entity & Policy Management (`FR-01`–`FR-04`, `FR-10`)**: Full CRUD for Courses, Instructors (availability & preference matrices), Classrooms (`LECTURE`, `COMPUTER_LAB`, `HARDWARE_LAB`, `AUDITORIUM`), Student Sections, Working Days (Mon–Fri / Mon–Sat / Sun), Time Slots (both 60-min Lab 12 baseline and UIT 55-min lecture + 175-min 3-hr lab blocks), and `SchedulePolicy` rules (Friday Jummah blackout `12:30–14:25`, strict lecture/lab separation, Summer multipliers). Supports dynamic elective swaps and new faculty onboarding without restarting.
- **Deterministic Conflict Validator (`FR-08`)**: Non-short-circuiting `ConstraintValidator` checking all hard constraints (`C-01` instructor overlap, `C-02` room overlap, `C-03` section overlap, `C-04` instructor availability, `C-05` room capacity, `C-06` room type, `C-REF` referential integrity, `C-DUP` duplicate IDs, and `C-W-PLACEHOLDER` warnings) with exact 24-hour minute-level partial overlap detection.
- **Automated Scheduling & Soft Optimization (`FR-05`)**: Strategy Pattern solvers (`CSPBacktrackingStrategy` using MRV + Degree heuristic + Forward Checking, `GreedyHeuristicStrategy`, and `SimulatedAnnealingOptimizer`) plus functional `SoftMetrics` scoring (idle gaps, Jummah violations, preference matches, consecutive hours, room utilization).
- **Chronological Desktop GUI & Validated Editing (`FR-06`, `FR-07`)**: Native Windows/Linux `PySide6-Essentials` interface with UIT University Light/Dark branding, embedded SVG crest, chronological `Monday`–`Sunday` grid with `QTableWidget.setSpan()` for 3-hour labs, drag-and-drop + click-to-edit dialogs, clone-before-commit validation, and dual-stack `TimetableUndoRedo`.
- **Persistence, Exporters & UIT `eDU SMARTZ` PDF Import (`FR-09`, `FR-11`)**: Atomic `os.replace()` JSON v1.0 & transactional SQLite persistence (blocking `APPROVED` saves if conflicted), chronological grid/flat CSV export, UIT-branded landscape ReportLab PDF export, and `EduSmartzPDFAdapter` handling all 9 UIT PDF edge cases.
- **Guarded AI Enhancement & Credential Hygiene (`FR-11`)**: Natural-language edits, preference-guided generation, and soft-constraint optimization via `GeminiAIProvider` (`x-goog-api-key` header only, 4-model fallback chain) or offline `LocalDeterministicAIProvider`. Enforces a non-bypassable 3-gate validator + explicit user confirmation workflow.

---

## Architecture (Closed Layered Design)

```
Presentation Layer      src/ui/ (PySide6), src/main.py, src/cli.py
                              │  delegates via Facade & Services
Application & AI Layer  src/core/ (Validator, CSP/Greedy/SA Schedulers, SchedulerService)
                        src/services/ (JSON/SQLite Persistence, CSV/PDF Exporters, PDF Importer)
                        src/ai/ (AITimetableService, Gemini/Local Providers, SecretManager)
                              │  operates purely on Domain Models & ADTs
Domain & ADT Layer      src/models/ (Entities, Frozen Value Objects, ADTs, Errors, Config)
```

- **AST-Enforced Layering**: `src/models/`, `src/core/`, `src/services/`, and `src/ai/` have zero GUI imports (`PySide6`, `PyQt*`, `tkinter`).
- **Safety Invariants**: Zero `eval()`, `exec()`, `subprocess(..., shell=True)`, or `assert` statements in `src/` (passes under `python3 -O`).

---

## Installation & Quick Start

### Linux / Ubuntu (Development & Cloud Environment)

```bash
# 1. Bootstrap system packages (Graphviz, Poppler, Qt6 XCB libs, Xvfb) & Python deps
bash env-setup.sh

# 2. (Optional) Configure Gemini API key locally — never commit .env!
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=<your_key>

# 3. Launch Desktop GUI
PYTHONPATH=. python3 -m src.main --dataset data/sample_data.json
```

### Windows 10 / 11

1. Install **Python 3.11 or 3.12** (check *"Add Python to PATH"*).
2. Double-click **`run_windows.bat`** (automatically creates `.venv`, installs `requirements.txt`, and launches `python -m src.main`), or run from Command Prompt:
   ```bat
   run_windows.bat --dataset data\sample_data.json
   ```

---

## Usage Guide

### 1. Desktop GUI (`src.main`)

```bash
python3 -m src.main [--dataset data/sample_data.json] [--theme light|dark] [--headless-smoke]
```

- **Timetable Grid**: View chronological columns (`Monday`..`Friday`/`Saturday`), filter by Section, Instructor, or Room, drag-and-drop or click cells to edit, and undo/redo via toolbar buttons.
- **CRUD Management Tabs**: Add, update, or remove Courses, Instructors (with interactive slot availability matrix), Classrooms, Student Sections, and Working Days / Time Slots; filters and grid update dynamically.
- **AI Assistant Panel**: Enter natural-language prompts (e.g., *"Move CSE-301 lecture to Tuesday morning"*), generate preference-guided schedules, or optimize soft metrics. Review the deterministic validation diff in `ai_review_box`, then click **Confirm & Apply** or **Reject**.
- **Settings & Calendar**: Manage masked `GEMINI_API_KEY` (`SecretManager`), test Gemini connectivity, toggle scheduling policies, and inspect the UIT Fall 2026 Academic Calendar (`REF: FINAL.AC/FA26/31/08/2026`).

### 2. Headless CLI (`src.cli`)

All subcommands support `--json` and return deterministic exit codes (`0` success, `1` general error, `2` validation/conflict/confirmation rejection, `3` storage/IO/PDF import error):

```bash
# Validate a dataset & timetable
PYTHONPATH=. python3 -m src.cli validate --input data/sample_data.json --json

# Generate & approve a conflict-free timetable using CSP + Simulated Annealing
PYTHONPATH=. python3 -m src.cli generate --input data/sample_data.json --output out.json --strategy csp_opt --approve --seed 42 --json

# Perform a validated manual edit (rejects with exit 2 without modifying files if conflicted)
PYTHONPATH=. python3 -m src.cli edit --input out.json --entry-id E-1 --slot TUE_0900 --output out_edited.json --json

# Export to chronological grid CSV or UIT-branded landscape PDF
PYTHONPATH=. python3 -m src.cli export --input out.json --format csv --output timetable.csv
PYTHONPATH=. python3 -m src.cli export --input out.json --format pdf --output timetable.pdf

# Import a UIT eDU SMARTZ PDF
PYTHONPATH=. python3 -m src.cli import-pdf --pdf data/fixtures/uit_bsse_fall2026.pdf --output imported.json --json

# AI natural-language proposal (requires --apply --confirm to commit valid changes)
PYTHONPATH=. python3 -m src.cli ai-propose --input out.json --mode nl --prompt "Move CSE-301 to Wednesday morning" --offline --apply --confirm --output out_ai.json --json

# Manage entities dynamically via CLI CRUD
PYTHONPATH=. python3 -m src.cli crud --input data/sample_data.json --entity instructor --action list --json
```

---

## Guarded AI Feature Summary

The AI module (`src/ai/`) strictly separates **advisory generation** from **deterministic enforcement** (detailed in [`docs/ai_feature.md`](./docs/ai_feature.md)):
1. **Providers**: Uses `GeminiAIProvider` (`https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` with `"x-goog-api-key"` header only and a 4-model fallback chain) when configured, or falls back seamlessly to the 100% offline `LocalDeterministicAIProvider`.
2. **3-Gate Correctness Invariant**:
   - **Gate 1**: Explicit user confirmation (`user_confirmed=True` / `--confirm` / GUI `btn_ai_confirm`).
   - **Gate 2**: `AIReviewResult.is_valid` is `True` with zero hard `ERROR` conflicts.
   - **Gate 3**: Fresh pre-commit re-validation on `service.timetable.clone()` right before applying via `SchedulerService`.

---

## Testing, Static Analysis & Packaging

```bash
# 1. Decoupled stdlib unittest suite (normal and -O optimized mode)
PYTHONPATH=. python3 -m unittest discover -s tests -p "test_*.py" -v
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python3 -O -m unittest discover -s tests -p "test_*.py" -v

# 2. Headless PySide6 GUI tests (offscreen & Xvfb XCB)
PYTHONPATH=. QT_QPA_PLATFORM=offscreen pytest tests/test_gui.py -v
PYTHONPATH=. DISPLAY=:99 QT_QPA_PLATFORM=xcb pytest tests/test_gui.py -v

# 3. Opaque-box 4-tier E2E suite (225 tests)
PYTHONPATH=. QT_QPA_PLATFORM=offscreen python3 -m tests_e2e.runner --tier all

# 4. Static quality & security gates
flake8 src tests
mypy src
bandit -q -c pyproject.toml -r src

# 5. PyInstaller packaging (Windows: packaging\build_windows.bat | Linux smoke build below)
pyinstaller --noconfirm packaging/uit_timetable.spec
QT_QPA_PLATFORM=offscreen ./dist/UITTimetableGenerator/UITTimetableGenerator --headless-smoke
```

---

## Labs 01–11 Traceability Matrix (CSE-301 SC&D)

Every software engineering practice from CSE-301 Labs 01–11 (`MuziCodes/sdc-labs`) is directly applied in this Lab 12 capstone:

| Lab | Topic / Practice | Concrete Implementation in This Repository |
|---|---|---|
| **Lab 01** | Problem Analysis & Software Requirements | Stakeholder analysis, FR-01–FR-11, C-01–C-06 constraints, and NFRs documented in `docs/requirements.md`. |
| **Lab 02** | Software Architecture, Design & Risk Management | Closed Layered Architecture, Facade/Strategy/Command/Observer/Pipe-and-Filter design, and Risk Register in `docs/design.md`. |
| **Lab 03** | System Modeling & OOP Design | Typed OOP hierarchy (`Enum`, `@dataclass`, `abc.ABC`, Dependency Injection) in `src/models/`, `src/core/`, `src/ai/`, plus UML `.dot`/`.png` diagrams in `docs/` (`usecase`, `class_diagram`, `flowchart`). |
| **Lab 04** | Functional Programming & Immutability | `@dataclass(frozen=True)` immutable value objects (`TimeSlot`, `Conflict`, `AIEditProposal`, `SoftMetrics`), side-effect-free `Timetable.clone()`, and pure `map`/`filter`/`reduce` scoring in `ConstraintValidator.score_soft_constraints()`. |
| **Lab 05** | Code Quality, Modularity & Static Analysis | Package `__all__` exports, centralized `src/models/config.py`, `from __future__ import annotations`, strict `mypy` typing (`disallow_untyped_defs`), PEP 8 (`flake8`), and `bandit` security checks. |
| **Lab 06** | Fault Tolerance, Exceptions & Atomic I/O | Custom `TimetableError` hierarchy (`src/models/errors.py`), `@safe_operation` decorator, atomic `os.fsync()` + `os.replace()` JSON writes, 4-model Gemini fallback chain, and offline deterministic AI fallback. |
| **Lab 07** | Concurrency & Responsive Execution | Non-blocking `QThreadPool` / `QRunnable` workers (`src/ui/workers.py`) with safe cancellation/draining on `MainWindow.closeEvent` for CSP generation, PDF import/export, and AI calls. |
| **Lab 08** | Formal Abstract Data Types (ADTs) | `SparseOccupancyMatrix` (Creator/Mutator/Observer/Producer with strict index/bool guards) and dual-stack `TimetableUndoRedo` Command manager in `src/models/adts.py`. |
| **Lab 09** | Test-Driven Development & Unit Testing | Decoupled, GUI-free stdlib `unittest` suites (`tests/test_models.py`, `test_adts.py`, `test_validator.py`, `test_scheduler.py`, `test_service.py`, `test_persistence.py`, `test_exporters.py`, `test_pdf_importer.py`, `test_ai.py`, `test_secrets.py`). |
| **Lab 10** | AI-Assisted GUI Development & UX | Native `PySide6-Essentials` desktop app (`src/ui/`) with UIT University & `eDU SMARTZ` Light/Dark QSS themes, embedded SVG crest, chronological Mon–Sat grid with 3-hr lab `setSpan()`, and guarded AI panel. |
| **Lab 11** | Version Control & Git Hygiene | Clean Git workflow with conventional commits, `.gitignore` excluding `.env`/`*.db`/`dist/`/`build/`, `.env.example`, and automated secret hygiene checks. |

---

## Project Structure & Documentation Index

```
Smart-Timetable-Generator/
├── README.md                              # Project guide, CLI/GUI usage & Labs 01–11 traceability
├── run_windows.bat                        # Windows one-click .venv setup & GUI launcher
├── requirements.txt / pyproject.toml      # Dependencies, pytest, strict mypy & bandit config
├── .github/workflows/build-windows.yml    # GitHub Actions CI (tests, static checks, PyInstaller)
├── packaging/
│   ├── uit_timetable.spec                 # PyInstaller bundle spec (data/ + PySide6 + src/)
│   └── build_windows.bat                  # Windows PyInstaller build script
├── docs/
│   ├── requirements.md                    # Lab 12 §7 Requirements Analysis
│   ├── design.md                          # Lab 12 §7 Architecture, Data Design & Risk Register
│   ├── ai_feature.md                      # Lab 12 §6 & §11 Guarded AI Design & Prompt Guide
│   ├── diagrams/{usecase,class_diagram,flowchart}.dot
│   └── {usecase,class_diagram,flowchart}.png
├── data/
│   ├── sample_data.json                   # Lab 12 §9 baseline dataset
│   ├── conflict_demo.json                 # Multi-constraint conflict demonstration dataset
│   ├── uit_fall2026_bsse_seed.json        # Authentic UIT Fall 2026 BS-SE seed dataset
│   └── fixtures/uit_bsse_fall2026.pdf     # Real UIT Fall 2026 BS-SE eDU SMARTZ PDF
├── src/
│   ├── main.py / cli.py                   # Desktop GUI & headless CLI entry points
│   ├── models/                            # Domain entities, frozen VOs, ADTs, errors, config
│   ├── core/                              # Validator, CSP/Greedy/SA schedulers, SchedulerService
│   ├── services/                          # JSON/SQLite repos, CSV/PDF exporters, PDF adapter
│   ├── ai/                                # SecretManager, Gemini/Local providers, AITimetableService
│   └── ui/                                # PySide6 views, theme, SVG assets, async workers
├── tests/                                 # Decoupled unittest suites + pytest-qt GUI tests
└── tests_e2e/                             # 4-tier opaque-box E2E suite (225 tests)
```
