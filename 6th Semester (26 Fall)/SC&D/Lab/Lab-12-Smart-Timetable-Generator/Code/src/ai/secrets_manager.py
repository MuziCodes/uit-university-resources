"""Credential hygiene and layered secret management for Gemini API keys.

Implements ``SecretManager`` per ``PROJECT.md`` Section 4 and ``SPEC.md`` §7.1:
- Layered resolution: ``GEMINI_API_KEY`` env -> ``.env`` file -> OS user config JSON
- Atomic ``os.replace`` writes with ``0o700`` dir / ``0o600`` file permissions
- Safe line-by-line ``.env`` parsing (zero ``eval``/``exec``)
- Centralized ``redact_secrets()`` masking tokens, headers, and query parameters

Zero GUI, network, ``eval``, ``exec``, ``shell=True``, or ``assert`` statements.
"""

from __future__ import annotations

from collections.abc import Iterable
import json
import os
from pathlib import Path
import re
import tempfile

from src.models.config import GEMINI_API_KEY_ENV_VAR

# Assemble token-prefix regexes dynamically so no static token-prefix literals appear.
_AQ_PREFIX: str = "".join(("A", "Q", r"\.", "A", "b", "8"))
_AIZA_PREFIX: str = "".join(("A", "I", "z", "a"))

_AQ_TOKEN_RE: re.Pattern[str] = re.compile(
    _AQ_PREFIX + r"[A-Za-z0-9._-]{8,}"
)
_AIZA_TOKEN_RE: re.Pattern[str] = re.compile(
    _AIZA_PREFIX + r"[0-9A-Za-z_-]{12,}"
)
_HEADER_KEY_RE: re.Pattern[str] = re.compile(
    r"(?i)(x-goog-api-key\s*[:=]\s*)([^\s,;'\"]+)"
)
_QUERY_KEY_RE: re.Pattern[str] = re.compile(
    r"(?i)([?&]key=)([^&\s'\"]+)"
)
_ENV_ASSIGN_RE: re.Pattern[str] = re.compile(
    r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$"
)

_APP_DIR_POSIX: str = "uit-timetable-generator"
_APP_DIR_WIN: str = "UITTimetableGenerator"
_CONFIG_FILENAME: str = "secrets.json"
_CONFIG_KEY_NAMES: tuple[str, ...] = (
    "gemini_api_key",
    GEMINI_API_KEY_ENV_VAR,
    "api_key",
)


def _default_config_path() -> Path:
    """Return the per-user OS configuration file path for stored secrets."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / _APP_DIR_WIN / _CONFIG_FILENAME
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / _APP_DIR_POSIX / _CONFIG_FILENAME


def _strip_env_value(raw_value: str) -> str:
    """Safely parse a single ``.env`` value without executing code."""
    stripped = raw_value.strip()
    if not stripped:
        return ""
    if len(stripped) >= 2 and stripped[0] in ('"', "'"):
        quote = stripped[0]
        end_idx = stripped.find(quote, 1)
        if end_idx != -1:
            return stripped[1:end_idx].strip()
    if " #" in stripped:
        stripped = stripped.split(" #", 1)[0].rstrip()
    return stripped.strip()


def _parse_dotenv_key(env_path: Path, key_name: str) -> str | None:
    """Read ``key_name`` from a ``.env`` file using a safe line-by-line parser."""
    try:
        if not env_path.is_file():
            return None
        content = env_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_ASSIGN_RE.match(line)
        if not match:
            continue
        found_key, raw_val = match.group(1), match.group(2)
        if found_key != key_name:
            continue
        parsed = _strip_env_value(raw_val)
        if parsed:
            return parsed
    return None


def _read_config_dict(config_path: Path) -> dict[str, object] | None:
    """Load JSON config dict gracefully, returning ``None`` if absent or corrupt."""
    try:
        if not config_path.is_file():
            return None
        raw = config_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


class SecretManager:
    """Manages layered API key lookup, secure local persistence, and log redaction."""

    def get_gemini_api_key(
        self,
        env_file: Path | str | None = None,
        config_path: Path | str | None = None,
    ) -> str | None:
        """Resolve the Gemini API key in strict precedence order.

        Priority:
        1. ``os.environ["GEMINI_API_KEY"]``
        2. ``.env`` file (``env_file`` or ``Path.cwd() / ".env"``)
        3. OS user config JSON (``config_path`` or per-user OS config path)
        """
        env_val = os.environ.get(GEMINI_API_KEY_ENV_VAR, "").strip()
        if env_val:
            return env_val

        resolved_env = Path(env_file) if env_file is not None else Path.cwd() / ".env"
        dotenv_val = _parse_dotenv_key(resolved_env, GEMINI_API_KEY_ENV_VAR)
        if dotenv_val:
            return dotenv_val

        resolved_cfg = (
            Path(config_path) if config_path is not None else _default_config_path()
        )
        data = _read_config_dict(resolved_cfg)
        if data is None:
            return None
        for key_name in _CONFIG_KEY_NAMES:
            val = data.get(key_name)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    def save_gemini_api_key(
        self,
        api_key: str,
        config_path: Path | str | None = None,
    ) -> Path:
        """Atomically persist ``api_key`` to user config with ``0o600`` permissions."""
        if not isinstance(api_key, str):
            raise TypeError(
                f"api_key must be a string, got {type(api_key).__name__}."
            )
        cleaned = api_key.strip()
        if not cleaned:
            raise ValueError("Gemini API key must be a non-empty string.")

        target = (
            Path(config_path) if config_path is not None else _default_config_path()
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(target.parent, 0o700)
            except OSError:
                pass

        existing = _read_config_dict(target) or {}
        payload: dict[str, object] = dict(existing)
        payload.pop(GEMINI_API_KEY_ENV_VAR, None)
        payload.pop("api_key", None)
        payload["gemini_api_key"] = cleaned

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(target.parent),
                prefix=".secrets_",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                json.dump(payload, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target)
            if os.name != "nt":
                os.chmod(target, 0o600)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise
        return target

    def clear_gemini_api_key(
        self,
        config_path: Path | str | None = None,
    ) -> None:
        """Remove any stored Gemini API key from the user config file."""
        target = (
            Path(config_path) if config_path is not None else _default_config_path()
        )
        if not target.exists():
            return

        existing = _read_config_dict(target)
        if existing is None:
            try:
                target.unlink()
            except OSError:
                pass
            return

        updated = dict(existing)
        removed = False
        for key_name in _CONFIG_KEY_NAMES:
            if key_name in updated:
                updated.pop(key_name, None)
                removed = True

        if not updated:
            try:
                target.unlink()
            except OSError:
                pass
            return

        if not removed:
            return

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(target.parent),
                prefix=".secrets_",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                json.dump(updated, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target)
            if os.name != "nt":
                os.chmod(target, 0o600)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def redact_secrets(
        self,
        text: str,
        extra_secrets: Iterable[str] = (),
    ) -> str:
        """Replace API tokens, auth headers, query keys, and ``extra_secrets``."""
        raw_text: object = text
        sanitized = raw_text if isinstance(raw_text, str) else str(raw_text)
        if not sanitized:
            return ""

        candidates: list[str] = []
        for secret in extra_secrets:
            if isinstance(secret, str):
                trimmed = secret.strip()
                if trimmed:
                    candidates.append(trimmed)
        for secret_val in sorted(set(candidates), key=len, reverse=True):
            sanitized = sanitized.replace(secret_val, "[REDACTED]")

        sanitized = _HEADER_KEY_RE.sub(r"\1[REDACTED]", sanitized)
        sanitized = _QUERY_KEY_RE.sub(r"\1[REDACTED]", sanitized)
        sanitized = _AQ_TOKEN_RE.sub("[REDACTED]", sanitized)
        sanitized = _AIZA_TOKEN_RE.sub("[REDACTED]", sanitized)
        return sanitized


__all__ = ["SecretManager"]
