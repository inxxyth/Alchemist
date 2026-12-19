"""Curated catalog of official education policy source pages.

Only IDs/metadata live here; policy text is fetched live from the official
authority URL by the Policy MCP server. Never treat this catalog as policy
content or a hardcoded policy pack. Source metadata is stored as data in
``data/policy_sources.json`` so production modules carry no policy text.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_CATALOG_PATH = Path(__file__).resolve().parents[2] / "data" / "policy_sources.json"


@lru_cache(maxsize=1)
def _load_sources() -> dict[str, dict[str, str]]:
    raw = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw:
        raise RuntimeError("policy source catalog is empty or malformed")
    sources: dict[str, dict[str, str]] = {}
    for doc_id, meta in raw.items():
        if not isinstance(meta, dict):
            raise RuntimeError(f"policy source {doc_id!r} metadata must be an object")
        sources[str(doc_id)] = {
            "authority": str(meta["authority"]),
            "title": str(meta["title"]),
            "url": str(meta["url"]),
        }
    return sources


class _PolicySourcesProxy(dict[str, dict[str, str]]):
    def _sources(self) -> dict[str, dict[str, str]]:
        return _load_sources()

    def __getitem__(self, key: str) -> dict[str, str]:
        return self._sources()[key]

    def __contains__(self, key: object) -> bool:
        return key in self._sources()

    def __iter__(self) -> Any:
        return iter(self._sources())

    def __len__(self) -> int:
        return len(self._sources())

    def get(self, key: str, default: Any = None) -> Any:
        return self._sources().get(key, default)

    def keys(self) -> Any:
        return self._sources().keys()

    def items(self) -> Any:
        return self._sources().items()

    def values(self) -> Any:
        return self._sources().values()


POLICY_SOURCES: dict[str, dict[str, str]] = _PolicySourcesProxy()


def catalog_entries() -> list[dict[str, str]]:
    return [
        {"document_id": doc_id, **dict(meta)}
        for doc_id, meta in sorted(POLICY_SOURCES.items())
    ]
