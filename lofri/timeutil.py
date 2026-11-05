"""UTC timestamps, fixed to millisecond ISO-8601 so string ordering == time ordering."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_iso(moment: datetime) -> str:
    moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def utcnow_iso() -> str:
    return to_iso(utcnow())


def iso_after(seconds: float, *, base: datetime | None = None) -> str:
    return to_iso((base or utcnow()) + timedelta(seconds=seconds))
