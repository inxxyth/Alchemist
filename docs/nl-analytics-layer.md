# Full Natural-Language Analytics Layer — future plan

Status: design proposal. The shipped co-pilot handles explicit grade-roster
questions from PostgreSQL and risk/policy questions from Neo4j. This document
describes the layer that would replace the current rule-based classifier and
SQL fallback with a governed, general-purpose analytics interface.

## Why

The current co-pilot is deliberately narrow:

- intent and grade parsing are deterministic regexes;
- graph answers require a Student → RiskFlag → Standard → Policy path;
- roster questions use a scoped `students` count;
- anything outside those paths is refused.

That is safe, but questions such as "which grade had the largest attendance
drop after the holiday?", "compare fee delinquency for Grade 9 boys and girls",
or "which teachers are covering the most absences this month?" need a wider
semantic layer without giving an LLM free SQL access.

## Goals

1. Answer common operational questions from a governed metric layer.
2. Return evidence and row-level provenance for every number.
3. Refuse when evidence is missing or the caller lacks row-level permission.
4. Keep all analytics read-only, school-scoped, and bounded.
5. Make every answer reproducible from an evidence object.

## Non-goals

- Natural-language writes. Mutations stay behind the approval workflow.
- Cross-tenant analytics. Every query is scoped by `school_id`.
- A free-form LLM-to-SQL oracle. Models select from a reviewed metric catalog.
- Real-time streaming. The layer serves interactive questions over the synced
  warehouse and current SIS snapshot.

## Architecture

```text
question
  └─ intent + entity resolver
       ├─ metric catalog lookup (semantic layer)
       ├─ dimension resolver (grade, gender, term, risk type, date range)
       ├─ permission/row-scope check
       └─ query compiler
            ├─ allowlisted SQL plan (parameterised, LIMIT, statement timeout)
            ├─ graph path plan (Neo4j, existing pattern)
            └─ evidence object
                 └─ deterministic answer composer
                      └─ optional LLM polish, number-guarded
```

### 1. Semantic metric catalog

Versioned YAML/JSON definitions compiled at startup. Each metric declares:

- `name`, `description`, synonyms, and example questions;
- source (`postgres.students`, `postgres.attendance`, `neo4j.risk_path`);
- grain and supported dimensions;
- parameterised SQL template or graph query;
- default time window and allowed maximum window;
- required permission and row-level scope;
- units, null policy, suppression threshold.

Initial catalog: enrolment counts, attendance rate, chronic absence, fee
delinquency, vaccination status, staff absence, substitute coverage,
notification volume, approval latency, and policy coverage.

### 2. Entity and dimension resolver

Deterministic first, model-assisted second:

- grades, grade ranges, and school bands (`elementary`, `middle`, `high`);
- terms, semesters, date ranges, "this month", "last term";
- gender, nationality, curriculum track, emirate, school;
- risk types and policy references.

Ambiguous terms return a clarification request rather than guessing. All
resolved entities include the source span that produced them.

### 3. Query compiler and guardrails

- Only catalog templates compile; generated SQL is never executed directly.
- Every query receives `school_id`, `LIMIT`, and a statement timeout.
- Read-only database role, no DDL/DML grants.
- Disallow cross-school joins and unbounded scans.
- Cache identical evidence requests for a short TTL.
- Reject questions whose metric requires a permission the caller lacks.

### 4. Evidence contract

Extend the current response with:

```json
{
  "status": "GROUNDED",
  "answer": "...",
  "evidence": [
    {
      "source": "postgres.attendance",
      "metric": "attendance_rate",
      "dimensions": {"grade_level": 9, "term": "2026-T1"},
      "value": 91.4,
      "unit": "percent",
      "sample_size": 42,
      "query_id": "attendance_rate.v3",
      "as_of": "2026-11-01T12:00:00Z"
    }
  ],
  "citations": [],
  "data_sufficiency": "SUFFICIENT"
}
```

The current `sql_evidence` and `graph_evidence` fields remain for compatibility;
the generalized `evidence` array is additive.

### 5. Answer composition

1. Compose a deterministic sentence from evidence: metric, scope, value, unit,
   and as-of time.
2. Optionally ask an LLM to improve prose.
3. Post-validate: every number in the polished answer must appear in the
   evidence object; otherwise discard the polishing and return the
   deterministic sentence.
4. Refuse only when the evidence array is empty after all allowed sources.

### 6. Permissions

- Principal/COO: aggregate and row-level risk evidence within school scope.
- Compliance: compliance metrics and policy links.
- Teacher: only their own classes and aggregate counts.
- Service: catalog-level metrics without personal data.
- All responses redact student identifiers unless the caller holds the
  appropriate permission.

## Phased delivery

### Phase N1 — catalog foundation

- Define the metric catalog schema and loader with validation tests.
- Port roster counts, attendance rate, fee delinquency, and vaccination status.
- Add `evidence` to the API response while keeping `sql_evidence`.
- Acceptance: 20 golden questions return the expected metric, scope, and value.

### Phase N2 — resolver and compiler

- Add date/term/dimension resolution and clarification responses.
- Add query templates, timeouts, row limits, and permission checks.
- Acceptance: ambiguous questions ask for clarification; unauthorised
  dimensions are refused; every executed query is reproducible by `query_id`.

### Phase N3 — composition and UX

- Deterministic answer templates plus number-guarded LLM polish.
- Evidence explorer in the SPA: metric, scope, sample size, as-of, query id.
- Acceptance: every printed number maps to an evidence row; adversarial
  tests cannot get an unsupported number into the answer.

### Phase N4 — operations

- Query metrics, cache hit rate, refusal reasons, latency, and error budget.
- Catalog review workflow and deprecation policy.
- Acceptance: dashboards show p95 latency, refusal rate, and failed queries;
  a catalog change cannot ship without golden tests.

## Test strategy

- **Golden questions:** fixed questions, fixed fixture database, exact metrics.
- **Determinism:** freeze clocks, no network, seeded fixtures, bounded queries.
- **Adversarial:** prompt injection, cross-school requests, unbounded date
  ranges, unsupported dimensions, and requests for personal data.
- **Grounding:** assert every number in the answer exists in evidence.
- **Permissions matrix:** one test per role × metric sensitivity.

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| LLM invents a metric or filter | catalog-only compilation; reject unknown metrics |
| Cross-school data leak | server-injected school scope; no caller-supplied school override |
| Expensive query | statement timeout, row limit, reviewed templates, cache |
| Stale graph vs live roster | label source and `as_of`; roster reads from PostgreSQL |
| Overconfident prose | number-guard; deterministic fallback sentence |
| Ambiguous question | clarification response instead of a guess |

## Acceptance for the full layer

A principal can ask a free-form question about a supported metric, receive a
short answer with an evidence object naming source, metric, scope, sample size,
and as-of time, and can open the evidence in the UI. An unsupported or
unauthorised question is refused with a reason. No query can mutate data or
cross the caller's school scope.
