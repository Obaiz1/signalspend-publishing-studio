"""Local wall-clock time + IANA zone -> UTC, with explicit DST gap/fold handling."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..errors import Invalid


def to_utc(local_text: str, tz_name: str, fold: int | None = None) -> datetime:
    """Convert ``YYYY-MM-DDTHH:MM`` in ``tz_name`` to UTC.

    * Nonexistent local times (spring-forward gap) are rejected.
    * Ambiguous times (fall-back fold) require ``fold`` = 0 (first/earlier) or 1 (second/later).
    """
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise Invalid("Unknown time zone.", field_errors={"timezone": "Choose a valid IANA time zone"}) from None
    try:
        naive = datetime.fromisoformat(local_text)
    except ValueError:
        raise Invalid("Invalid date/time.", field_errors={"local_time": "Use YYYY-MM-DDTHH:MM"}) from None
    if naive.tzinfo is not None:
        raise Invalid("Invalid date/time.", field_errors={"local_time": "Send local time without an offset"})
    naive = naive.replace(second=0, microsecond=0)
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    u0, u1 = first.astimezone(UTC), second.astimezone(UTC)
    # Round-trip check detects the gap: the wall time does not exist in this zone.
    if first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != naive and \
            second.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != naive:
        raise Invalid("That local time does not exist (daylight-saving change).",
                      code="nonexistent_local_time",
                      field_errors={"local_time": "This time is skipped by a daylight-saving change"})
    if u0 != u1:
        if fold not in (0, 1):
            raise Invalid("That local time happens twice (daylight-saving change). Choose which one.",
                          code="ambiguous_local_time",
                          field_errors={"fold": "Choose the earlier (0) or later (1) occurrence"})
        return u1 if fold == 1 else u0
    return u0


def local_text(dt_utc: datetime, tz_name: str) -> str:
    return dt_utc.astimezone(ZoneInfo(tz_name)).strftime("%Y-%m-%dT%H:%M")
