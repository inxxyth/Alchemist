#!/usr/bin/env python3
"""ALAN-1 Day 1 — connector and voice spike evidence.

Writes ``evidence/alan/alan-connectors.json`` and
``evidence/alan/alan-voice-result.json``. Every connector reports whether it is
proven, fixture-backed or BLOCKED, with the exact missing input. No credential
is read, generated into the file, or stored.

    python3 scripts/alan_connector_voice_spike.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alan import connectors, constants, voice  # noqa: E402


def _whatsapp_evidence() -> dict:
    """Exercise the webhook path with an ephemeral, in-process secret."""
    ephemeral = os.urandom(24).hex()
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.spike.1",
                                    "type": "text",
                                    "text": {"body": "Synthetic inbound spike message"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    body = json.dumps(payload, sort_keys=True).encode("utf-8")
    signature = "sha256=" + hmac.new(
        ephemeral.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    verified = connectors.verify_whatsapp_signature(body, signature, app_secret=ephemeral)
    rejected = not connectors.verify_whatsapp_signature(
        body, "sha256=" + "0" * 64, app_secret=ephemeral
    )
    # The connector re-verifies with the configured secret, never a
    # caller-supplied one. Wire the ephemeral secret into the env for this
    # in-process call only, then remove it.
    env_name = constants.CONNECTOR_SECRET_ENVS["whatsapp"]
    os.environ[env_name] = ephemeral
    try:
        event = connectors.WhatsAppConnector().handle_webhook(
            "default", {"body": body, "signature": signature}
        )
    finally:
        os.environ.pop(env_name, None)
    return {
        "signature_verified": verified,
        "bad_signature_rejected": rejected,
        "normalised_event": {
            "connector": event.connector,
            "external_id": event.external_id,
            "direction": event.direction,
            "event_type": event.event_type,
            "pii_scrubbed": event.payload.get("pii_scrubbed"),
        },
        "secret_source": "ephemeral in-process secret; never written or stored",
    }


def main() -> int:
    evidence_dir = ROOT / constants.EVIDENCE_ROOT
    evidence_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).isoformat()

    registry = connectors.connector_registry(ROOT / "fixtures/alan/connectors")
    connectors_report = {
        "generated_at": generated_at,
        "day": "ALAN-1",
        "read_draft_only": True,
        "send": "not wired on Day 1; the approved outbox remains the only sender",
        "connectors": {},
    }
    for name, connector in registry.items():
        health = connector.health("default")
        entry = {
            "status": health.get("status", "BLOCKED"),
            "provider": health.get("provider", "fixture"),
            "blocked_input": (
                None if health.get("live_configured")
                else health.get("env") or constants.CONNECTOR_SECRET_ENVS.get(name)
            ),
            "scopes": list(connector.scopes),
        }
        if isinstance(connector, connectors.FixtureConnector):
            result = connector.read("default", connectors.ConnectorQuery(limit=10))
            entry["fixture_items"] = len(result.items)
            entry["evidence_row_count"] = result.evidence["row_count"]
            entry["as_of"] = result.evidence.get("as_of")
        else:
            # A live connector is probed through health only: evidence must not
            # contain a mailbox snapshot.
            entry["read_probe"] = "health only; live read needs a connected account"
            entry["tool_count"] = health.get("tool_count")
            entry["has_read_tool"] = health.get("has_read_tool")
        if name in ("gmail", "calendar"):
            try:
                entry["connect"] = connectors.connect_url(name)
            except connectors.ConnectorError:
                pass
        if name == "whatsapp":
            entry["webhook"] = _whatsapp_evidence()
        connectors_report["connectors"][name] = entry

    voice_report = {
        "generated_at": generated_at,
        "day": "ALAN-1",
        **voice.push_to_talk_round_trip(
            prompt="Synthetic push-to-talk spike transcript."
        ),
    }

    (evidence_dir / "alan-connectors.json").write_text(
        json.dumps(connectors_report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (evidence_dir / "alan-voice-result.json").write_text(
        json.dumps(voice_report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    for name, entry in connectors_report["connectors"].items():
        print(f"{name:9} {entry['status']:8} items={entry['fixture_items']} "
              f"blocked={entry['blocked_input']}")
    print(f"voice     {voice_report['live_stack']['status']:8} "
          f"states={'→'.join(voice_report['states_visited'])}")
    print(f"report:   {evidence_dir / 'alan-connectors.json'}")
    print(f"report:   {evidence_dir / 'alan-voice-result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
