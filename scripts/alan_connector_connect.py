#!/usr/bin/env python3
"""Print the Composio connect link, or the exact manual steps.

With Composio the school connects their Google account inside Composio; this
process never receives a Google token. The OAuth URL is minted per school and
is short-lived, so it is never committed — paste it into the matching
``MSOE_COMPOSIO_CONNECT_URL_*`` env var to surface it here, or follow the steps.

    python3 scripts/alan_connector_connect.py gmail
    python3 scripts/alan_connector_connect.py --status --person P-1042
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alan import connectors  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connector", nargs="?", default="all",
                        choices=["gmail", "calendar", "whatsapp", "all"])
    parser.add_argument("--status", action="store_true",
                        help="print connector health instead of the connect link")
    parser.add_argument("--person", default=None,
                        help="staff person id (from the signed host session); "
                             "each person connects their own account")
    args = parser.parse_args()

    targets = ["gmail", "calendar", "whatsapp"] if args.connector == "all" else [args.connector]
    registry = connectors.connector_registry()

    if args.status:
        for name in targets:
            print(json.dumps(
                registry[name].health("default", person_id=args.person),
                indent=2, sort_keys=True,
            ))
        return 0

    for name in targets:
        if name == "whatsapp":
            print(json.dumps({
                "connector": "whatsapp",
                "status": "MANUAL",
                "note": "Official WhatsApp Business Cloud only; no connect link on Day 1.",
            }, indent=2, sort_keys=True))
            continue
        try:
            print(json.dumps(connectors.connect_url(name), indent=2, sort_keys=True))
        except connectors.ConnectorError as exc:
            print(json.dumps({"connector": name, "status": "ERROR", "detail": str(exc)},
                             indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
