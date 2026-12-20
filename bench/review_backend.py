"""Review backend for the synthetic battle-test bench.

Wraps the production FastAPI app and injects the simulated ERP dataset as the
workspace dataset so Ask/Work, Investigation Canvas and Today can see the same
synthetic school roster. Configuration comes from environment variables only.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from alan_platform.tenancy import ActorContext
from app.event_worker import EventWorkerRuntime

from app.api import create_app
from app.config import load_settings
from bench.workspace_bridge import build_workspace_dataset


def create_bench_app():
    settings = load_settings()
    app = create_app(settings)
    profile = os.environ.get("MSOE_BENCH_PROFILE", "standard").strip() or "standard"
    seed_raw = os.environ.get("MSOE_BENCH_SEED", "20261216").strip() or "20261216"
    # The snapshot is pulled at backend start, so its sync watermark is "now".
    app.state.workspace_dataset = build_workspace_dataset(
        profile=profile,
        seed=int(seed_raw),
        synced_at=datetime.now(timezone.utc),
    )
    return app


app = create_bench_app()


def _start_event_worker() -> None:
    if os.environ.get("MSOE_ALAN_EVENT_WORKER", "off").strip().lower() not in ("on", "1", "true", "yes"):
        return
    school = os.environ.get("MSOE_EVENT_WORKER_SCHOOL_ID", "syn-school-alpha")
    actor = ActorContext(
        actor_id=os.environ.get("MSOE_EVENT_WORKER_ACTOR_ID", "syn-actor-review-principal"),
        actor_type="staff",
        role_ids=("principal", "it_admin"),
        group_id=os.environ.get("MSOE_EVENT_WORKER_GROUP_ID", "syn-group-001"),
        school_id=school,
        scopes=(f"school:{school}",),
        session_id="event-worker",
    )
    runtime = EventWorkerRuntime(
        app,
        actor=actor,
        google_token=os.environ.get("MSOE_CONNECTOR_GOOGLE_TOKEN") or None,
        env=dict(os.environ),
    )
    app.state.event_worker = runtime
    runtime.start(float(os.environ.get("MSOE_EVENT_WORKER_INTERVAL", "300")))


def _start_durable_worker() -> None:
    if os.environ.get("MSOE_ALAN_DURABLE_WORKER", "off").strip().lower() not in ("on", "1", "true", "yes"):
        return
    if not (os.environ.get("MSOE_DATABASE_URL") or "").strip():
        return
    from bench.durable_worker import runtime_from_env

    runtime = runtime_from_env()
    app.state.durable_worker = runtime
    runtime.start()


def main() -> int:
    import uvicorn

    _start_durable_worker()
    _start_event_worker()
    host = os.environ.get("MSOE_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("MSOE_BIND_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
