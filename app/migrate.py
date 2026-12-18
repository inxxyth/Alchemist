"""Apply additive migrations locally: python3 -m app.migrate."""
from __future__ import annotations

from app.config import load_settings
from app.db import apply_migrations


def main() -> int:
    settings = load_settings()
    if not settings.database_url:
        raise SystemExit("MSOE_DATABASE_URL is required to run migrations.")
    applied = apply_migrations(settings.database_url)
    print(f"applied {len(applied)} migration file(s): {', '.join(applied)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
