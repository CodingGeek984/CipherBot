"""Structured logging with user_id context and automatic secret redaction."""

from __future__ import annotations

from contextvars import ContextVar
import logging
import re
from urllib.parse import urlsplit

current_user_id: ContextVar[int | None] = ContextVar("current_user_id", default=None)


class UserContextFilter(logging.Filter):
    """Inject current Telegram user_id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        uid = current_user_id.get()
        record.user_id = str(uid) if uid is not None else "-"
        return True


class SecretRedactingFilter(logging.Filter):
    """Mask BOT_TOKEN, DB passwords, and bearer/token patterns from all log output."""

    _URL_PASS_RE = re.compile(r"(postgresql(?:\+\w+)?://[^:\s]+:)([^@\s]+)(@)")
    _TG_TOKEN_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b")

    def __init__(self, secrets: list[str] | None = None) -> None:
        super().__init__()
        self._secrets = [s for s in (secrets or []) if s and len(s) >= 4]

    def _scrub(self, text: str) -> str:
        result = text
        for secret in self._secrets:
            if secret in result:
                result = result.replace(secret, "***REDACTED***")
        result = self._URL_PASS_RE.sub(r"\1***REDACTED***\3", result)
        result = self._TG_TOKEN_RE.sub("***BOT_TOKEN***", result)
        return result

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._scrub(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: self._scrub(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    self._scrub(a) if isinstance(a, str) else a for a in record.args
                )
        if record.exc_text:
            record.exc_text = self._scrub(record.exc_text)
        return True


def extract_secrets_from_settings(bot_token: str, database_url: str) -> list[str]:
    """Collect sensitive values from settings for log redaction."""
    secrets: list[str] = []
    if bot_token and bot_token != "REPLACE_WITH_YOUR_BOT_TOKEN":
        secrets.append(bot_token)
    parsed = urlsplit(database_url)
    if parsed.password and parsed.password != "<PASSWORD>":
        secrets.append(parsed.password)
    return secrets


def configure_logging(
    level_name: str,
    *,
    bot_token: str = "",
    database_url: str = "",
) -> None:
    """Configure structured logging with user_id context and secret redaction."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)

    secrets = extract_secrets_from_settings(bot_token, database_url)
    user_filter = UserContextFilter()
    secret_filter = SecretRedactingFilter(secrets)

    if not root.handlers:
        handler = logging.StreamHandler()
        root.addHandler(handler)

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | user=%(user_id)s | %(message)s"
    )
    for handler in root.handlers:
        handler.setFormatter(formatter)
        handler.filters = [
            f
            for f in handler.filters
            if not isinstance(f, (UserContextFilter, SecretRedactingFilter))
        ]
        handler.addFilter(user_filter)
        handler.addFilter(secret_filter)
