"""Small HTTP client for the simulated school ERP (battle-test helper)."""
from __future__ import annotations

from typing import Any, Iterator, Mapping

import httpx


class SimulatedERPClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8100",
        api_key: str = "sim-erp-group-read",
        *,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "SimulatedERPClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = self._client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def health(self) -> dict[str, Any]:
        return self.request("GET", "/health")

    def meta(self) -> dict[str, Any]:
        return self.request("GET", "/api/v1/meta")

    def list(self, collection: str, **params: Any) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/{collection}", params={k: v for k, v in params.items() if v is not None})

    def get(self, collection: str, record_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/{collection}/{record_id}")

    def iter_collection(
        self,
        collection: str,
        *,
        limit: int = 100,
        **params: Any,
    ) -> Iterator[dict[str, Any]]:
        cursor: str | None = None
        seen: set[int] = set()
        while True:
            query: dict[str, Any] = {"limit": limit, **params}
            if cursor is not None:
                query["cursor"] = cursor
            page = self.list(collection, **query)
            for item in page.get("items", []):
                yield item
            next_cursor = page.get("next_cursor")
            if not next_cursor or next_cursor in seen:
                break
            seen.add(next_cursor)
            cursor = next_cursor

    def changes(self, *, since: int = 0, limit: int = 100, school_id: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"since": since, "limit": limit}
        if school_id:
            params["school_id"] = school_id
        return self.request("GET", "/api/v1/changes", params=params)
