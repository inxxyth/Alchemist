"""Run the Enterprise Alan API locally: python3 -m app."""
from __future__ import annotations

import uvicorn

from app.config import load_settings


def run() -> None:
    settings = load_settings()
    uvicorn.run(
        "app.api:app",
        host=settings.bind_host,
        port=settings.bind_port,
        log_level="info",
    )


if __name__ == "__main__":
    run()
