"""UIT University & eDU SMARTZ Light/Dark QSS theme builder (Lab 10)."""

from __future__ import annotations

from typing import Literal

from PySide6.QtWidgets import QApplication, QWidget

from src.models.config import EDUSMARTZ_COLORS, UIT_BRAND_COLORS

ThemeName = Literal["light", "dark"]
VALID_THEMES: tuple[str, ...] = ("light", "dark")


def normalize_theme(theme: str) -> ThemeName:
    """Validate and normalize theme name to ``'light'`` or ``'dark'``."""
    if not isinstance(theme, str):
        raise TypeError(f"theme must be a str, got {type(theme).__name__}.")
    cleaned = theme.strip().lower()
    if cleaned == "light":
        return "light"
    if cleaned == "dark":
        return "dark"
    raise ValueError(
        f"Invalid theme {theme!r}. Expected one of {VALID_THEMES}."
    )


def build_stylesheet(theme: str = "light") -> str:
    """Generate an authentic UIT University + eDU SMARTZ QSS stylesheet."""
    mode = normalize_theme(theme)
    primary_blue = UIT_BRAND_COLORS["primary_blue"]
    deep_blue = UIT_BRAND_COLORS["deep_blue"]
    crimson = UIT_BRAND_COLORS["crimson"]
    gold = UIT_BRAND_COLORS["gold"]

    edu_primary = EDUSMARTZ_COLORS["primary"]
    edu_primary_hover = EDUSMARTZ_COLORS["primary_hover"]
    edu_success = EDUSMARTZ_COLORS["success"]
    edu_danger = EDUSMARTZ_COLORS["danger"]
    edu_warning = EDUSMARTZ_COLORS["warning"]
    edu_info = EDUSMARTZ_COLORS["info"]

    if mode == "dark":
        canvas_bg = EDUSMARTZ_COLORS["canvas_dark"]
        surface_bg = EDUSMARTZ_COLORS["surface_dark"]
        surface_alt = EDUSMARTZ_COLORS["surface_alt_dark"]
        border_col = EDUSMARTZ_COLORS["border_dark"]
        text_primary = EDUSMARTZ_COLORS["text_body_dark"]
        text_muted = EDUSMARTZ_COLORS["text_muted_dark"]
        header_bg = deep_blue
        table_alt = "#232536"
        input_bg = "#25273A"
    else:
        canvas_bg = EDUSMARTZ_COLORS["canvas_light"]
        surface_bg = EDUSMARTZ_COLORS["surface_light"]
        surface_alt = EDUSMARTZ_COLORS["surface_alt_light"]
        border_col = EDUSMARTZ_COLORS["border_light"]
        text_primary = EDUSMARTZ_COLORS["text_dark"]
        text_muted = EDUSMARTZ_COLORS["text_muted_light"]
        header_bg = primary_blue
        table_alt = "#F9FAFC"
        input_bg = "#FFFFFF"

    return f"""
/* UIT University Smart Timetable Generator ({mode.upper()} THEME) */
/* UIT: {primary_blue} {deep_blue} {crimson} {gold} */
/* eDU SMARTZ: {edu_primary} {edu_success} {edu_danger} {edu_warning} */

QMainWindow, QDialog {{
    background-color: {canvas_bg};
    color: {text_primary};
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 10pt;
}}

QWidget {{
    color: {text_primary};
}}

QFrame#header_banner {{
    background-color: {header_bg};
    border-bottom: 3px solid {gold};
    border-radius: 6px;
}}

QFrame#header_banner QLabel {{
    color: #FFFFFF;
    background: transparent;
}}

QFrame#card_panel, QGroupBox {{
    background-color: {surface_bg};
    border: 1px solid {border_col};
    border-radius: 6px;
}}

QGroupBox {{
    margin-top: 12px;
    padding-top: 14px;
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: {edu_primary if mode == "dark" else primary_blue};
}}

QTabWidget::pane {{
    border: 1px solid {border_col};
    background-color: {surface_bg};
    border-radius: 6px;
}}

QTabBar::tab {{
    background-color: {surface_alt};
    color: {text_muted};
    border: 1px solid {border_col};
    border-bottom: none;
    padding: 7px 14px;
    margin-right: 3px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: {primary_blue};
    color: #FFFFFF;
    border-color: {primary_blue};
}}

QPushButton {{
    background-color: {surface_alt};
    color: {text_primary};
    border: 1px solid {border_col};
    border-radius: 5px;
    padding: 6px 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    border-color: {edu_primary};
    background-color: {surface_bg};
}}

QPushButton:disabled {{
    background-color: {surface_alt};
    color: {text_muted};
    border-color: {border_col};
}}

QPushButton#btn_generate:disabled,
QPushButton#btn_ai_confirm:disabled,
QPushButton#btn_ai_reject:disabled,
QPushButton#btn_ai_propose:disabled,
QPushButton#btn_ai_generate:disabled,
QPushButton#btn_ai_optimize:disabled,
QPushButton#btn_save:disabled {{
    background-color: {surface_alt};
    color: {text_muted};
    border: 1px solid {border_col};
}}

QPushButton#btn_generate,
QPushButton#btn_ai_confirm {{
    background-color: {edu_success};
    color: #FFFFFF;
    border: 1px solid {edu_success};
}}

QPushButton#btn_generate:hover,
QPushButton#btn_ai_confirm:hover {{
    background-color: #16A8A1;
}}

QPushButton#btn_ai_propose,
QPushButton#btn_ai_generate,
QPushButton#btn_save {{
    background-color: {edu_primary};
    color: #FFFFFF;
    border: 1px solid {edu_primary};
}}

QPushButton#btn_ai_propose:hover,
QPushButton#btn_ai_generate:hover,
QPushButton#btn_save:hover {{
    background-color: {edu_primary_hover};
}}

QPushButton#btn_ai_optimize {{
    background-color: {edu_info};
    color: #FFFFFF;
    border: 1px solid {edu_info};
}}

QPushButton#btn_ai_reject {{
    background-color: {crimson};
    color: #FFFFFF;
    border: 1px solid {crimson};
}}

QPushButton#btn_ai_reject:hover {{
    background-color: {edu_danger};
}}

QComboBox, QLineEdit, QSpinBox, QPlainTextEdit, QTextEdit, QListWidget {{
    background-color: {input_bg};
    color: {text_primary};
    border: 1px solid {border_col};
    border-radius: 5px;
    padding: 5px 8px;
}}

QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid {edu_primary};
}}

QTableWidget {{
    background-color: {surface_bg};
    alternate-background-color: {table_alt};
    color: {text_primary};
    gridline-color: {border_col};
    border: 1px solid {border_col};
    border-radius: 5px;
    selection-background-color: {edu_primary};
    selection-color: #FFFFFF;
}}

QHeaderView {{
    background-color: {surface_bg};
}}

QHeaderView::section {{
    background-color: {deep_blue};
    color: #FFFFFF;
    padding: 6px;
    border: 1px solid {primary_blue};
    font-weight: 700;
}}

QTableCornerButton::section {{
    background-color: {deep_blue};
    border: 1px solid {primary_blue};
}}

QLabel#status_badge {{
    border-radius: 10px;
    padding: 4px 12px;
    font-weight: 700;
    color: #FFFFFF;
    background-color: {edu_warning};
}}

QLabel#status_badge[status="approved"] {{
    background-color: {edu_success};
    color: #FFFFFF;
}}

QLabel#status_badge[status="draft"] {{
    background-color: {edu_primary};
    color: #FFFFFF;
}}

QLabel#status_badge[status="invalid"] {{
    background-color: {edu_danger};
    color: #FFFFFF;
}}
"""


def apply_theme(target: QWidget | QApplication, theme: str = "light") -> ThemeName:
    """Apply the normalized UIT Light/Dark QSS theme to ``target``."""
    mode = normalize_theme(theme)
    qss = build_stylesheet(mode)
    target.setStyleSheet(qss)
    return mode


__all__ = [
    "ThemeName",
    "VALID_THEMES",
    "apply_theme",
    "build_stylesheet",
    "normalize_theme",
]
