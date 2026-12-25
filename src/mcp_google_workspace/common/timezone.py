"""Shared account-timezone lookup for Workspace features."""

from __future__ import annotations

from datetime import datetime
from threading import Lock
import time
from typing import Any, Final

import pytz

from ..auth import build_calendar_service, current_grant_key
from .async_ops import execute_google_request, run_blocking

#: How long a change of the Calendar timezone setting can go unnoticed.
CACHE_SECONDS: Final[float] = 3600.0
_CACHE_MAX_ENTRIES: Final[int] = 1024


class AccountTimezoneUnavailableError(RuntimeError):
    """Raised instead of guessing when the account timezone cannot be trusted."""


class _TimezoneCache:
    """Timezones by grant key (:func:`~..auth.google_auth.current_grant_key`)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._entries: dict[str, tuple[str, float]] = {}

    def get(self, key: str) -> str | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            timezone, stored_at = entry
            # Wall clock: a monotonic one may stand still while a laptop sleeps.
            if 0 <= time.time() - stored_at < CACHE_SECONDS:
                return timezone
            del self._entries[key]
            return None

    def put(self, key: str, timezone: str) -> None:
        with self._lock:
            self._entries.pop(key, None)
            while len(self._entries) >= _CACHE_MAX_ENTRIES:
                del self._entries[next(iter(self._entries))]  # the oldest
            self._entries[key] = (timezone, time.time())

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_CACHE = _TimezoneCache()


async def resolve_user_timezone(*, fresh: bool = False) -> str:
    """Return the authenticated user's Calendar timezone.

    Calendar is the account-level source of truth for interpreting local dates and
    deadline times across Gmail and Calendar features. The server deliberately
    refuses to silently substitute UTC: a wrong timezone is worse than an
    actionable connection/configuration error.

    A valid answer is kept for ``CACHE_SECONDS`` per Google grant; failures are
    never kept. Pass ``fresh=True`` when the timezone goes into something that is
    written, such as an event's start, or is reported for that use: a remembered
    one may be out of date, and unlike a time shown wrongly, a wrong event stays.
    """
    key = await run_blocking(current_grant_key)
    if key is not None and not fresh:
        cached = _CACHE.get(key)
        if cached is not None:
            return cached
    timezone = await _fetch_user_timezone()
    # The grant may have been replaced during the request; then the answer may
    # belong to either account, so it is not kept.
    if key is not None and await run_blocking(current_grant_key) == key:
        _CACHE.put(key, timezone)
    return timezone


async def _fetch_user_timezone() -> str:
    service = build_calendar_service()
    settings: Any = await execute_google_request(
        service.settings().get(setting="timezone")
    )
    timezone = settings.get("value") if isinstance(settings, dict) else None
    if not isinstance(timezone, str) or not timezone.strip():
        raise AccountTimezoneUnavailableError(
            "The authenticated Google account does not expose a valid Calendar timezone."
        )
    timezone = timezone.strip()
    try:
        pytz.timezone(timezone)
    except pytz.UnknownTimeZoneError:
        raise AccountTimezoneUnavailableError(
            f"The authenticated Google account returned an invalid timezone: {timezone!r}."
        ) from None
    return timezone


def user_now(timezone_name: str) -> datetime:
    """Return the current aware datetime in a validated account timezone."""
    return datetime.now(pytz.timezone(timezone_name))


def in_account_timezone(value: str | None, account_timezone: str) -> str | None:
    """Normalize an RFC3339 provider timestamp into the account's IANA timezone."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Provider returned an invalid RFC3339 timestamp: {value!r}.") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"Provider returned a timestamp without an offset: {value!r}.")
    return parsed.astimezone(pytz.timezone(account_timezone)).isoformat()
