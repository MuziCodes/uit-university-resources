"""AI Enhancement & Secret Hygiene Layer (Gemini REST + Deterministic Fallback)."""

from __future__ import annotations

from .assistant import AIReviewResult, AITimetableService
from .providers import (
    AIProvider,
    GeminiAIProvider,
    LocalAIProvider,
    LocalDeterministicAIProvider,
)
from .secrets_manager import SecretManager

__all__ = [
    "AIProvider",
    "AIReviewResult",
    "AITimetableService",
    "GeminiAIProvider",
    "LocalAIProvider",
    "LocalDeterministicAIProvider",
    "SecretManager",
]
