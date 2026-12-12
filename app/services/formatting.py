"""Text formatting, HTML escaping, integer parsing, Russian pluralization, and progress bars."""

from __future__ import annotations

import html

TELEGRAM_MAX_TEXT_LEN = 4096
TELEGRAM_SAFE_TEXT_LEN = 4000
TELEGRAM_CALLBACK_ANSWER_MAX_LEN = 190

MAX_TASK_LEN = 500
MAX_INBOX_LEN = 1000
MAX_CHALLENGE_TITLE_LEN = 120
MAX_TEMPLATE_TITLE_LEN = 120
MAX_REFLECTION_LEN = 2000


def paginate_items(
    items: list, page: int, page_size: int = 8
) -> tuple[list, int, int]:
    """Slice a list into a 1-indexed page. Returns (page_items, safe_page, total_pages)."""
    total_pages = max(1, (len(items) + page_size - 1) // page_size)
    safe_page = max(1, min(page, total_pages))
    start = (safe_page - 1) * page_size
    return items[start : start + page_size], safe_page, total_pages


def esc(value: str | None) -> str:
    """Escape text for Telegram HTML parse mode."""
    if not value:
        return ""
    return html.escape(value, quote=True)


def truncate(text: str, max_len: int = 38) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def parse_int_in_range(raw: str | None, min_val: int, max_val: int) -> int | None:
    """Strictly parse an ASCII integer within [min_val, max_val] (rejects '²', '-5', etc.)."""
    if not raw:
        return None
    stripped = raw.strip()
    if not stripped.isascii():
        return None
    if stripped.startswith("+"):
        stripped = stripped[1:]
    if not stripped.isdigit():
        return None
    try:
        value = int(stripped)
    except ValueError:
        return None
    if min_val <= value <= max_val:
        return value
    return None


def clamp_html_message(text: str, max_len: int = TELEGRAM_SAFE_TEXT_LEN) -> str:
    """Safely clamp multi-line HTML messages to stay under Telegram's 4096-char limit.

    Drops trailing lines rather than slicing mid-tag so HTML remains well-formed.
    """
    if len(text) <= max_len:
        return text
    suffix = "\n<i>… (список сокращён)</i>"
    budget = max(100, max_len - len(suffix))
    kept: list[str] = []
    used = 0
    for line in text.splitlines():
        line_cost = len(line) + (1 if kept else 0)
        if used + line_cost > budget:
            break
        kept.append(line)
        used += line_cost
    if kept:
        return "\n".join(kept) + suffix
    # Single gigantic line without newlines: strip tags before slicing to keep valid HTML
    plain = html.escape(text, quote=True)
    return plain[:budget] + "…"


def render_progress_bar(current: int, target: int, width: int = 10) -> str:
    """Render textual progress bar like `██████░░░░ 60%` without ZeroDivisionError."""
    if target <= 0:
        return f"{'░' * width} 0%"
    ratio = max(0.0, min(1.0, current / target))
    filled = int(round(ratio * width))
    filled = max(0, min(width, filled))
    percent = int(round(ratio * 100))
    return f"{'█' * filled}{'░' * (width - filled)} {percent}%"


def plural_ru(number: int, form_one: str, form_few: str, form_many: str) -> str:
    """Choose Russian plural form for an integer."""
    n = abs(number) % 100
    if 11 <= n <= 19:
        return form_many
    last = n % 10
    if last == 1:
        return form_one
    if 2 <= last <= 4:
        return form_few
    return form_many


def fmt_days(n: int) -> str:
    return f"{n} {plural_ru(n, 'день', 'дня', 'дней')}"


def fmt_tasks(n: int) -> str:
    return f"{n} {plural_ru(n, 'задача', 'задачи', 'задач')}"


def fmt_minutes(n: int) -> str:
    return f"{n} {plural_ru(n, 'минута', 'минуты', 'минут')}"
