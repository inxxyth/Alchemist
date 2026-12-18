"""P2.3 temporal school knowledge graph ontology v1.

Nodes and edges are tenant-scoped, source-linked, temporal and ACL-filtered.
Properties reject free-text PII; clinic/safeguarding domains require stricter
roles; policy documents and clauses are ingested from live Policy MCP snapshots.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.pii import EMAIL_RE, EMIRATES_ID_RE, PHONE_RE
from alan_platform.tenancy import ActorContext, TenantViolation

_NODE_TYPES = frozenset(
    {
        "Staff",
        "Role",
        "Department",
        "Student",
        "Guardian",
        "Family",
        "Section",
        "Course",
        "Assessment",
        "AttendanceSignal",
        "ClinicFlag",
        "RiskFlag",
        "SafeguardingConcern",
        "Intervention",
        "PolicyDocument",
        "PolicyClause",
        "Standard",
        "InspectionCriterion",
        "Skill",
        "MetricDefinition",
        "SourceSystem",
        "Task",
        "Signal",
        "Investigation",
    }
)

_EDGE_TYPES = frozenset(
    {
        "TEACHES",
        "LEADS",
        "BELONGS_TO",
        "ENROLLED_IN",
        "HAS_ROLE",
        "REPORTS_TO",
        "COVERS",
        "HAS_RISK_FLAG",
        "LINKED_TO_STANDARD",
        "GOVERNED_BY_POLICY",
        "HAS_CLAUSE",
        "SOURCED_FROM",
        "REFERENCES",
        "ASSIGNED_TO",
    }
)

_DOMAINS = frozenset(
    {"core", "wellbeing", "operations", "temporal", "policy", "clinic", "safeguarding"}
)

_SENSITIVE_DOMAIN_ROLES: dict[str, frozenset[str]] = {
    "clinic": frozenset({"nurse", "head_of_clinic"}),
    "safeguarding": frozenset(
        {"designated_safeguarding_lead", "counselor", "principal"}
    ),
}

_SENSITIVE_NODE_TYPES: dict[str, str] = {
    "ClinicFlag": "clinic",
    "SafeguardingConcern": "safeguarding",
}

_FORBIDDEN_KEY_MARKERS = (
    "name",
    "email",
    "phone",
    "contact",
    "address",
    "note",
    "detail",
    "diagnosis",
    "medication",
    "clinical",
    "safeguarding",
    "biometric",
    "passport",
    "emirates",
    "display",
    "comment",
    "description",
    "free_text",
    "body",
)

_PEOPLE_NODE_TYPES = frozenset({"Student", "Guardian", "Staff"})
_PEOPLE_ALLOWED_KEYS = frozenset(
    {
        "student_ref",
        "staff_ref",
        "guardian_ref",
        "ref_id",
        "subject_ref",
        "section_id",
        "family_ref",
        "grade",
        "role",
        "active",
        "flags",
    }
)
_POLICY_ALLOWED_KEYS = frozenset(
    {
        "document_id",
        "snapshot_id",
        "clause_id",
        "title",
        "heading",
        "source",
        "revision",
        "effective_date",
        "content_hash",
        "category",
        "status",
    }
)
_SAFE_GENERIC_KEYS = frozenset(
    {
        "code",
        "label",
        "title",
        "category",
        "status",
        "week",
        "source_ref",
        "policy_ref",
        "metric_id",
        "version",
        "section_id",
        "grade",
        "role",
        "active",
        "flags",
        "ref_id",
        "subject_ref",
        "student_ref",
        "staff_ref",
        "family_ref",
    }
)

_WHITESPACE = re.compile(r"\s+")
_MAX_STRING_LENGTH = 160


class GraphError(ValueError):
    """Invalid graph node, edge, property or query."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_day(value: date | datetime | str, field_name: str) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise GraphError(f"{field_name} must be timezone-aware")
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise GraphError(f"invalid {field_name}: {value!r}") from exc
    raise GraphError(f"{field_name} must be a date or ISO date string")


@dataclass(frozen=True)
class GraphNode:
    group_id: str
    school_id: str
    node_id: str
    node_type: str
    domain: str
    properties: Mapping[str, Any]
    source_ref: str
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "node_id": self.node_id,
            "node_type": self.node_type,
            "domain": self.domain,
            "properties": dict(self.properties),
            "source_ref": self.source_ref,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class GraphEdge:
    group_id: str
    school_id: str
    edge_id: str
    source_id: str
    target_id: str
    edge_type: str
    source_ref: str
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "edge_id": self.edge_id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "edge_type": self.edge_type,
            "source_ref": self.source_ref,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class GraphQueryResult:
    nodes: tuple[GraphNode, ...] = ()
    edges: tuple[GraphEdge, ...] = ()
    filtered_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "filtered_count": self.filtered_count,
        }


def _validate_properties(
    node_type: str, properties: Mapping[str, Any]
) -> dict[str, Any]:
    if not isinstance(properties, Mapping):
        raise GraphError("node properties must be a mapping")
    clean: dict[str, Any] = {}
    for raw_key, value in properties.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise GraphError("property keys must be non-empty strings")
        key = raw_key.strip()
        lowered = key.lower()
        if any(marker in lowered for marker in _FORBIDDEN_KEY_MARKERS):
            raise GraphError(f"free-text/PII property is not allowed in graph: {key!r}")
        if node_type in _PEOPLE_NODE_TYPES and key not in _PEOPLE_ALLOWED_KEYS:
            raise GraphError(
                f"property {key!r} is not allowed on {node_type} graph nodes"
            )
        if node_type in ("PolicyDocument", "PolicyClause") and key not in _POLICY_ALLOWED_KEYS:
            raise GraphError(
                f"property {key!r} is not allowed on {node_type} graph nodes"
            )
        if node_type not in _PEOPLE_NODE_TYPES and node_type not in (
            "PolicyDocument",
            "PolicyClause",
        ) and key not in _SAFE_GENERIC_KEYS:
            raise GraphError(f"property {key!r} is not in the safe graph allowlist")
        if isinstance(value, str):
            if len(value) > _MAX_STRING_LENGTH or "\n" in value or "\r" in value:
                raise GraphError(f"free-text property {key!r} is not allowed in graph")
            if EMAIL_RE.search(value) or PHONE_RE.search(value) or EMIRATES_ID_RE.search(value):
                raise GraphError(f"PII pattern is not allowed in graph property {key!r}")
            if any(ord(ch) < 32 for ch in value):
                raise GraphError("control characters are not allowed in graph properties")
            clean[key] = value
        elif isinstance(value, (list, tuple)):
            if len(value) > 50:
                raise GraphError("list property is too large for graph")
            for item in value:
                if not isinstance(item, (str, int, float, bool)):
                    raise GraphError("graph list properties must be scalar")
                if isinstance(item, str) and (
                    len(item) > _MAX_STRING_LENGTH
                    or EMAIL_RE.search(item)
                    or PHONE_RE.search(item)
                    or EMIRATES_ID_RE.search(item)
                ):
                    raise GraphError(f"unsafe value in graph property {key!r}")
            clean[key] = list(value)
        elif isinstance(value, (int, float, bool)):
            clean[key] = value
        else:
            raise GraphError("graph properties must be scalar or scalar lists")
    return clean


class SchoolKnowledgeGraph:
    """Temporal, source-linked, ACL-filtered tenant knowledge graph."""

    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._nodes: dict[tuple[str, str, str], GraphNode] = {}
        self._edges: dict[tuple[str, str, str], GraphEdge] = {}

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise GraphError("graph clock must be timezone-aware")
        return ts

    def _deny(self, actor: ActorContext, subject: str, ts: datetime) -> None:
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.cross_denied",
            subject_id=subject,
            payload={"why": "knowledge graph cross-tenant access"},
            occurred_at=ts,
        )

    def add_node(
        self,
        actor: ActorContext,
        node_id: str,
        node_type: str,
        *,
        source_ref: str,
        domain: str = "core",
        properties: Optional[Mapping[str, Any]] = None,
        valid_from: Optional[date | datetime | str] = None,
        valid_to: Optional[date | datetime | str] = None,
        now: Optional[datetime] = None,
    ) -> GraphNode:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can add graph nodes")
        if not node_id.strip() or not source_ref.strip():
            raise GraphError("node_id and source_ref are required")
        if node_type not in _NODE_TYPES:
            raise GraphError(f"unknown graph node type: {node_type!r}")
        if domain not in _DOMAINS:
            raise GraphError(f"unknown graph domain: {domain!r}")
        inferred = _SENSITIVE_NODE_TYPES.get(node_type)
        if inferred is not None and domain not in (inferred,):
            if domain == "core":
                domain = inferred
            else:
                raise GraphError(
                    f"{node_type} nodes must use the {inferred!r} domain"
                )
        clean = _validate_properties(node_type, properties or {})
        vf = _normalize_day(valid_from, "valid_from") if valid_from is not None else None
        vt = _normalize_day(valid_to, "valid_to") if valid_to is not None else None
        if vf is not None and vt is not None and vt < vf:
            raise GraphError("valid_to must not precede valid_from")
        key = (actor.group_id, actor.school_id, node_id)
        if key in self._nodes:
            raise GraphError(f"graph node already exists: {node_id}")
        node = GraphNode(
            group_id=actor.group_id,
            school_id=actor.school_id,
            node_id=node_id,
            node_type=node_type,
            domain=domain,
            properties=clean,
            source_ref=source_ref,
            valid_from=vf,
            valid_to=vt,
            created_at=ts.isoformat(),
        )
        self._nodes[key] = node
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.graph.node_added",
            subject_id=node_id,
            payload={
                "node_type": node_type,
                "domain": domain,
                "source_ref": source_ref,
                "valid_from": vf,
                "valid_to": vt,
            },
            occurred_at=ts,
        )
        return node

    def add_edge(
        self,
        actor: ActorContext,
        edge_id: str,
        source_node_id: str,
        target_node_id: str,
        edge_type: str,
        *,
        source_ref: str,
        valid_from: Optional[date | datetime | str] = None,
        valid_to: Optional[date | datetime | str] = None,
        now: Optional[datetime] = None,
    ) -> GraphEdge:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can add graph edges")
        if not edge_id.strip() or not source_ref.strip():
            raise GraphError("edge_id and source_ref are required")
        if edge_type not in _EDGE_TYPES:
            raise GraphError(f"unknown graph edge type: {edge_type!r}")
        source = self._nodes.get((actor.group_id, actor.school_id, source_node_id))
        target = self._nodes.get((actor.group_id, actor.school_id, target_node_id))
        if source is None or target is None:
            raise GraphError("edge endpoints must exist in the same tenant graph")
        vf = _normalize_day(valid_from, "valid_from") if valid_from is not None else None
        vt = _normalize_day(valid_to, "valid_to") if valid_to is not None else None
        if vf is not None and vt is not None and vt < vf:
            raise GraphError("valid_to must not precede valid_from")
        key = (actor.group_id, actor.school_id, edge_id)
        if key in self._edges:
            raise GraphError(f"graph edge already exists: {edge_id}")
        edge = GraphEdge(
            group_id=actor.group_id,
            school_id=actor.school_id,
            edge_id=edge_id,
            source_id=source_node_id,
            target_id=target_node_id,
            edge_type=edge_type,
            source_ref=source_ref,
            valid_from=vf,
            valid_to=vt,
            created_at=ts.isoformat(),
        )
        self._edges[key] = edge
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.graph.edge_added",
            subject_id=edge_id,
            payload={
                "source_id": source_node_id,
                "target_id": target_node_id,
                "edge_type": edge_type,
                "source_ref": source_ref,
                "valid_from": vf,
                "valid_to": vt,
            },
            occurred_at=ts,
        )
        return edge

    def _node_domain(self, node: GraphNode) -> str:
        inferred = _SENSITIVE_NODE_TYPES.get(node.node_type)
        if inferred is not None:
            return inferred
        return node.domain

    def _can_access_node(self, actor: ActorContext, node: GraphNode) -> bool:
        if actor.actor_type != "staff":
            return False
        domain = self._node_domain(node)
        allowed_roles = _SENSITIVE_DOMAIN_ROLES.get(domain)
        if allowed_roles is not None:
            return any(role in allowed_roles for role in actor.role_ids)
        return True

    @staticmethod
    def _temporal_active(
        valid_from: Optional[str], valid_to: Optional[str], as_of: str
    ) -> bool:
        if valid_from is not None and valid_from > as_of:
            return False
        if valid_to is not None and valid_to < as_of:
            return False
        return True

    def query(
        self,
        actor: ActorContext,
        *,
        node_type: Optional[str] = None,
        domain: Optional[str] = None,
        as_of: Optional[date | datetime | str] = None,
        include_edges: bool = True,
    ) -> GraphQueryResult:
        ts = self._now()
        if actor.actor_type != "staff":
            return GraphQueryResult()
        as_of_iso = (
            _normalize_day(as_of, "as_of")
            if as_of is not None
            else ts.date().isoformat()
        )
        allowed_nodes: list[GraphNode] = []
        filtered = 0
        for (group_id, school_id, _node_id), node in sorted(self._nodes.items()):
            if group_id != actor.group_id or school_id != actor.school_id:
                continue
            if node_type is not None and node.node_type != node_type:
                continue
            if domain is not None and self._node_domain(node) != domain and node.domain != domain:
                continue
            if not self._temporal_active(node.valid_from, node.valid_to, as_of_iso):
                filtered += 1
                continue
            if not self._can_access_node(actor, node):
                filtered += 1
                continue
            allowed_nodes.append(node)
        allowed_ids = {n.node_id for n in allowed_nodes}
        edges: list[GraphEdge] = []
        if include_edges:
            for (group_id, school_id, _edge_id), edge in sorted(self._edges.items()):
                if group_id != actor.group_id or school_id != actor.school_id:
                    continue
                if not self._temporal_active(edge.valid_from, edge.valid_to, as_of_iso):
                    filtered += 1
                    continue
                if edge.source_id not in allowed_ids or edge.target_id not in allowed_ids:
                    # Edges touching an ACL/missing node are filtered, not leaked.
                    if node_type is None and domain is None:
                        filtered += 1
                    continue
                edges.append(edge)
        return GraphQueryResult(
            nodes=tuple(allowed_nodes), edges=tuple(edges), filtered_count=filtered
        )

    def export_state(self, actor: ActorContext) -> dict[str, Any]:
        nodes = [
            node.to_dict()
            for node in sorted(self._nodes.values(), key=lambda item: item.node_id)
            if node.group_id == actor.group_id and node.school_id == actor.school_id
        ]
        edges = [
            edge.to_dict()
            for edge in sorted(self._edges.values(), key=lambda item: item.edge_id)
            if edge.group_id == actor.group_id and edge.school_id == actor.school_id
        ]
        return {"nodes": nodes, "edges": edges}

    def import_state(
        self,
        actor: ActorContext,
        state: Mapping[str, Any],
        *,
        replace: bool = True,
    ) -> int:
        raw_nodes = state.get("nodes", [])
        raw_edges = state.get("edges", [])
        if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
            raise GraphError("persisted graph state is malformed")
        nodes: dict[tuple[str, str, str], GraphNode] = {}
        for raw in raw_nodes:
            if not isinstance(raw, Mapping):
                raise GraphError("persisted graph node is malformed")
            if raw.get("group_id") != actor.group_id or raw.get("school_id") != actor.school_id:
                raise TenantViolation("persisted graph node belongs to another tenant")
            try:
                node = GraphNode(
                    group_id=str(raw["group_id"]),
                    school_id=str(raw["school_id"]),
                    node_id=str(raw["node_id"]),
                    node_type=str(raw["node_type"]),
                    domain=str(raw["domain"]),
                    properties=dict(raw.get("properties", {})),
                    source_ref=str(raw["source_ref"]),
                    valid_from=raw.get("valid_from"),
                    valid_to=raw.get("valid_to"),
                    created_at=str(raw.get("created_at", "")),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise GraphError("persisted graph node is invalid") from exc
            if node.node_type not in _NODE_TYPES or node.domain not in _DOMAINS:
                raise GraphError("persisted graph node has invalid type or domain")
            nodes[(node.group_id, node.school_id, node.node_id)] = node
        edges: dict[tuple[str, str, str], GraphEdge] = {}
        for raw in raw_edges:
            if not isinstance(raw, Mapping):
                raise GraphError("persisted graph edge is malformed")
            if raw.get("group_id") != actor.group_id or raw.get("school_id") != actor.school_id:
                raise TenantViolation("persisted graph edge belongs to another tenant")
            try:
                edge = GraphEdge(
                    group_id=str(raw["group_id"]),
                    school_id=str(raw["school_id"]),
                    edge_id=str(raw["edge_id"]),
                    source_id=str(raw["source_id"]),
                    target_id=str(raw["target_id"]),
                    edge_type=str(raw["edge_type"]),
                    source_ref=str(raw["source_ref"]),
                    valid_from=raw.get("valid_from"),
                    valid_to=raw.get("valid_to"),
                    created_at=str(raw.get("created_at", "")),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise GraphError("persisted graph edge is invalid") from exc
            if edge.edge_type not in _EDGE_TYPES:
                raise GraphError("persisted graph edge has invalid type")
            edges[(edge.group_id, edge.school_id, edge.edge_id)] = edge
        if replace:
            for key, node in list(self._nodes.items()):
                if node.group_id == actor.group_id and node.school_id == actor.school_id:
                    del self._nodes[key]
            for key, edge in list(self._edges.items()):
                if edge.group_id == actor.group_id and edge.school_id == actor.school_id:
                    del self._edges[key]
        self._nodes.update(nodes)
        self._edges.update(edges)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.graph.state_loaded",
            subject_id="graph",
            payload={"nodes": len(nodes), "edges": len(edges)},
            occurred_at=self._now(),
        )
        return len(nodes)

    def ingest_policy_snapshot(
        self,
        actor: ActorContext,
        snapshot: Any,
        *,
        now: Optional[datetime] = None,
    ) -> int:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can ingest policy snapshots")
        document_id = str(getattr(snapshot, "document_id", "")).strip()
        snapshot_id = str(getattr(snapshot, "snapshot_id", "")).strip()
        if not document_id or not snapshot_id:
            raise GraphError("policy snapshot requires document_id and snapshot_id")
        source_ref = f"policy_mcp:{snapshot_id}"
        doc_node_id = f"policy:{document_id}:{snapshot_id}"
        created = 0
        existing = self._nodes.get((actor.group_id, actor.school_id, doc_node_id))
        if existing is None:
            self.add_node(
                actor,
                doc_node_id,
                "PolicyDocument",
                domain="policy",
                source_ref=source_ref,
                properties={
                    "document_id": document_id,
                    "snapshot_id": snapshot_id,
                    "title": str(getattr(snapshot, "title", "")),
                    "source": str(getattr(snapshot, "source", "")),
                    "revision": str(getattr(snapshot, "revision", "")),
                    "effective_date": str(getattr(snapshot, "effective_date", "")),
                    "content_hash": str(getattr(snapshot, "content_hash", "")),
                },
                valid_from=getattr(snapshot, "effective_date", None),
                now=ts,
            )
            created += 1
        for clause in tuple(getattr(snapshot, "clauses", ()) or ()):
            clause_id = str(getattr(clause, "clause_id", "")).strip()
            if not clause_id:
                continue
            clause_node_id = f"clause:{snapshot_id}:{clause_id}"
            if (actor.group_id, actor.school_id, clause_node_id) not in self._nodes:
                self.add_node(
                    actor,
                    clause_node_id,
                    "PolicyClause",
                    domain="policy",
                    source_ref=f"{source_ref}:{clause_id}",
                    properties={
                        "clause_id": clause_id,
                        "heading": str(getattr(clause, "heading", "")),
                        "snapshot_id": snapshot_id,
                        "document_id": document_id,
                    },
                    now=ts,
                )
                created += 1
            edge_id = f"edge-has-clause:{snapshot_id}:{clause_id}"
            if (actor.group_id, actor.school_id, edge_id) not in self._edges:
                self.add_edge(
                    actor,
                    edge_id,
                    doc_node_id,
                    clause_node_id,
                    "HAS_CLAUSE",
                    source_ref=source_ref,
                    now=ts,
                )
                created += 1
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.graph.policy_ingested",
            subject_id=doc_node_id,
            payload={
                "snapshot_id": snapshot_id,
                "document_id": document_id,
                "revision": str(getattr(snapshot, "revision", "")),
                "content_hash": str(getattr(snapshot, "content_hash", "")),
                "created": created,
            },
            occurred_at=ts,
        )
        return created

    def remove_subject(
        self,
        actor: ActorContext,
        subject_ref: str,
        *,
        now: Optional[datetime] = None,
    ) -> tuple[int, int]:
        ts = self._now(now)
        removed_nodes: set[str] = set()
        for key, node in list(self._nodes.items()):
            group_id, school_id, node_id = key
            if group_id != actor.group_id or school_id != actor.school_id:
                continue
            values = {str(v) for v in node.properties.values() if isinstance(v, str)}
            if subject_ref in values or node_id == subject_ref:
                del self._nodes[key]
                removed_nodes.add(node_id)
        removed_edges = 0
        for key, edge in list(self._edges.items()):
            group_id, school_id, _edge_id = key
            if group_id != actor.group_id or school_id != actor.school_id:
                continue
            if edge.source_id in removed_nodes or edge.target_id in removed_nodes:
                del self._edges[key]
                removed_edges += 1
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.graph.subject_erased",
            subject_id=subject_ref,
            payload={
                "nodes_removed": len(removed_nodes),
                "edges_removed": removed_edges,
            },
            occurred_at=ts,
        )
        return len(removed_nodes), removed_edges
