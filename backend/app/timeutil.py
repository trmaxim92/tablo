from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_utc_iso(value: datetime) -> str:
    """Единый ISO-формат UTC для SSE-событий и healthcheck."""
    if value.tzinfo is None:
        raise ValueError("Ожидается дата и время с часовым поясом")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
