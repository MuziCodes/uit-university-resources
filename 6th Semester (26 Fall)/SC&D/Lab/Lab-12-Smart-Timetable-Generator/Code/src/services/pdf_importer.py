"""Pipe-and-filter UIT e-du Smartz PDF timetable importer.

Implements ``PDFImportResult`` and ``EduSmartzPDFAdapter`` specified in
``PROJECT.md`` Section 3 and ``SPEC.md`` Section 6.3 (F14), grounded in
``resources/uit_fall2026_timetables/scripts/analyze_timetables_v2.py``.

Handles all 9 documented UIT ``e-du Smartz`` PDF edge cases dynamically without
hardcoding Fall 2026 course codes, faculty rosters, or term names.

Zero GUI, network, or ``assert`` statements are permitted in this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

import pdfplumber

from src.core.validator import ConstraintValidator
from src.models.config import (
    CONSTRAINT_PLACEHOLDER_WARNING,
    DEFAULT_BUILDING,
    DEFAULT_COMPUTER_LAB_CAPACITY,
    DEFAULT_HARDWARE_LAB_CAPACITY,
    DEFAULT_LECTURE_HALL_CAPACITY,
    DEFAULT_LECTURE_ROOM_CAPACITY,
    DEFAULT_TERM,
    DEFAULT_WORKING_DAYS,
    PLACEHOLDER_FACULTY_CODES,
    UIT_LAB_CAPACITIES,
    UIT_LAB_DURATION_MINUTES,
    UIT_LECTURE_DURATION_MINUTES,
    UIT_ROOM_TYPE_DEFAULTS,
    WEEKDAYS_ORDER,
)
from src.models.entities import (
    Classroom,
    Conflict,
    ConflictSeverity,
    Course,
    Instructor,
    RoomType,
    ScheduleDataset,
    SchedulePolicy,
    StudentSection,
    TermType,
    TimeSlot,
    Timetable,
    TimetableEntry,
    TimetableStatus,
)
from src.models.errors import PDFImportError

_DAY_CODES: dict[str, str] = {
    "Monday": "MON",
    "Tuesday": "TUE",
    "Wednesday": "WED",
    "Thursday": "THU",
    "Friday": "FRI",
    "Saturday": "SAT",
    "Sunday": "SUN",
}
_WEEKDAY_LOOKUP: dict[str, str] = {day.lower(): day for day in WEEKDAYS_ORDER}
_TIME_RANGE_RE = re.compile(
    r"^(\d{1,2}):(\d{2})\s*(AM|PM)?\s*[-–]\s*(\d{1,2}):(\d{2})\s*(AM|PM)?$",
    re.IGNORECASE,
)
_TERM_TITLE_RE = re.compile(r"time\s*table\s*:\s*(.+)$", re.IGNORECASE)
_TERM_OFFERING_RE = re.compile(r"(?:Fall|Spring|Summer)\s+\d{4}\s*-", re.IGNORECASE)
_FALLBACK_CODE_RE = re.compile(
    r"\(\s*([A-Z]{2,6}\s*-?\s*\d{2,4}\s*[A-Z]?(?:\s*\([TLP]\))?)\s*\)",
    re.IGNORECASE,
)
_CHRS_RE = re.compile(r"(\d+)\s*\+\s*(\d+)")
_FACULTY_PAIR_RE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")
_FIRST_PAREN_SPLIT_RE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*(.*)$")
_PDF_MAGIC = b"%PDF-"


@dataclass(frozen=True)
class PDFImportResult:
    """Immutable summary and domain objects produced by ``EduSmartzPDFAdapter``."""

    dataset: ScheduleDataset
    timetable: Timetable
    conflicts: tuple[Conflict, ...]
    warnings: tuple[Conflict, ...]
    pages_parsed: int
    pages_skipped: int
    sessions_imported: int


@dataclass
class _LegendEntry:
    code: str
    raw_code: str
    name: str
    c_hrs: str
    lec_practical: str
    is_practical: bool
    faculty: str


@dataclass
class _RawSession:
    section_banner: str
    section_id: str
    program: str
    semester: str
    batch: str
    day: str
    slot_id: str
    start_time: str
    end_time: str
    duration_minutes: int
    is_lab_slot: bool
    course_code: str
    course_title: str
    theory_credits: int
    lab_credits: int
    is_practical: bool
    faculty_name: str
    faculty_initials: str
    is_placeholder: bool
    room_id: str
    offering_tag: str


def _normalize_whitespace(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _normalize_course_code(code: str | None) -> str:
    cleaned = re.sub(r"\s+", "", (code or "")).strip().upper()
    while cleaned.startswith("(") and cleaned.count("(") > cleaned.count(")"):
        cleaned = cleaned[1:].strip()
    while cleaned.endswith(")") and cleaned.count(")") > cleaned.count("("):
        cleaned = cleaned[:-1].strip()
    return cleaned


def _normalize_faculty_name(name: str | None) -> str:
    collapsed = _normalize_whitespace(name)
    return re.sub(r"\s*-\s*", "-", collapsed)


def _normalize_initials(initials: str | None) -> str:
    return re.sub(r"\s+", "", (initials or "")).strip().upper()


def _is_placeholder_faculty(initials: str, name: str) -> bool:
    norm_init = _normalize_initials(initials)
    stripped_dot = norm_init.rstrip(".")
    if norm_init in PLACEHOLDER_FACULTY_CODES or stripped_dot in {"DT", "TBC"}:
        return True
    if norm_init.startswith("TBC"):
        return True
    norm_name = _normalize_faculty_name(name).lower()
    return "dummy test" in norm_name or "to be confirmed" in norm_name


def _to_24h(hour: int, ampm: str | None) -> int:
    if ampm is not None:
        upper = ampm.upper()
        if upper == "PM" and 1 <= hour <= 11:
            return hour + 12
        if upper == "AM" and hour == 12:
            return 0
        return hour
    return hour + 12 if 1 <= hour <= 7 else hour


def _parse_time_range(header: str) -> tuple[str, str, int, int, int] | None:
    cleaned = _normalize_whitespace(header.replace("\n", " "))
    match = _TIME_RANGE_RE.match(cleaned)
    if not match:
        return None
    h1_raw, m1_raw, ap1, h2_raw, m2_raw, ap2 = match.groups()
    h1 = _to_24h(int(h1_raw), ap1)
    m1 = int(m1_raw)
    h2 = _to_24h(int(h2_raw), ap2)
    m2 = int(m2_raw)
    start_mins = (h1 * 60) + m1
    end_mins = (h2 * 60) + m2
    if start_mins >= end_mins or end_mins > 23 * 60 + 59:
        return None
    return (
        f"{h1:02d}:{m1:02d}",
        f"{h2:02d}:{m2:02d}",
        start_mins,
        end_mins,
        end_mins - start_mins,
    )


def _normalize_day(raw_day: str | None) -> str | None:
    cleaned = _normalize_whitespace(raw_day).lower()
    return _WEEKDAY_LOOKUP.get(cleaned)


def _parse_term(term_title: str) -> tuple[str, TermType]:
    cleaned = _normalize_whitespace(term_title)
    match = _TERM_TITLE_RE.search(cleaned)
    term_str = _normalize_whitespace(match.group(1)) if match else cleaned
    if not term_str:
        term_str = DEFAULT_TERM
    lower = term_str.lower()
    if "spring" in lower:
        return term_str, TermType.SPRING
    if "summer" in lower:
        return term_str, TermType.SUMMER
    return term_str, TermType.FALL


def _parse_section_banner(banner: str) -> tuple[str, str, str]:
    """Extract ``(semester, program, batch)`` from a section banner string."""
    cleaned = _normalize_whitespace(banner)
    parts = [part.strip() for part in cleaned.split(" - ") if part.strip()]
    semester = parts[0] if parts else ""
    batch = parts[-1] if len(parts) >= 3 and len(parts[-1]) <= 6 else ""
    if len(parts) >= 3 and batch:
        program = " - ".join(parts[1:-1])
    elif len(parts) >= 2:
        program = " - ".join(parts[1:])
    else:
        program = cleaned
    return semester, program, batch


def _make_section_id(banner: str, existing: dict[str, str]) -> str:
    """Create a deterministic unique section_id for ``banner``."""
    if banner in existing:
        return existing[banner]
    slug = re.sub(r"[^A-Za-z0-9]+", "-", _normalize_whitespace(banner)).strip("-").upper()
    if len(slug) > 48:
        slug = slug[:48].rstrip("-")
    if not slug:
        slug = f"SEC-{len(existing) + 1}"
    candidate = slug
    used_ids = set(existing.values())
    suffix = 2
    while candidate in used_ids:
        candidate = f"{slug}-{suffix}"
        suffix += 1
    existing[banner] = candidate
    return candidate


def _parse_credit_hours(c_hrs: str, *, is_practical: bool) -> tuple[int, int]:
    """Parse ``T + P`` credit string with safe fallback when ``0 + 0`` or empty."""
    match = _CHRS_RE.search(c_hrs or "")
    if match:
        theory = int(match.group(1))
        lab = int(match.group(2))
        if theory + lab > 0:
            return theory, lab
    if is_practical:
        return 0, 1
    return 1, 0


def _infer_is_practical(
    code: str,
    c_hrs: str,
    lec_practical: str,
    section_header: str | None,
) -> bool:
    ltype = (lec_practical or "").strip().lower()
    if "practical" in ltype or "lab" in ltype:
        return True
    if "lecture" in ltype or "theory" in ltype:
        return False
    if section_header:
        sh = section_header.strip().lower()
        if sh in ("lab", "practical", "laboratory"):
            return True
        if sh == "theory":
            return False
    match = _CHRS_RE.search(c_hrs or "")
    if match:
        theory, lab = int(match.group(1)), int(match.group(2))
        if lab > 0 and theory == 0:
            return True
    norm = _normalize_course_code(code)
    return norm.endswith("(P)") or norm.endswith("L")


def _clean_room_id(raw_room: str | None) -> str:
    cleaned = _normalize_whitespace(raw_room)
    cleaned = re.sub(r"\((?:Lecture|Practical|Theory|Lab)\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = _normalize_whitespace(cleaned)
    return cleaned or "UNASSIGNED-ROOM"


def _room_lookup_keys(room_id: str) -> list[str]:
    """Generate normalized lookup keys stripping ``-B/-C/-D`` and ``(B)`` aliases."""
    upper = _normalize_whitespace(room_id).upper()
    candidates = [upper]
    # Normalize "R 201- B" -> "R-201-B" -> "R-201"
    compact_room = re.sub(r"^R\s+(\d)", r"R-\1", upper)
    compact_room = re.sub(r"\s*-\s*", "-", compact_room)
    candidates.append(compact_room)

    for item in list(candidates):
        stripped = re.sub(r"\s*\([BCD]\)$", "", item).strip()
        stripped = re.sub(r"\s+[BCD]$", "", stripped).strip()
        stripped = re.sub(r"-[BCD]$", "", stripped).strip()
        stripped = stripped.replace("CONFERENCE ROOM", "CR").replace("QUIET ROOM", "QR")
        candidates.append(stripped)
        candidates.append(stripped.rstrip("- "))

    deduped: list[str] = []
    for cand in candidates:
        if cand and cand not in deduped:
            deduped.append(cand)
    return deduped


def _resolve_room_attributes(room_id: str) -> tuple[RoomType, int]:
    """Resolve ``(RoomType, capacity)`` using verified UIT defaults + aliases."""
    keys = _room_lookup_keys(room_id)
    room_type: RoomType | None = None
    for key in keys:
        if key in UIT_ROOM_TYPE_DEFAULTS:
            room_type = RoomType(UIT_ROOM_TYPE_DEFAULTS[key])
            break

    if room_type is None:
        upper = keys[0]
        if any(tok in upper for tok in ("CL-", "CS LAB", "DS LAB", "FYP")):
            room_type = RoomType.COMPUTER_LAB
        elif any(
            tok in upper
            for tok in ("EL-", "EE LAB", "P LAB", "EM&D", "WORKSHOP", "MERL", "PE LAB")
        ):
            room_type = RoomType.HARDWARE_LAB
        elif "LAB" in upper:
            room_type = RoomType.COMPUTER_LAB
        elif "AUDI" in upper:
            room_type = RoomType.AUDITORIUM
        else:
            room_type = RoomType.LECTURE

    capacity: int | None = None
    for key in keys:
        if key in UIT_LAB_CAPACITIES:
            capacity = int(UIT_LAB_CAPACITIES[key])
            break

    if capacity is None:
        if room_type is RoomType.COMPUTER_LAB:
            capacity = DEFAULT_COMPUTER_LAB_CAPACITY
        elif room_type is RoomType.HARDWARE_LAB:
            capacity = DEFAULT_HARDWARE_LAB_CAPACITY
        elif room_type is RoomType.AUDITORIUM or keys[-1] == "LH":
            capacity = DEFAULT_LECTURE_HALL_CAPACITY
        else:
            capacity = DEFAULT_LECTURE_ROOM_CAPACITY

    return room_type, capacity


def _split_multi_offering_cell(joined: str) -> list[str]:
    """Split cells containing multiple term offering tags into individual segments."""
    matches = list(_TERM_OFFERING_RE.finditer(joined))
    if len(matches) <= 1:
        return [joined]

    segments: list[str] = []
    start_idx = 0
    for idx, match in enumerate(matches):
        if idx == len(matches) - 1:
            segments.append(joined[start_idx:].strip())
            break
        next_start = matches[idx + 1].start()
        tail_window = joined[match.start() : next_start]
        # Offering tags normally end with '-<4+ digits>' or '-<section>-<digits>'.
        end_m = re.search(r"-\d+\b", tail_window)
        if end_m is not None:
            cut_pos = match.start() + end_m.end()
        else:
            cut_pos = next_start
        seg = joined[start_idx:cut_pos].strip()
        if seg:
            segments.append(seg)
        start_idx = cut_pos
    return [seg for seg in segments if seg]


def _parse_cell_segment(
    segment: str,
    legend_entries: list[_LegendEntry],
    *,
    is_lab_slot: bool,
) -> list[dict[str, Any]]:
    """Parse one course offering segment from a UIT e-du Smartz grid cell."""
    m_off = _TERM_OFFERING_RE.search(segment)
    if m_off is not None:
        offering_tag = re.sub(r"\s*-\s*", "-", segment[m_off.start() :].strip())
        before_off = segment[: m_off.start()].strip()
    else:
        offering_tag = ""
        before_off = segment.strip()

    if not before_off:
        return []

    distinct_codes = sorted(
        {entry.code for entry in legend_entries if entry.code},
        key=len,
        reverse=True,
    )

    matched_code: str | None = None
    matched_title = ""
    rest = before_off

    for code in distinct_codes:
        escaped = "".join(re.escape(ch) + r"\s*" for ch in code).rstrip(r"\s*")
        pat = re.compile(r"\(\s*" + escaped + r"\s*\)", re.IGNORECASE)
        m_code = pat.search(before_off)
        if m_code is not None:
            matched_code = code
            matched_title = before_off[: m_code.start()].strip()
            rest = before_off[m_code.end() :].strip()
            while rest.startswith(")"):
                rest = rest[1:].strip()
            break

    if matched_code is None:
        m_fb = _FALLBACK_CODE_RE.search(before_off)
        if m_fb is not None:
            matched_code = _normalize_course_code(m_fb.group(1))
            matched_title = before_off[: m_fb.start()].strip()
            rest = before_off[m_fb.end() :].strip()
            while rest.startswith(")"):
                rest = rest[1:].strip()

    if not matched_code:
        return []

    matched_title = re.sub(r"[\(\s]+$", "", matched_title).strip()
    cell_indicates_practical = (
        is_lab_slot
        or "(P)" in matched_code
        or "(P)" in matched_title.upper()
    )

    # Resolve matching legend entry respecting Theory vs Practical disambiguation.
    matching_legends = [e for e in legend_entries if e.code == matched_code]
    chosen_legend: _LegendEntry | None = None
    if len(matching_legends) == 1:
        chosen_legend = matching_legends[0]
    elif len(matching_legends) > 1:
        for cand in matching_legends:
            if cand.is_practical == cell_indicates_practical:
                chosen_legend = cand
                break
        if chosen_legend is None:
            chosen_legend = matching_legends[0]

    # Parse "<Faculty Name> (<Initials>) <Room>" from rest.
    fac_name = ""
    fac_init = ""
    room_raw = ""

    if chosen_legend is not None and chosen_legend.faculty:
        m_lf = _FACULTY_PAIR_RE.match(chosen_legend.faculty)
        if m_lf is not None:
            lf_init = m_lf.group(2).strip()
            pat_init = re.compile(r"\(\s*" + re.escape(lf_init) + r"\s*\)", re.IGNORECASE)
            m_fi = pat_init.search(rest)
            if m_fi is not None:
                fac_name = rest[: m_fi.start()].strip()
                fac_init = m_fi.group(0).strip("() ").strip()
                room_raw = rest[m_fi.end() :].strip()

    if not fac_init:
        m_fi = _FIRST_PAREN_SPLIT_RE.match(rest)
        if m_fi is not None:
            fac_name = m_fi.group(1).strip()
            fac_init = m_fi.group(2).strip()
            room_raw = m_fi.group(3).strip()
        else:
            room_raw = rest.strip()

    # Back-fill faculty name/initials between legend and grid cell if either is blank.
    if chosen_legend is not None and chosen_legend.faculty:
        m_lf = _FACULTY_PAIR_RE.match(chosen_legend.faculty)
        if m_lf is not None:
            if not fac_name:
                fac_name = m_lf.group(1).strip()
            if not fac_init:
                fac_init = m_lf.group(2).strip()
        elif not fac_name:
            fac_name = chosen_legend.faculty

    if not fac_name and fac_init:
        fac_name = fac_init
    if not fac_init and fac_name:
        fac_init = fac_name

    # Strip any trailing "(P)"/"(T)" marker from title if left cleanly.
    title_clean = chosen_legend.name if (chosen_legend and chosen_legend.name) else matched_title
    title_clean = title_clean or matched_code
    is_practical = (
        chosen_legend.is_practical
        if chosen_legend is not None
        else cell_indicates_practical
    )
    c_hrs = chosen_legend.c_hrs if chosen_legend is not None else ""
    theory_credits, lab_credits = _parse_credit_hours(c_hrs, is_practical=is_practical)

    return [
        {
            "course_code": matched_code,
            "course_title": title_clean,
            "theory_credits": theory_credits,
            "lab_credits": lab_credits,
            "is_practical": is_practical,
            "faculty_name": _normalize_faculty_name(fac_name or "To Be Confirmed"),
            "faculty_initials": _normalize_initials(fac_init or "TBC"),
            "room_id": _clean_room_id(room_raw),
            "offering_tag": offering_tag,
        }
    ]


class EduSmartzPDFAdapter:
    """Pipe-and-filter adapter importing UIT ``e-du Smartz`` PDF timetables."""

    def __init__(self, validator: ConstraintValidator | None = None) -> None:
        if validator is not None and not isinstance(validator, ConstraintValidator):
            raise TypeError(
                "validator must be a ConstraintValidator or None, "
                f"got {type(validator).__name__}."
            )
        self._validator = validator or ConstraintValidator()

    def import_pdf(self, pdf_path: Path | str) -> PDFImportResult:
        """Import a single UIT ``e-du Smartz`` PDF file into domain objects."""
        target = self._validate_pdf_path(pdf_path)
        raw_pages, pages_parsed, pages_skipped, term_str, term_type = (
            self._extract_pdf_pages(target)
        )
        if pages_parsed == 0 or not raw_pages:
            raise PDFImportError(
                f"No parseable timetable grids found in PDF: {target}"
            )
        return self._build_result(
            raw_pages,
            pages_parsed=pages_parsed,
            pages_skipped=pages_skipped,
            term_str=term_str,
            term_type=term_type,
            timetable_id=f"tt-import-{target.stem}",
        )

    def import_directory(self, dir_path: Path | str) -> PDFImportResult:
        """Import and merge all ``.pdf`` files inside ``dir_path``."""
        if isinstance(dir_path, Path):
            target_dir = dir_path
        elif isinstance(dir_path, str) and dir_path.strip():
            target_dir = Path(dir_path.strip())
        else:
            raise PDFImportError("dir_path must be a non-empty Path or string.")

        if not target_dir.exists() or not target_dir.is_dir():
            raise PDFImportError(
                f"PDF directory does not exist or is not a directory: {target_dir}"
            )

        pdf_files = sorted(
            path
            for path in target_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".pdf"
        )
        if not pdf_files:
            raise PDFImportError(
                f"No .pdf files found in directory: {target_dir}"
            )

        combined_pages: list[dict[str, Any]] = []
        total_parsed = 0
        total_skipped = 0
        chosen_term = DEFAULT_TERM
        chosen_term_type = TermType.FALL

        for pdf_file in pdf_files:
            validated_file = self._validate_pdf_path(pdf_file)
            pages, parsed, skipped, term_str, term_type = self._extract_pdf_pages(
                validated_file
            )
            combined_pages.extend(pages)
            total_parsed += parsed
            total_skipped += skipped
            if term_str and chosen_term == DEFAULT_TERM:
                chosen_term = term_str
                chosen_term_type = term_type

        if total_parsed == 0 or not combined_pages:
            raise PDFImportError(
                f"No parseable timetable grids found across PDFs in {target_dir}"
            )

        return self._build_result(
            combined_pages,
            pages_parsed=total_parsed,
            pages_skipped=total_skipped,
            term_str=chosen_term,
            term_type=chosen_term_type,
            timetable_id=f"tt-import-dir-{target_dir.name}",
        )

    def _validate_pdf_path(self, pdf_path: Path | str) -> Path:
        if isinstance(pdf_path, Path):
            target = pdf_path
        elif isinstance(pdf_path, str) and pdf_path.strip():
            target = Path(pdf_path.strip())
        else:
            raise PDFImportError("pdf_path must be a non-empty Path or string.")

        if not target.exists():
            raise PDFImportError(f"PDF file does not exist: {target}")
        if target.is_dir():
            raise PDFImportError(f"PDF path is a directory: {target}")
        if target.suffix.lower() != ".pdf":
            raise PDFImportError(f"File does not have .pdf extension: {target}")

        try:
            with target.open("rb") as handle:
                header = handle.read(len(_PDF_MAGIC))
        except OSError as exc:
            raise PDFImportError(f"Failed to read PDF file {target}: {exc}") from exc

        if header != _PDF_MAGIC:
            raise PDFImportError(
                f"File is not a valid PDF (missing %PDF- header): {target}"
            )
        return target

    def _extract_pdf_pages(
        self,
        target: Path,
    ) -> tuple[list[dict[str, Any]], int, int, str, TermType]:
        pages_data: list[dict[str, Any]] = []
        pages_parsed = 0
        pages_skipped = 0
        detected_term = DEFAULT_TERM
        detected_term_type = TermType.FALL

        try:
            with pdfplumber.open(str(target)) as pdf:
                if not pdf.pages:
                    raise PDFImportError(f"PDF has zero pages: {target}")

                last_sec = ""
                for p_idx, page in enumerate(pdf.pages):
                    page_text = (page.extract_text() or "").strip()
                    tables = page.extract_tables() or []

                    if "records not found" in page_text.lower() and not tables:
                        pages_skipped += 1
                        continue
                    if not tables:
                        pages_skipped += 1
                        continue

                    term_title = ""
                    sec_title = ""
                    grid_table: list[list[str | None]] | None = None
                    legend_rows: list[list[str | None]] = []

                    for tbl in tables:
                        if not tbl or not tbl[0]:
                            continue
                        first_cell = _normalize_whitespace(tbl[0][0])
                        first_lower = first_cell.lower()
                        if first_lower.startswith("time table:"):
                            term_title = first_cell
                            if len(tbl) > 1 and tbl[1] and tbl[1][0]:
                                sec_title = _normalize_whitespace(tbl[1][0])
                        elif "period/time" in first_lower or "days" in first_lower:
                            grid_table = tbl
                        elif first_lower == "course no.":
                            legend_rows.extend(tbl[1:])
                        elif len(tbl[0]) == 5:
                            legend_rows.extend(tbl)

                    if term_title and detected_term == DEFAULT_TERM:
                        detected_term, detected_term_type = _parse_term(term_title)

                    if not sec_title and legend_rows and last_sec and pages_data:
                        pages_data[-1]["legend_rows"].extend(legend_rows)
                        continue

                    if grid_table is None:
                        pages_skipped += 1
                        continue

                    section_label = sec_title or f"{target.stem}-Page-{p_idx + 1}"
                    last_sec = section_label
                    pages_parsed += 1
                    pages_data.append(
                        {
                            "file": target.name,
                            "page": p_idx + 1,
                            "term": term_title,
                            "section": section_label,
                            "grid_table": grid_table,
                            "legend_rows": legend_rows,
                        }
                    )
        except PDFImportError:
            raise
        except Exception as exc:
            raise PDFImportError(
                f"Failed to parse PDF {target}: {exc}"
            ) from exc

        return pages_data, pages_parsed, pages_skipped, detected_term, detected_term_type

    def _build_result(
        self,
        raw_pages: list[dict[str, Any]],
        *,
        pages_parsed: int,
        pages_skipped: int,
        term_str: str,
        term_type: TermType,
        timetable_id: str,
    ) -> PDFImportResult:
        section_id_map: dict[str, str] = {}
        raw_sessions: list[_RawSession] = []
        used_days: set[str] = set()
        slots_by_id: dict[str, TimeSlot] = {}

        for page_rec in raw_pages:
            banner = str(page_rec["section"])
            section_id = _make_section_id(banner, section_id_map)
            semester, program, batch = _parse_section_banner(banner)
            legend_entries = self._parse_legend_rows(page_rec["legend_rows"])

            grid_table: list[list[str | None]] = page_rec["grid_table"]
            if not grid_table or len(grid_table) < 2:
                continue

            header = grid_table[0]
            col_slots: list[tuple[str, str, int, int, bool] | None] = []
            for ci in range(1, len(header)):
                parsed_tr = _parse_time_range(header[ci] or "")
                if parsed_tr is None:
                    col_slots.append(None)
                else:
                    s_str, e_str, s_min, e_min, dur = parsed_tr
                    col_slots.append((s_str, e_str, s_min, e_min, dur >= 120))

            for row in grid_table[1:]:
                if not row:
                    continue
                day = _normalize_day(row[0])
                if day is None:
                    continue
                used_days.add(day)
                day_code = _DAY_CODES[day]

                for ci in range(1, len(row)):
                    if ci - 1 >= len(col_slots):
                        continue
                    slot_meta = col_slots[ci - 1]
                    if slot_meta is None:
                        continue
                    cell_text = row[ci]
                    if not cell_text or not str(cell_text).strip():
                        continue

                    start_t, end_t, start_m, end_m, is_lab_slot = slot_meta
                    duration_min = int(end_m) - int(start_m)
                    slot_id = self._register_slot(
                        slots_by_id,
                        day=day,
                        day_code=day_code,
                        start_time=str(start_t),
                        end_time=str(end_t),
                        is_lab_slot=bool(is_lab_slot),
                    )

                    joined = _normalize_whitespace(str(cell_text))
                    for seg in _split_multi_offering_cell(joined):
                        parsed_items = _parse_cell_segment(
                            seg,
                            legend_entries,
                            is_lab_slot=bool(is_lab_slot),
                        )
                        for item in parsed_items:
                            is_ph = _is_placeholder_faculty(
                                str(item["faculty_initials"]),
                                str(item["faculty_name"]),
                            )
                            raw_sessions.append(
                                _RawSession(
                                    section_banner=banner,
                                    section_id=section_id,
                                    program=program,
                                    semester=semester,
                                    batch=batch,
                                    day=day,
                                    slot_id=slot_id,
                                    start_time=str(start_t),
                                    end_time=str(end_t),
                                    duration_minutes=duration_min,
                                    is_lab_slot=bool(is_lab_slot),
                                    course_code=str(item["course_code"]),
                                    course_title=str(item["course_title"]),
                                    theory_credits=int(item["theory_credits"]),
                                    lab_credits=int(item["lab_credits"]),
                                    is_practical=bool(item["is_practical"]),
                                    faculty_name=str(item["faculty_name"]),
                                    faculty_initials=str(item["faculty_initials"]),
                                    is_placeholder=is_ph,
                                    room_id=str(item["room_id"]),
                                    offering_tag=str(item["offering_tag"]),
                                )
                            )

        if not raw_sessions:
            raise PDFImportError("No timetable sessions could be extracted from PDF.")

        # Build canonical sections, classrooms, instructors, and disambiguated courses.
        sections: dict[str, StudentSection] = {}
        rooms_per_section: dict[str, list[str]] = {}
        for sess in raw_sessions:
            rooms_per_section.setdefault(sess.section_id, []).append(sess.room_id)

        classrooms: dict[str, Classroom] = {}
        for sess in raw_sessions:
            if sess.room_id not in classrooms:
                rtype, cap = _resolve_room_attributes(sess.room_id)
                classrooms[sess.room_id] = Classroom(
                    room_id=sess.room_id,
                    capacity=cap,
                    room_type=rtype,
                    name=sess.room_id,
                    building=DEFAULT_BUILDING,
                )

        for sess in raw_sessions:
            if sess.section_id not in sections:
                sec_caps = [
                    classrooms[rid].capacity
                    for rid in rooms_per_section.get(sess.section_id, ())
                    if rid in classrooms
                ]
                default_size = min([30, *sec_caps]) if sec_caps else 30
                sections[sess.section_id] = StudentSection(
                    section_id=sess.section_id,
                    name=sess.section_banner,
                    size=max(1, default_size),
                    program=sess.program,
                    semester=sess.semester,
                    batch=sess.batch,
                )

        all_slot_ids = list(slots_by_id.keys())
        instructors: dict[str, Instructor] = {}
        inst_lookup: dict[tuple[str, str], str] = {}
        init_to_keys: dict[str, list[tuple[str, str]]] = {}

        def _get_or_create_instructor(sess: _RawSession) -> str:
            norm_init = _normalize_initials(sess.faculty_initials)
            norm_name = _normalize_faculty_name(sess.faculty_name)
            name_key = norm_name.lower()

            # Check if we already have this (norm_init, name_key) or matching norm_init.
            exact_key = (norm_init, name_key)
            if exact_key in inst_lookup:
                return inst_lookup[exact_key]

            # Merge when initials match and either name is placeholder/empty/matching.
            for existing_key in init_to_keys.get(norm_init, ()):
                ex_name = existing_key[1]
                if (
                    ex_name == name_key
                    or ex_name == norm_init.lower()
                    or name_key == norm_init.lower()
                ):
                    inst_lookup[exact_key] = inst_lookup[existing_key]
                    return inst_lookup[existing_key]

            # Determine unique instructor_id.
            cand_id = norm_init or "TBC"
            if cand_id in instructors:
                idx = 2
                while f"{cand_id}-{idx}" in instructors:
                    idx += 1
                cand_id = f"{cand_id}-{idx}"

            inst_lookup[exact_key] = cand_id
            init_to_keys.setdefault(norm_init, []).append(exact_key)
            instructors[cand_id] = Instructor(
                instructor_id=cand_id,
                name=norm_name or cand_id,
                available_slot_ids=list(all_slot_ids),
                initials=norm_init,
                department="",
                preferred_slot_ids=[],
                is_placeholder=sess.is_placeholder,
            )
            return cand_id

        # Group sessions into offerings keyed by (section_id, course_code, is_practical).
        offering_sessions: dict[tuple[str, str, bool], list[_RawSession]] = {}
        for sess in raw_sessions:
            key = (sess.section_id, sess.course_code, sess.is_practical)
            offering_sessions.setdefault(key, []).append(sess)

        # Determine how many offerings share each course_code to scope IDs cleanly.
        code_to_keys: dict[str, set[tuple[str, str, bool]]] = {}
        for key in offering_sessions:
            code_to_keys.setdefault(key[1], set()).add(key)

        courses: dict[str, Course] = {}
        offering_course_ids: dict[tuple[str, str, bool], str] = {}
        for key, sess_list in offering_sessions.items():
            sec_id, code, is_prac = key
            siblings = code_to_keys[code]
            has_dual_kind_in_sec = any(
                k[0] == sec_id and k[2] != is_prac for k in siblings
            )
            multi_sec = len({k[0] for k in siblings}) > 1

            course_id = code
            if has_dual_kind_in_sec and is_prac:
                course_id = f"{code}-LAB"
            if multi_sec:
                course_id = f"{course_id}@{sec_id}"
            while course_id in courses:
                course_id = f"{course_id}-{len(courses) + 1}"

            offering_course_ids[key] = course_id
            rep = sess_list[0]
            inst_id = _get_or_create_instructor(rep)
            dur = (
                UIT_LAB_DURATION_MINUTES
                if is_prac
                else (rep.duration_minutes or UIT_LECTURE_DURATION_MINUTES)
            )
            courses[course_id] = Course(
                course_id=course_id,
                title=rep.course_title,
                instructor_id=inst_id,
                section_id=sec_id,
                weekly_sessions=max(1, len(sess_list)),
                requires_lab=is_prac,
                theory_credits=rep.theory_credits,
                lab_credits=rep.lab_credits,
                session_duration_minutes=dur,
            )

        entries: list[TimetableEntry] = []
        placeholder_warnings: list[Conflict] = []
        for idx, sess in enumerate(raw_sessions, start=1):
            c_id = offering_course_ids[(sess.section_id, sess.course_code, sess.is_practical)]
            inst_id = _get_or_create_instructor(sess)
            entry_id = f"IMP-{idx:04d}"
            entries.append(
                TimetableEntry(
                    entry_id=entry_id,
                    course_id=c_id,
                    instructor_id=inst_id,
                    room_id=sess.room_id,
                    section_id=sess.section_id,
                    slot_id=sess.slot_id,
                )
            )
            if sess.is_placeholder:
                placeholder_warnings.append(
                    Conflict(
                        constraint_id=CONSTRAINT_PLACEHOLDER_WARNING,
                        message=(
                            f"Imported entry {entry_id} ({c_id}) uses placeholder "
                            f"instructor {inst_id!r} ({sess.faculty_name})."
                        ),
                        entry_ids=(entry_id,),
                        severity=ConflictSeverity.WARNING,
                        details=(
                            ("instructor_id", inst_id),
                            ("course_id", c_id),
                        ),
                    )
                )

        active_days = set(DEFAULT_WORKING_DAYS) | used_days | {
            slot.day for slot in slots_by_id.values()
        }
        ordered_days = [day for day in WEEKDAYS_ORDER if day in active_days]

        dataset = ScheduleDataset(
            courses=courses,
            instructors=instructors,
            classrooms=classrooms,
            sections=sections,
            time_slots=slots_by_id,
            working_days=ordered_days,
            policy=SchedulePolicy(
                strict_lecture_room_separation=False,
                avoid_friday_jummah=True,
                treat_placeholder_faculty_as_warning=True,
                term_type=term_type,
            ),
        )
        timetable = Timetable(
            timetable_id=timetable_id,
            entries=entries,
            status=TimetableStatus.DRAFT,
            term=term_str,
            metadata={
                "source": "EduSmartzPDFAdapter",
                "pages_parsed": pages_parsed,
                "pages_skipped": pages_skipped,
            },
        )

        validated = self._validator.validate_timetable(timetable, dataset)
        errors = tuple(c for c in validated if c.is_error)
        validator_warnings = tuple(c for c in validated if c.is_warning)
        all_warnings = validator_warnings + tuple(placeholder_warnings)

        return PDFImportResult(
            dataset=dataset,
            timetable=timetable,
            conflicts=errors,
            warnings=all_warnings,
            pages_parsed=pages_parsed,
            pages_skipped=pages_skipped,
            sessions_imported=len(entries),
        )

    def _parse_legend_rows(
        self,
        rows: list[list[str | None]],
    ) -> list[_LegendEntry]:
        entries: list[_LegendEntry] = []
        cur_kind: str | None = None
        for row in rows:
            if not row:
                continue
            c0 = _normalize_whitespace(row[0])
            if not c0:
                continue
            if c0.lower() in ("theory", "lab", "practical", "laboratory"):
                cur_kind = c0
                continue
            if c0.lower() == "course no.":
                continue
            code = _normalize_course_code(c0)
            name = _normalize_whitespace(row[1]) if len(row) > 1 else ""
            chrs = _normalize_whitespace(row[2]) if len(row) > 2 else ""
            ltype = _normalize_whitespace(row[3]) if len(row) > 3 else ""
            fac = _normalize_whitespace(row[4]) if len(row) > 4 else ""
            is_prac = _infer_is_practical(code, chrs, ltype, cur_kind)
            entries.append(
                _LegendEntry(
                    code=code,
                    raw_code=c0,
                    name=name,
                    c_hrs=chrs,
                    lec_practical=ltype,
                    is_practical=is_prac,
                    faculty=fac,
                )
            )
        return entries

    def _register_slot(
        self,
        slots_by_id: dict[str, TimeSlot],
        *,
        day: str,
        day_code: str,
        start_time: str,
        end_time: str,
        is_lab_slot: bool,
    ) -> str:
        start_nodash = start_time.replace(":", "")
        end_nodash = end_time.replace(":", "")
        base_id = (
            f"{day_code}_{start_nodash}_LAB"
            if is_lab_slot
            else f"{day_code}_{start_nodash}"
        )
        candidate = base_id
        existing = slots_by_id.get(candidate)
        if existing is not None and (
            existing.start_time != start_time
            or existing.end_time != end_time
            or existing.day != day
        ):
            candidate = f"{day_code}_{start_nodash}_{end_nodash}"
        if candidate not in slots_by_id:
            slots_by_id[candidate] = TimeSlot(
                slot_id=candidate,
                day=day,
                start_time=start_time,
                end_time=end_time,
                is_lab_slot=is_lab_slot,
            )
        return candidate


__all__ = [
    "EduSmartzPDFAdapter",
    "PDFImportResult",
]
