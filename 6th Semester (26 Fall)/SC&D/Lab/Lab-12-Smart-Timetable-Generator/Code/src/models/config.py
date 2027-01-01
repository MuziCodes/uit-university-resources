"""Institutional, scheduling, branding, calendar, and non-secret API constants.

Centralizes verified UIT University (CSE-301 Lab 12 / Fall 2026) constants,
official branding palettes (UITU & eDU SMARTZ), verified campus facility
capacities, time-slot presets, Carnegie credit-hour multipliers, constraint
codes, and non-secret Gemini endpoint metadata.

References:
- SDC Lab 05 (Centralized ``config.py`` package configuration)
- SDC Lab 10 (UIT University + eDU SMARTZ branding tokens)
- Lab 12 Specification (FR-04, FR-08, FR-11, Section 4-6)
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final, Mapping

# ---------------------------------------------------------------------------
# 1. Core Schema, Term & Chronological Weekday Constants
# ---------------------------------------------------------------------------
SCHEMA_VERSION: Final[str] = "1.0"
DEFAULT_TERM: Final[str] = "Fall 2026"
DEFAULT_BUILDING: Final[str] = "UIT City Campus"

WEEKDAYS_ORDER: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
DEFAULT_WORKING_DAYS: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
)
EXTENDED_WORKING_DAYS: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)

# ---------------------------------------------------------------------------
# 2. UIT University Institutional Metadata (Prospectus 2025-26 & uitu.edu.pk)
# ---------------------------------------------------------------------------
INSTITUTION_NAME: Final[str] = "UIT University"
INSTITUTION_SHORT_NAME: Final[str] = "UITU"
INSTITUTION_TAGLINE: Final[str] = "Empowering a better tomorrow"
INSTITUTION_DEPARTMENT: Final[str] = "Department of Computer Science"
INSTITUTION_COURSE: Final[str] = "CSE-301 Software Construction & Development"
INSTITUTION_ADDRESS: Final[str] = (
    "ST-13, Block-7, Gulshan-e-Iqbal, Abul Hasan Isphahani Road, Karachi-75300"
)
INSTITUTION_WEBSITE: Final[str] = "https://uitu.edu.pk"
INSTITUTION_EMAIL: Final[str] = "info@uitu.edu.pk"
INSTITUTION_UAN: Final[str] = "(92-21) 111-978-275"

# ---------------------------------------------------------------------------
# 3. UIT University & eDU SMARTZ Visual Branding Palettes
# ---------------------------------------------------------------------------
UIT_BRAND_COLORS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "primary_blue": "#0851A0",
        "deep_blue": "#06366B",
        "royal_blue": "#0850A4",
        "navy": "#110C2D",
        "steel_blue": "#497696",
        "crimson": "#890C25",
        "gold": "#C89B3C",
        "white": "#FFFFFF",
        "surface_light": "#F6F6F6",
        "ink_dark": "#222222",
        "ink_muted": "#32373C",
    }
)

EDUSMARTZ_COLORS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "primary": "#3699FF",
        "primary_hover": "#187DE4",
        "success": "#1BC5BD",
        "danger": "#F64E60",
        "warning": "#FFA800",
        "info": "#8950FC",
        "info_hover": "#7337EE",
        "canvas_light": "#EEF0F8",
        "canvas_dark": "#151722",
        "surface_light": "#FFFFFF",
        "surface_dark": "#1E1E2D",
        "surface_alt_light": "#F3F6F9",
        "surface_alt_dark": "#262638",
        "border_light": "#EBEDF3",
        "border_dark": "#2F3145",
        "text_dark": "#181C32",
        "text_body_light": "#3F4254",
        "text_body_dark": "#C9CDE0",
        "text_muted_light": "#7E8299",
        "text_muted_dark": "#9397AD",
    }
)

# ---------------------------------------------------------------------------
# 4. Fall 2026 Official Academic Calendar (Final-UITU-Academic-Calendar-Fall-2026)
# ---------------------------------------------------------------------------
FALL_2026_CALENDAR_REF: Final[str] = "REF: FINAL.AC/FA26/31/08/2026"
FALL_2026_CALENDAR_UPDATED: Final[str] = "2026-08-31"

FALL_2026_ACADEMIC_CALENDAR: Final[tuple[Mapping[str, str], ...]] = (
    MappingProxyType(
        {
            "event": "Display Timetable of Fall 2026",
            "start_date": "2026-09-07",
            "end_date": "2026-09-07",
            "week": "Pre-Term",
            "category": "scheduling",
        }
    ),
    MappingProxyType(
        {
            "event": "Registrations Fall 2026",
            "start_date": "2026-09-08",
            "end_date": "2026-09-25",
            "week": "Weeks 01-02",
            "category": "registration",
        }
    ),
    MappingProxyType(
        {
            "event": "Commencement of Classes",
            "start_date": "2026-09-14",
            "end_date": "2026-09-14",
            "week": "Week 01",
            "category": "academic",
        }
    ),
    MappingProxyType(
        {
            "event": "Last Date to ADD / Drop without Penalty",
            "start_date": "2026-09-28",
            "end_date": "2026-09-28",
            "week": "Week 03",
            "category": "registration",
        }
    ),
    MappingProxyType(
        {
            "event": 'Last Date to Withdraw ("W" grade)',
            "start_date": "2026-11-02",
            "end_date": "2026-11-02",
            "week": "Week 08",
            "category": "academic",
        }
    ),
    MappingProxyType(
        {
            "event": "Allama Iqbal Day (Gazetted Holiday)",
            "start_date": "2026-11-09",
            "end_date": "2026-11-09",
            "week": "Holiday",
            "category": "holiday",
        }
    ),
    MappingProxyType(
        {
            "event": "Mid-Term Examinations (No Classes)",
            "start_date": "2026-11-10",
            "end_date": "2026-11-16",
            "week": "Mid-Terms",
            "category": "exam",
        }
    ),
    MappingProxyType(
        {
            "event": "Display of Final Exam Timetable & Faculty/Course Evaluation",
            "start_date": "2026-12-07",
            "end_date": "2026-12-12",
            "week": "Week 12",
            "category": "evaluation",
        }
    ),
    MappingProxyType(
        {
            "event": "Short of Attendance (SOA) List & Sessional Marks Entry",
            "start_date": "2026-12-21",
            "end_date": "2026-12-26",
            "week": "Week 14",
            "category": "academic",
        }
    ),
    MappingProxyType(
        {
            "event": "Quaid-e-Azam Day (Gazetted Holiday)",
            "start_date": "2026-12-25",
            "end_date": "2026-12-25",
            "week": "Holiday",
            "category": "holiday",
        }
    ),
    MappingProxyType(
        {
            "event": "SOA Displayed",
            "start_date": "2026-12-28",
            "end_date": "2026-12-28",
            "week": "Week 15",
            "category": "academic",
        }
    ),
    MappingProxyType(
        {
            "event": "Issuance of Admit Card thru EDU Portal",
            "start_date": "2027-01-01",
            "end_date": "2027-01-01",
            "week": "Week 15",
            "category": "exam",
        }
    ),
    MappingProxyType(
        {
            "event": "Convocation 2026 (Tentative)",
            "start_date": "2027-01-02",
            "end_date": "2027-01-02",
            "week": "Event",
            "category": "event",
        }
    ),
    MappingProxyType(
        {
            "event": "Final Lab Exams",
            "start_date": "2027-01-04",
            "end_date": "2027-01-09",
            "week": "Week 16",
            "category": "exam",
        }
    ),
    MappingProxyType(
        {
            "event": "Last Date of Classes",
            "start_date": "2027-01-09",
            "end_date": "2027-01-09",
            "week": "Week 16",
            "category": "academic",
        }
    ),
    MappingProxyType(
        {
            "event": "Final Examinations",
            "start_date": "2027-01-12",
            "end_date": "2027-01-23",
            "week": "Weeks 17-18",
            "category": "exam",
        }
    ),
    MappingProxyType(
        {
            "event": "Final Result Announcement",
            "start_date": "2027-02-04",
            "end_date": "2027-02-04",
            "week": "Post-Term",
            "category": "academic",
        }
    ),
    MappingProxyType(
        {
            "event": "Commencement of Spring 2027 Semester",
            "start_date": "2027-02-15",
            "end_date": "2027-02-15",
            "week": "Spring 2027",
            "category": "academic",
        }
    ),
)

# ---------------------------------------------------------------------------
# 5. Verified UIT Campus Facilities & Lab Capacities (uitu.edu.pk/facilities/)
# ---------------------------------------------------------------------------
UIT_LAB_CAPACITIES: Final[Mapping[str, int]] = MappingProxyType(
    {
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
)

DEFAULT_LECTURE_ROOM_CAPACITY: Final[int] = 50
DEFAULT_LECTURE_HALL_CAPACITY: Final[int] = 80
DEFAULT_COMPUTER_LAB_CAPACITY: Final[int] = 40
DEFAULT_HARDWARE_LAB_CAPACITY: Final[int] = 30

UIT_ROOM_TYPE_DEFAULTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "CL-I": "computer_lab",
        "CL-II": "computer_lab",
        "CL-III": "computer_lab",
        "CL-IV": "computer_lab",
        "CL-V": "computer_lab",
        "CL-VI": "computer_lab",
        "CL-VII": "computer_lab",
        "CL-LIB": "computer_lab",
        "FYP LAB": "computer_lab",
        "CS LAB": "computer_lab",
        "DS LAB": "computer_lab",
        "EL-I": "hardware_lab",
        "EL-II": "hardware_lab",
        "EM&D": "hardware_lab",
        "EE LAB": "hardware_lab",
        "DS LAB (EE)": "hardware_lab",
        "PE LAB": "hardware_lab",
        "P LAB": "hardware_lab",
        "COMM SYS": "hardware_lab",
        "WORKSHOP": "hardware_lab",
        "MERL": "hardware_lab",
        "PQC LAB": "hardware_lab",
        "AUDI": "auditorium",
        "LH": "lecture",
        "CR": "lecture",
        "QR": "lecture",
        "TR": "lecture",
        "R-001": "lecture",
        "R-002": "lecture",
        "R-201": "lecture",
        "R-202": "lecture",
        "R-203": "lecture",
        "R-204": "lecture",
        "R-301": "lecture",
        "R-302": "lecture",
        "R-303": "lecture",
        "R-304": "lecture",
        "R-401": "lecture",
        "R-402": "lecture",
        "R-403": "lecture",
    }
)

UIT_FACILITY_CATALOG: Final[tuple[Mapping[str, object], ...]] = (
    MappingProxyType(
        {
            "room_id": "CL-I",
            "name": "Computing Lab-1",
            "room_type": "computer_lab",
            "capacity": 72,
            "verified_capacity": True,
            "facilities": "Core i7 4th Gen, 8GB RAM, 512 SSD + 500 HDD, Projector, Printer, Sound",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-II",
            "name": "Computing Lab-2",
            "room_type": "computer_lab",
            "capacity": 50,
            "verified_capacity": True,
            "facilities": "Core i5 11th Gen, 16GB RAM, 512 SSD, Projector, Printer, Sound",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-III",
            "name": "Computing Lab-3",
            "room_type": "computer_lab",
            "capacity": 57,
            "verified_capacity": True,
            "facilities": "Core i7 4th Gen, 8GB RAM, 240 SSD + 250 HDD, Projector, Printer, Sound",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-IV",
            "name": "Computing Lab-4",
            "room_type": "computer_lab",
            "capacity": 50,
            "verified_capacity": True,
            "facilities": "Core i5 3rd Gen, 8GB RAM, 240GB SSD, Projector, Printer, Sound",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-V",
            "name": "Computing Lab-5",
            "room_type": "computer_lab",
            "capacity": 30,
            "verified_capacity": True,
            "facilities": "Core i5 11th Gen, 16GB RAM, 512 SSD, Projector, Printer",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-VI",
            "name": "Computing Lab-6",
            "room_type": "computer_lab",
            "capacity": 48,
            "verified_capacity": True,
            "facilities": "Core i7 6th Gen, 8GB RAM, 512 SSD, Projector",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-VII",
            "name": "Computing Lab-7",
            "room_type": "computer_lab",
            "capacity": 40,
            "verified_capacity": True,
            "facilities": "Core i7 6th Gen, 8GB RAM, 512 SSD, Projector",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CL-LIB",
            "name": "General Purpose Lab (Lib Lab)",
            "room_type": "computer_lab",
            "capacity": 37,
            "verified_capacity": True,
            "facilities": "Core i5 3rd Gen, 8GB RAM, 250GB SATA, Projector, Printer",
            "in_charge": "Library / Computing",
        }
    ),
    MappingProxyType(
        {
            "room_id": "FYP LAB",
            "name": "FYP Lab",
            "room_type": "computer_lab",
            "capacity": 12,
            "verified_capacity": True,
            "facilities": "Core i5 3rd Gen, 8GB RAM, 500GB HDD",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "CS LAB",
            "name": "Computer Science Lab",
            "room_type": "computer_lab",
            "capacity": DEFAULT_COMPUTER_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Computing Workstations, Projector",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "DS LAB",
            "name": "Data Science / Digital Systems Computing Lab",
            "room_type": "computer_lab",
            "capacity": DEFAULT_COMPUTER_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Computing Workstations, Embedded Kits",
            "in_charge": "Computing Dept",
        }
    ),
    MappingProxyType(
        {
            "room_id": "EL-I",
            "name": "Electronics Laboratory-I",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Electrical Network Analysis, Digital Logic Design",
            "in_charge": "Aftab Shaikh",
        }
    ),
    MappingProxyType(
        {
            "room_id": "EL-II",
            "name": "Electronics Laboratory-II",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Industrial Electronics, Linear Control Systems, VLSI",
            "in_charge": "M Saleem Siddiqui",
        }
    ),
    MappingProxyType(
        {
            "room_id": "EM&D",
            "name": "Electrical Machines & Drives Lab",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Electrical Machines, Power & Integrated Electronics",
            "in_charge": "Kashan Ahmed",
        }
    ),
    MappingProxyType(
        {
            "room_id": "COMM SYS",
            "name": "Communication Systems Lab",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Telecom, DSP, Antennas, Multi-use PCs",
            "in_charge": "M Farhan Akhtar",
        }
    ),
    MappingProxyType(
        {
            "room_id": "EE LAB",
            "name": "Electrical Engineering Lab",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Linear Circuit Analysis, Electronic Devices, Instrumentation",
            "in_charge": "Rizwan Naseem",
        }
    ),
    MappingProxyType(
        {
            "room_id": "DS LAB (EE)",
            "name": "Digital Systems Lab (EE)",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Microprocessor & Embedded Systems",
            "in_charge": "Irfan Siddiqui",
        }
    ),
    MappingProxyType(
        {
            "room_id": "PE LAB",
            "name": "Power Engineering Lab",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Power Generation, Transmission & Distribution",
            "in_charge": "Irfan Ahmed Khan",
        }
    ),
    MappingProxyType(
        {
            "room_id": "P LAB",
            "name": "Physics Laboratory",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Applied Physics Apparatus & Benches",
            "in_charge": "Mirza Shafqat Baig",
        }
    ),
    MappingProxyType(
        {
            "room_id": "WORKSHOP",
            "name": "Engineering Workshop",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Workshop Practice Stations",
            "in_charge": "Asad Pervaiz",
        }
    ),
    MappingProxyType(
        {
            "room_id": "MERL",
            "name": "Microelectronics Research Lab",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "Chip Design / RISC-V / ORIC Research",
            "in_charge": "ORIC",
        }
    ),
    MappingProxyType(
        {
            "room_id": "PQC LAB",
            "name": "Post-Quantum Computing Lab",
            "room_type": "hardware_lab",
            "capacity": DEFAULT_HARDWARE_LAB_CAPACITY,
            "verified_capacity": False,
            "facilities": "ORIC Post-Quantum Computing Research Lab",
            "in_charge": "ORIC",
        }
    ),
    MappingProxyType(
        {
            "room_id": "AUDI",
            "name": "Main Auditorium",
            "room_type": "auditorium",
            "capacity": 200,
            "verified_capacity": True,
            "facilities": "Air-conditioned, AV/Video Conferencing, Conferences & Exams",
            "in_charge": "Campus Admin",
        }
    ),
)

# ---------------------------------------------------------------------------
# 6. Time Slot Presets & Friday Jummah Defaults (24-hr HH:MM)
# ---------------------------------------------------------------------------
UIT_LECTURE_DURATION_MINUTES: Final[int] = 55
UIT_LAB_DURATION_MINUTES: Final[int] = 175
UIT_TRANSITION_GAP_MINUTES: Final[int] = 5
LAB12_SLOT_DURATION_MINUTES: Final[int] = 60

JUMMAH_DAY: Final[str] = "Friday"
DEFAULT_JUMMAH_START: Final[str] = "12:30"
DEFAULT_JUMMAH_END: Final[str] = "14:25"

UIT_LECTURE_SLOT_PRESETS: Final[tuple[tuple[str, str], ...]] = (
    ("08:30", "09:25"),
    ("09:30", "10:25"),
    ("10:30", "11:25"),
    ("11:30", "12:25"),
    ("12:30", "13:25"),
    ("13:30", "14:25"),
    ("14:30", "15:25"),
    ("15:30", "16:25"),
    ("16:30", "17:25"),
)

UIT_LAB_SLOT_PRESETS: Final[tuple[tuple[str, str], ...]] = (
    ("08:30", "11:25"),
    ("09:30", "12:25"),
    ("11:30", "14:25"),
    ("12:30", "15:25"),
    ("13:30", "16:25"),
    ("14:30", "17:25"),
    ("15:30", "18:25"),
)

LAB12_BASELINE_SLOT_PRESETS: Final[tuple[tuple[str, str], ...]] = (
    ("09:00", "10:00"),
    ("10:00", "11:00"),
    ("11:00", "12:00"),
    ("12:00", "13:00"),
    ("14:00", "15:00"),
    ("15:00", "16:00"),
)

# ---------------------------------------------------------------------------
# 7. Carnegie T+P Credit-Hour & Summer Semester Constants
# ---------------------------------------------------------------------------
THEORY_CONTACT_HOURS_PER_CREDIT: Final[int] = 1
LAB_CONTACT_HOURS_PER_CREDIT: Final[int] = 3
REGULAR_TERM_SESSION_MULTIPLIER: Final[int] = 1
SUMMER_TERM_SESSION_MULTIPLIER: Final[int] = 2
REGULAR_SEMESTER_WEEKS: Final[int] = 16
SUMMER_SEMESTER_WEEKS: Final[int] = 8
MIN_ATTENDANCE_PERCENT: Final[int] = 75
REGULAR_MIN_CREDIT_LOAD: Final[int] = 15
REGULAR_MAX_CREDIT_LOAD: Final[int] = 18
SUMMER_MAX_CREDIT_LOAD: Final[int] = 8

# ---------------------------------------------------------------------------
# 8. Constraint Identifiers, AI Proposal Actions & Placeholder Faculty Codes
# ---------------------------------------------------------------------------
CONSTRAINT_INSTRUCTOR_OVERLAP: Final[str] = "C-01"
CONSTRAINT_ROOM_OVERLAP: Final[str] = "C-02"
CONSTRAINT_SECTION_OVERLAP: Final[str] = "C-03"
CONSTRAINT_INSTRUCTOR_AVAILABILITY: Final[str] = "C-04"
CONSTRAINT_ROOM_CAPACITY: Final[str] = "C-05"
CONSTRAINT_ROOM_TYPE: Final[str] = "C-06"
CONSTRAINT_REFERENTIAL_INTEGRITY: Final[str] = "C-REF"
CONSTRAINT_DUPLICATE_ENTRY: Final[str] = "C-DUP"
CONSTRAINT_PLACEHOLDER_WARNING: Final[str] = "C-W-PLACEHOLDER"

VALID_AI_PROPOSAL_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "move",
        "reassign_room",
        "reassign_instructor",
        "add",
        "remove",
        "replace_timetable",
    }
)

PLACEHOLDER_FACULTY_CODES: Final[frozenset[str]] = frozenset(
    {"DT", "TBC", "TBC.", "TBC1", "TBC2", "TBC3"}
)

# ---------------------------------------------------------------------------
# 9. Non-Secret Gemini API Endpoint & Model Fallback Constants
# ---------------------------------------------------------------------------
GEMINI_API_BASE_URL: Final[str] = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_GENERATE_ENDPOINT_TEMPLATE: Final[str] = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
GEMINI_MODELS_ENDPOINT: Final[str] = (
    "https://generativelanguage.googleapis.com/v1beta/models"
)
GEMINI_API_KEY_HEADER: Final[str] = "x-goog-api-key"
GEMINI_API_KEY_ENV_VAR: Final[str] = "GEMINI_API_KEY"
GEMINI_MODEL_FALLBACK_CHAIN: Final[tuple[str, ...]] = (
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
)
GEMINI_MIN_MAX_OUTPUT_TOKENS: Final[int] = 1024
GEMINI_DEFAULT_MAX_OUTPUT_TOKENS: Final[int] = 2048
GEMINI_DEFAULT_TIMEOUT_SECONDS: Final[float] = 12.0
GEMINI_MAX_RETRIES_PER_MODEL: Final[int] = 1

__all__ = [
    "CONSTRAINT_DUPLICATE_ENTRY",
    "CONSTRAINT_INSTRUCTOR_AVAILABILITY",
    "CONSTRAINT_INSTRUCTOR_OVERLAP",
    "CONSTRAINT_PLACEHOLDER_WARNING",
    "CONSTRAINT_REFERENTIAL_INTEGRITY",
    "CONSTRAINT_ROOM_CAPACITY",
    "CONSTRAINT_ROOM_OVERLAP",
    "CONSTRAINT_ROOM_TYPE",
    "CONSTRAINT_SECTION_OVERLAP",
    "DEFAULT_BUILDING",
    "DEFAULT_COMPUTER_LAB_CAPACITY",
    "DEFAULT_HARDWARE_LAB_CAPACITY",
    "DEFAULT_JUMMAH_END",
    "DEFAULT_JUMMAH_START",
    "DEFAULT_LECTURE_HALL_CAPACITY",
    "DEFAULT_LECTURE_ROOM_CAPACITY",
    "DEFAULT_TERM",
    "DEFAULT_WORKING_DAYS",
    "EDUSMARTZ_COLORS",
    "EXTENDED_WORKING_DAYS",
    "FALL_2026_ACADEMIC_CALENDAR",
    "FALL_2026_CALENDAR_REF",
    "FALL_2026_CALENDAR_UPDATED",
    "GEMINI_API_BASE_URL",
    "GEMINI_API_KEY_ENV_VAR",
    "GEMINI_API_KEY_HEADER",
    "GEMINI_DEFAULT_MAX_OUTPUT_TOKENS",
    "GEMINI_DEFAULT_TIMEOUT_SECONDS",
    "GEMINI_GENERATE_ENDPOINT_TEMPLATE",
    "GEMINI_MAX_RETRIES_PER_MODEL",
    "GEMINI_MIN_MAX_OUTPUT_TOKENS",
    "GEMINI_MODELS_ENDPOINT",
    "GEMINI_MODEL_FALLBACK_CHAIN",
    "INSTITUTION_ADDRESS",
    "INSTITUTION_COURSE",
    "INSTITUTION_DEPARTMENT",
    "INSTITUTION_EMAIL",
    "INSTITUTION_NAME",
    "INSTITUTION_SHORT_NAME",
    "INSTITUTION_TAGLINE",
    "INSTITUTION_UAN",
    "INSTITUTION_WEBSITE",
    "JUMMAH_DAY",
    "LAB12_BASELINE_SLOT_PRESETS",
    "LAB12_SLOT_DURATION_MINUTES",
    "LAB_CONTACT_HOURS_PER_CREDIT",
    "MIN_ATTENDANCE_PERCENT",
    "PLACEHOLDER_FACULTY_CODES",
    "REGULAR_MAX_CREDIT_LOAD",
    "REGULAR_MIN_CREDIT_LOAD",
    "REGULAR_SEMESTER_WEEKS",
    "REGULAR_TERM_SESSION_MULTIPLIER",
    "SCHEMA_VERSION",
    "SUMMER_MAX_CREDIT_LOAD",
    "SUMMER_SEMESTER_WEEKS",
    "SUMMER_TERM_SESSION_MULTIPLIER",
    "THEORY_CONTACT_HOURS_PER_CREDIT",
    "UIT_BRAND_COLORS",
    "UIT_FACILITY_CATALOG",
    "UIT_LAB_CAPACITIES",
    "UIT_LAB_DURATION_MINUTES",
    "UIT_LAB_SLOT_PRESETS",
    "UIT_LECTURE_DURATION_MINUTES",
    "UIT_LECTURE_SLOT_PRESETS",
    "UIT_ROOM_TYPE_DEFAULTS",
    "UIT_TRANSITION_GAP_MINUTES",
    "VALID_AI_PROPOSAL_ACTIONS",
    "WEEKDAYS_ORDER",
]
