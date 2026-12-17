"""Connector SDK fake server and contract test harness (no network)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from connectors.sdk.adapter import ConnectorAdapter, ConnectorError
from connectors.sdk.http_client import HttpClientError, SdkHttpClient, Transport, redact_headers
from connectors.sdk.mapping import MappingSpec


@dataclass
class RecordedRequest:
    method: str
    url: str
    headers: dict[str, str]
    params: Optional[dict[str, Any]]
    body: Optional[bytes]
    timeout: float


class FakeTransport:
    """Deterministic in-memory transport used by connector contract tests."""

    def __init__(self, routes: Mapping[tuple[str, str], Sequence[tuple[int, Any]]]) -> None:
        self._routes = {key: list(value) for key, value in routes.items()}
        self.requests: list[RecordedRequest] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Optional[Mapping[str, Any]],
        body: Optional[bytes],
        timeout: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        if timeout <= 0:
            raise HttpClientError("timeout must be positive", code="CONFIG_ERROR")
        self.requests.append(
            RecordedRequest(
                method=method,
                url=url,
                headers=redact_headers(headers),
                params=dict(params) if params else None,
                body=body,
                timeout=timeout,
            )
        )
        key = (method, url)
        queue = self._routes.get(key)
        if not queue:
            return 404, {}, b'{"error":"not found"}'
        status, payload = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(payload, (dict, list)):
            import json

            raw = json.dumps(payload).encode("utf-8")
        elif isinstance(payload, str):
            raw = payload.encode("utf-8")
        else:
            raw = bytes(payload or b"")
        return status, {"content-type": "application/json"}, raw


class FakeConnectorServer:
    """Fake HTTP server exposing a connector adapter's declared entities."""

    def __init__(self, adapter: ConnectorAdapter) -> None:
        self._adapter = adapter
        self._routes: dict[tuple[str, str], list[tuple[int, Any]]] = {}

    def add(self, method: str, url: str, status: int, payload: Any) -> None:
        self._routes.setdefault((method.upper(), url), []).append((status, payload))

    def transport(self) -> FakeTransport:
        return FakeTransport(self._routes)

    def client(self, base_url: str = "https://fake.connector.test", **kwargs: Any) -> SdkHttpClient:
        return SdkHttpClient(transport=self.transport(), base_url=base_url, sleep=lambda _s: None, **kwargs)


def contract_report(
    adapter: ConnectorAdapter,
    *,
    mapping: Optional[MappingSpec] = None,
    sample_rows: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Run the deterministic connector contract checks."""
    checks: list[dict[str, Any]] = []
    manifest = adapter.manifest
    checks.append({"check": "manifest_production_eligible", "passed": manifest.production_eligible})
    health = adapter.health()
    checks.append(
        {
            "check": "health_reports_connector",
            "passed": health.get("connector_id") == manifest.connector_id,
        }
    )
    for entity in manifest.read_entities:
        try:
            rows = adapter.read(entity=entity, limit=5)
            checks.append({"check": f"read:{entity}", "passed": isinstance(rows, tuple)})
        except ConnectorError:
            checks.append({"check": f"read:{entity}", "passed": False})
    try:
        adapter.write(action="probe", payload={})
        checks.append({"check": "write_fails_closed", "passed": False})
    except ConnectorError:
        checks.append({"check": "write_fails_closed", "passed": True})
    if mapping is not None:
        report = mapping.dq_report(sample_rows)
        checks.append({"check": "dq_report_ok", "passed": bool(report["ok"])})
        checks.append({"check": "canonical_view_read_only", "passed": mapping.canonical_view()["read_only"] is True})
    return {
        "connector_id": manifest.connector_id,
        "tier": manifest.tier,
        "passed": all(item["passed"] for item in checks),
        "checks": checks,
    }
