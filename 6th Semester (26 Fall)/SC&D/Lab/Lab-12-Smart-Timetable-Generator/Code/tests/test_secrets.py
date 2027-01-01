"""Black-box acceptance and regression tests for ``src.ai.secrets_manager``.

Verifies ``SecretManager`` resolution priority (env > ``.env`` > ``0o600``
config JSON), blank/corrupt input handling, atomic ``0o600`` persistence and
cleanup, and ``redact_secrets`` across query strings, headers, multiline logs,
and ``extra_secrets`` using only runtime-constructed dummy tokens.
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from src.ai.secrets_manager import SecretManager
from src.models import GEMINI_API_KEY_ENV_VAR


def _make_dummy_aiza_key(suffix: str = "TestToken1234567890") -> str:
    """Construct a synthetic API key format only at runtime."""
    return "".join(["AI", "za", "Sy", suffix])


def _make_dummy_aq_token(suffix: str = "TestOAuthToken987654") -> str:
    """Construct a synthetic OAuth token format only at runtime."""
    return "".join(["AQ.", "Ab8", suffix])


def _make_dummy_key(tag: str = "123") -> str:
    """Construct a generic non-live dummy API key at runtime."""
    return "_".join(["DUMMY", "TEST", "KEY", tag])


class TestSecretManagerResolutionPriority(unittest.TestCase):
    """Verify layered key lookup priority and resilient parsing."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.env_file = self.tmp_dir / ".env"
        self.config_path = self.tmp_dir / "config" / "secrets.json"
        self.secrets = SecretManager()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_priority_env_over_dotenv_over_config_json(self) -> None:
        env_key = _make_dummy_key("ENV")
        dotenv_key = _make_dummy_key("DOTENV")
        cfg_key = _make_dummy_key("CONFIG")

        self.env_file.write_text(
            f'{GEMINI_API_KEY_ENV_VAR}="{dotenv_key}"\n',
            encoding="utf-8",
        )
        self.secrets.save_gemini_api_key(cfg_key, config_path=self.config_path)

        # 1. All three present -> env wins (trimmed)
        with patch.dict(
            os.environ,
            {GEMINI_API_KEY_ENV_VAR: f"  {env_key}  "},
            clear=False,
        ):
            self.assertEqual(
                self.secrets.get_gemini_api_key(
                    env_file=self.env_file,
                    config_path=self.config_path,
                ),
                env_key,
            )

        # 2. Blank env -> .env wins
        with patch.dict(os.environ, {GEMINI_API_KEY_ENV_VAR: "   "}, clear=False):
            self.assertEqual(
                self.secrets.get_gemini_api_key(
                    env_file=self.env_file,
                    config_path=self.config_path,
                ),
                dotenv_key,
            )

        # 3. Missing env & blank .env -> config JSON wins
        self.env_file.write_text(
            f"# comment\n{GEMINI_API_KEY_ENV_VAR}=   \n",
            encoding="utf-8",
        )
        clean_env = {k: v for k, v in os.environ.items() if k != GEMINI_API_KEY_ENV_VAR}
        with patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(
                self.secrets.get_gemini_api_key(
                    env_file=self.env_file,
                    config_path=self.config_path,
                ),
                cfg_key,
            )

    def test_dotenv_parsing_handles_comments_quotes_and_noise(self) -> None:
        dotenv_key = _make_dummy_key("QUOTED")
        self.env_file.write_text(
            "\n".join(
                [
                    "# Header comment",
                    "   # Indented comment",
                    "INVALID_LINE_WITHOUT_EQUALS",
                    "OTHER_VAR=ignored",
                    f"  {GEMINI_API_KEY_ENV_VAR} = '{dotenv_key}'  ",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        clean_env = {k: v for k, v in os.environ.items() if k != GEMINI_API_KEY_ENV_VAR}
        with patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(
                self.secrets.get_gemini_api_key(
                    env_file=self.env_file,
                    config_path=self.config_path,
                ),
                dotenv_key,
            )

    def test_corrupt_or_non_mapping_config_json_returns_none_gracefully(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k != GEMINI_API_KEY_ENV_VAR}
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        missing_env = self.tmp_dir / "does_not_exist.env"

        for bad_payload in ("{not valid json", "[]", '"just a string"', '{"gemini_api_key": "  "}'):
            self.config_path.write_text(bad_payload, encoding="utf-8")
            with patch.dict(os.environ, clean_env, clear=True):
                self.assertIsNone(
                    self.secrets.get_gemini_api_key(
                        env_file=missing_env,
                        config_path=self.config_path,
                    )
                )


class TestSecretManagerSaveAndClear(unittest.TestCase):
    """Verify atomic 0o600 persistence, validation, and clearing."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.config_path = self.tmp_dir / "nested" / "secrets.json"
        self.missing_env = self.tmp_dir / "absent.env"
        self.secrets = SecretManager()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_save_rejects_blank_key(self) -> None:
        for bad_key in ("", "   ", "\t\n"):
            with self.assertRaises(ValueError):
                self.secrets.save_gemini_api_key(bad_key, config_path=self.config_path)
        self.assertFalse(self.config_path.exists())

    def test_save_atomic_permissions_and_overwrite_and_clear(self) -> None:
        first_key = _make_dummy_key("FIRST")
        second_key = _make_dummy_key("SECOND")

        written_path = self.secrets.save_gemini_api_key(
            f"  {first_key}  ",
            config_path=self.config_path,
        )
        self.assertEqual(written_path, self.config_path)
        self.assertTrue(self.config_path.is_file())

        # No stray temporary files left behind
        sibling_names = [p.name for p in self.config_path.parent.iterdir()]
        self.assertEqual(sibling_names, [self.config_path.name])

        if os.name == "posix":
            file_mode = stat.S_IMODE(self.config_path.stat().st_mode)
            dir_mode = stat.S_IMODE(self.config_path.parent.stat().st_mode)
            self.assertEqual(file_mode, 0o600)
            self.assertEqual(dir_mode, 0o700)

        clean_env = {k: v for k, v in os.environ.items() if k != GEMINI_API_KEY_ENV_VAR}
        with patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(
                self.secrets.get_gemini_api_key(
                    env_file=self.missing_env,
                    config_path=self.config_path,
                ),
                first_key,
            )

            # Overwrite updates cleanly
            self.secrets.save_gemini_api_key(second_key, config_path=self.config_path)
            self.assertEqual(
                self.secrets.get_gemini_api_key(
                    env_file=self.missing_env,
                    config_path=self.config_path,
                ),
                second_key,
            )
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)

            # Clear removes stored key
            self.secrets.clear_gemini_api_key(config_path=self.config_path)
            self.assertIsNone(
                self.secrets.get_gemini_api_key(
                    env_file=self.missing_env,
                    config_path=self.config_path,
                )
            )

            # Clearing again when already absent is a safe no-op
            self.secrets.clear_gemini_api_key(config_path=self.config_path)


class TestSecretRedaction(unittest.TestCase):
    """Verify ``redact_secrets`` scrubs tokens, headers, queries, and extras."""

    def test_redacts_tokens_headers_queries_multiline_and_extra_secrets(self) -> None:
        secrets = SecretManager()
        aiza_tok = _make_dummy_aiza_key("AbCdEf1234567890")
        aq_tok = _make_dummy_aq_token("XyZ987654321")
        extra_secret = _make_dummy_key("CUSTOM_SECRET_999")
        header_secret = _make_dummy_key("HEADER_VAL_42")
        query_secret_1 = _make_dummy_key("QUERY_FIRST")
        query_secret_2 = _make_dummy_key("QUERY_SECOND")

        raw_log = "\n".join(
            [
                f"Token A: {aiza_tok}",
                f"Token B: {aq_tok}",
                f"Header1: x-goog-api-key: {header_secret}",
                f"Header2: X-Goog-Api-Key={header_secret}",
                f"URL1: https://example.test/v1?key={query_secret_1}",
                f"URL2: https://example.test/v1?alt=json&key={query_secret_2}&mode=fast",
                f"Custom: using secret {extra_secret} on line 7",
                "Safe line: timetable entry E-1 moved to Monday 08:30",
            ]
        )

        sanitized = secrets.redact_secrets(
            raw_log,
            extra_secrets=["", "   ", extra_secret],
        )

        for secret in (
            aiza_tok,
            aq_tok,
            extra_secret,
            header_secret,
            query_secret_1,
            query_secret_2,
        ):
            self.assertNotIn(secret, sanitized)

        self.assertIn("[REDACTED]", sanitized)
        self.assertIn("Safe line: timetable entry E-1 moved to Monday 08:30", sanitized)
        self.assertIn("alt=json&key=[REDACTED]&mode=fast", sanitized)

    def test_redact_empty_text_and_clean_text_unchanged(self) -> None:
        secrets = SecretManager()
        self.assertEqual(secrets.redact_secrets(""), "")
        clean = "Valid schedule for BSSE-5A on Monday."
        self.assertEqual(secrets.redact_secrets(clean), clean)


if __name__ == "__main__":
    unittest.main()
