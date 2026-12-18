"""Review backend for the synthetic battle-test bench.

Wraps the production FastAPI app and injects the simulated ERP dataset as the
workspace dataset so Ask/Work, Investigation Canvas and Today can see the same
synthetic school roster. Configuration comes from environment variables only.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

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


def main() -> int:
    import uvicorn

    host = os.environ.get("MSOE_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("MSOE_BIND_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
