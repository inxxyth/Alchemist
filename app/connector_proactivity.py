"""Durable cursor handoff from configured dataset feeds to the sentinel queue."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256

import psycopg

from app.db import tenant_cursor
from app.queue import PgJobQueue
from app.repositories import EnterpriseRepositories
from app.scheduler import SENTINEL_RUN
from connectors.sdk.change_feed import DatasetChangeFeed

STREAM = "proactive_changes"


def enqueue_connector_changes(
    conn: psycopg.Connection,
    queue: PgJobQueue,
    feed: DatasetChangeFeed,
    *,
    group_id: str,
    school_id: str,
    now: datetime,
    max_pages: int = 5,
) -> int:
    """Persist each cursor and its idempotent job in the same transaction."""
    repos = EnterpriseRepositories(conn, group_id=group_id, school_id=school_id)
    enqueued = 0
    for _ in range(max_pages):
        stored = repos.csdm.get_watermark(feed.source_id, STREAM)
        previous = stored.watermark if stored else None
        page = feed.read_changes(group_id=group_id, school_id=school_id, after=previous)
        if not page.cursor or len(page.cursor) > 512 or (
            page.cursor == previous and (page.changed or page.more)
        ):
            raise ValueError("connector returned an invalid or non-advancing cursor")
        if page.cursor == previous:
            break
        scope = f"{group_id}\n{school_id}\n{feed.source_id}"
        with tenant_cursor(conn, group_id, school_id) as cur:
            # Do not hold a database lock while waiting on a provider.
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (scope,))
            current = repos.csdm.get_watermark(feed.source_id, STREAM)
            if (current.watermark if current else None) != previous:
                continue
            if page.changed:
                key = sha256(f"{feed.source_id}\n{page.cursor}".encode()).hexdigest()
                result = queue.enqueue(
                    group_id=group_id,
                    school_id=school_id,
                    job_type=SENTINEL_RUN,
                    idempotency_key=f"connector-sentinel:{key}",
                    payload={"trigger": "connector_change", "connector_id": feed.source_id},
                    visible_at=now,
                )
                enqueued += int(result.created)
            repos.csdm.set_watermark(feed.source_id, STREAM, page.cursor, last_success_at=now, now=now)
        if not page.more:
            break
    return enqueued
