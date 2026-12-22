"""Read-only change notifications for a school dataset connector.

Provider adapters authenticate upstream and map their cursor, webhook spool or
CDC log to this interface. The worker binds the feed to a configured school.
The feed is a wake-up signal; sentinels read records from a separate, current
canonical dataset.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DatasetChanges:
    cursor: str
    changed: bool
    more: bool = False


class DatasetChangeFeed(Protocol):
    source_id: str

    def read_changes(
        self, *, group_id: str, school_id: str, after: str | None,
    ) -> DatasetChanges:
        """Return a replayable page. An initial read must request a baseline refresh."""
        ...
