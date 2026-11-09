"""Shared dataclasses for the AgentRun loop.

``AgentServices`` is the seam between ``agent/`` and ``main.py``. The runtime
receives the already-configured PostgreSQL/Neo4j/approval/outbox/LLM handles;
``agent/`` never imports the FastAPI application module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class AgentServices:
    pg_cursor: Callable[..., Any]
    neo4j_session: Callable[..., Any]
    approval_store: Any
    outbox: Any
    llm: Any
    #: Optional graph facade (``main.GRAPH_BACKEND``). ``None`` keeps the M3
    #: behaviour: the tool tries Neo4j and falls back to ``graph_fallback``.
    graph: Any = None
