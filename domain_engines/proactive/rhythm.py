"""Phase 1 P1.8 configured school rhythm and calendar model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class RhythmError(ValueError):
    """Invalid school rhythm configuration or calendar query."""


@dataclass(frozen=True)
class SchoolRhythm:
    group_id: str
    school_id: str
    timezone: str = "Asia/Dubai"
    school_days: tuple[int, ...] = (0, 1, 2, 3, 4)
    term_start: Optional[date] = None
    term_end: Optional[date] = None
    holidays: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.group_id.strip() or not self.school_id.strip():
            raise RhythmError("group_id and school_id are required")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise RhythmError(f"unknown timezone: {self.timezone!r}") from exc
        if isinstance(self.school_days, (str, bytes)) or not self.school_days:
            raise RhythmError("school_days must be a non-empty sequence")
        days: list[int] = []
        for value in self.school_days:
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 6:
                raise RhythmError("school_days values must be 0-6 (Monday=0)")
            if value in days:
                raise RhythmError("school_days must not contain duplicates")
            days.append(value)
        object.__setattr__(self, "school_days", tuple(sorted(days)))
        if self.term_start is not None and not isinstance(self.term_start, date):
            raise RhythmError("term_start must be a date")
        if self.term_end is not None and not isinstance(self.term_end, date):
            raise RhythmError("term_end must be a date")
        if (
            self.term_start is not None
            and self.term_end is not None
            and self.term_end < self.term_start
        ):
            raise RhythmError("term_end must not be before term_start")
        normalized_holidays: set[str] = set()
        if isinstance(self.holidays, (str, bytes)):
            raise RhythmError("holidays must be a collection of dates")
        for item in self.holidays:
            if isinstance(item, date):
                normalized_holidays.add(item.isoformat())
            elif isinstance(item, str):
                try:
                    normalized_holidays.add(date.fromisoformat(item).isoformat())
                except ValueError as exc:
                    raise RhythmError(f"invalid holiday date: {item!r}") from exc
            else:
                raise RhythmError("holiday entries must be ISO dates")
        object.__setattr__(self, "holidays", frozenset(normalized_holidays))

    def local_date(self, timestamp: datetime) -> date:
        if timestamp.tzinfo is None:
            raise RhythmError("timestamp must be timezone-aware")
        return timestamp.astimezone(ZoneInfo(self.timezone)).date()

    def _as_date(self, value: date | datetime | str) -> date:
        if isinstance(value, datetime):
            return self.local_date(value)
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError as exc:
                raise RhythmError(f"invalid date: {value!r}") from exc
        raise RhythmError("expected a date, datetime or ISO date")

    def is_school_day(self, value: date | datetime | str) -> bool:
        day = self._as_date(value)
        if self.term_start is not None and day < self.term_start:
            return False
        if self.term_end is not None and day > self.term_end:
            return False
        if day.weekday() not in self.school_days:
            return False
        return day.isoformat() not in self.holidays

    def next_school_day(self, value: date | datetime | str) -> date:
        day = self._as_date(value)
        for offset in range(0, 367):
            candidate = day + timedelta(days=offset)
            if self.is_school_day(candidate):
                return candidate
        raise RhythmError("no school day is scheduled in the next 366 days")

    def school_days_between(self, start: date | str, end: date | str) -> int:
        """Count school days in the inclusive date range [start, end]."""
        first = self._as_date(start)
        last = self._as_date(end)
        if last < first:
            return 0
        return sum(
            1
            for offset in range((last - first).days + 1)
            if self.is_school_day(first + timedelta(days=offset))
        )
