"""Policy MCP tool wrapper for Ask/Work agents (live official-source lookup)."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from domain_engines.knowledge.policy_catalog import (
    POLICY_SOURCES,
    catalog_entries,
)
from domain_engines.knowledge.policy_mcp import PolicyHttpTransport, PolicyMCPClient

POLICY_URL_ENV = "MSOE_POLICY_MCP_URL"
POLICY_TOKEN_ENV = "MSOE_POLICY_MCP_TOKEN"


def policy_lookup_tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "lookup_policy",
            "description": (
                "Look up live UAE education policy/regulation text from the configured "
                "official Policy MCP (Ministry of Education, KHDA, ADEK, SPEA). Returns "
                "the official source URL, title, revision, effective date, citation and "
                "clauses. Never invent policy clauses; if unavailable, report the plain "
                "refusal and what is missing. Use for compliance/policy questions only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {
                        "type": "string",
                        "enum": sorted(POLICY_SOURCES),
                        "description": "Official policy document/source identifier.",
                    },
                    "clause_id": {
                        "type": "string",
                        "description": "Optional exact clause id returned by a previous lookup.",
                    },
                },
                "required": ["document_id"],
                "additionalProperties": False,
            },
        },
    }


def _client_from_env(env: Optional[Mapping[str, str]] = None) -> Optional[PolicyMCPClient]:
    source = env if env is not None else os.environ
    url = str(source.get(POLICY_URL_ENV, "")).strip()
    token = str(source.get(POLICY_TOKEN_ENV, "")).strip()
    if not url or not token:
        return None
    try:
        transport = PolicyHttpTransport(
            base_url=url,
            token_provider=lambda: token,
        )
    except ValueError:
        return None
    return PolicyMCPClient(
        transport,
        ttl_seconds=0,
        clock=lambda: datetime.now(timezone.utc),
    )


def lookup_policy(
    document_id: str,
    clause_id: Optional[str] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    doc_id = str(document_id or "").strip()
    if doc_id not in POLICY_SOURCES:
        return {
            "status": "error",
            "error": "unknown document_id; choose one from the policy source catalog: "
            + ", ".join(sorted(POLICY_SOURCES)),
        }
    client = _client_from_env(env)
    if client is None:
        return {
            "status": "refusal",
            "code": "POLICY_MCP_UNAVAILABLE",
            "message": (
                "I can't verify a policy answer right now because the live Policy MCP "
                "is not configured for this deployment."
            ),
            "missing": ["a configured live Policy MCP endpoint and authentication"],
        }
    if clause_id:
        answer = client.answer(doc_id, str(clause_id).strip())
        if answer.refusal is not None or answer.clause is None or answer.citation is None:
            refusal = answer.refusal
            return {
                "status": "refusal",
                "code": getattr(refusal, "code", "POLICY_NOT_FOUND"),
                "message": getattr(refusal, "message", "That policy clause was not found in the official source."),
                "caveat": answer.caveat,
                "as_of": answer.as_of,
            }
        return {
            "status": "ok",
            "document_id": doc_id,
            "title": answer.lookup.snapshot.title if answer.lookup.snapshot else "",
            "source": answer.citation.source,
            "revision": answer.citation.revision,
            "effective_date": answer.citation.effective_date,
            "clause_id": answer.citation.clause_id,
            "heading": answer.clause.heading,
            "text": answer.clause.text,
            "citation": answer.citation.to_dict(),
            "live": answer.lookup.live,
            "caveat": answer.caveat,
            "as_of": answer.as_of,
        }
    lookup = client.get(doc_id)
    if lookup.snapshot is None or lookup.refusal is not None:
        refusal = lookup.refusal
        return {
            "status": "refusal",
            "code": getattr(refusal, "code", "POLICY_MCP_UNAVAILABLE"),
            "message": getattr(refusal, "message", "The live Policy MCP could not provide that policy."),
            "caveat": lookup.caveat,
            "as_of": lookup.as_of,
        }
    snapshot = lookup.snapshot
    return {
        "status": "ok",
        "document_id": snapshot.document_id,
        "title": snapshot.title,
        "source": snapshot.source,
        "revision": snapshot.revision,
        "effective_date": snapshot.effective_date,
        "content_hash": snapshot.content_hash,
        "content": snapshot.content[:6000],
        "clauses": [clause.to_dict() for clause in snapshot.clauses[:20]],
        "citation": {
            "source": snapshot.source,
            "revision": snapshot.revision,
            "effective_date": snapshot.effective_date,
            "document_id": snapshot.document_id,
            "snapshot_id": snapshot.snapshot_id,
        },
        "live": lookup.live,
        "from_cache": lookup.from_cache,
        "caveat": lookup.caveat,
        "as_of": lookup.as_of,
        "catalog": catalog_entries() if doc_id == "moe.legislations" else None,
    }
