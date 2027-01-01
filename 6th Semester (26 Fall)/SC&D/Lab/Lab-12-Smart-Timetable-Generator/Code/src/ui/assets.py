"""Embedded UIT University crest SVG & vector UI icons (100% offline)."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from src.models.config import UIT_BRAND_COLORS

UIT_CREST_SVG: str = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
  <defs>
    <linearGradient id="uitShieldGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{UIT_BRAND_COLORS['primary_blue']}"/>
      <stop offset="100%" stop-color="{UIT_BRAND_COLORS['deep_blue']}"/>
    </linearGradient>
  </defs>
  <path d="M16 14 H104 V62 C104 90 60 110 60 110 C60 110 16 90 16 62 Z"
        fill="url(#uitShieldGrad)" stroke="{UIT_BRAND_COLORS['gold']}" stroke-width="4"/>
  <path d="M26 24 H94 V60 C94 82 60 99 60 99 C60 99 26 82 26 60 Z"
        fill="none" stroke="#FFFFFF" stroke-width="1.5" opacity="0.45"/>
  <rect x="28" y="32" width="64" height="10" rx="2" fill="{UIT_BRAND_COLORS['crimson']}"/>
  <text x="60" y="65" text-anchor="middle" font-family="sans-serif"
        font-size="22" font-weight="bold" fill="#FFFFFF">UITU</text>
  <text x="60" y="83" text-anchor="middle" font-family="sans-serif"
        font-size="9" font-weight="bold" fill="{UIT_BRAND_COLORS['gold']}">FALL 2026</text>
</svg>
"""


def render_svg_pixmap(svg_data: str, width: int = 44, height: int = 44) -> QPixmap:
    """Render an inline SVG string into a ``QPixmap`` with zero network calls."""
    w = max(1, int(width))
    h = max(1, int(height))
    pixmap = QPixmap(w, h)
    pixmap.fill(Qt.GlobalColor.transparent)

    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        QSvgRenderer = None  # type: ignore[assignment,misc]

    if QSvgRenderer is not None:
        renderer = QSvgRenderer(QByteArray(svg_data.encode("utf-8")))
        if renderer.isValid():
            painter = QPainter(pixmap)
            renderer.render(painter, QRectF(0, 0, float(w), float(h)))
            painter.end()
            return pixmap

    painter = QPainter(pixmap)
    painter.fillRect(0, 0, w, h, QColor(UIT_BRAND_COLORS["primary_blue"]))
    painter.setPen(QColor(UIT_BRAND_COLORS["gold"]))
    painter.drawRect(1, 1, w - 2, h - 2)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "UITU")
    painter.end()
    return pixmap


def render_svg_icon(svg_data: str, size: int = 24) -> QIcon:
    """Wrap an inline SVG string as a ``QIcon``."""
    return QIcon(render_svg_pixmap(svg_data, size, size))


__all__ = [
    "UIT_CREST_SVG",
    "render_svg_icon",
    "render_svg_pixmap",
]
