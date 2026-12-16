# ADR 0012 — Phase 1 work queue, artifact export and parent comms contracts

- **Status:** accepted (synthetic Phase 1)
- **Date:** 2026-12-16
- **Context:** Phase 1 P1.9 and P1.10 need durable work tracking, deterministic
  report exports and an approval-gated parent messaging path without adding a
  third-party dependency or bypassing the Gate.

## Decisions

1. **Work Queue (`agent_core/work_queue.py`)**
   - Every work item carries `group_id`/`school_id`, owner, status, due date,
     source and evidence refs; the decision log is append-only and exposes no
     mutation API.
   - Completion of any item with `requires_gate=True` or a linked approval
     requires (a) the Gate approval to be `APPROVED` with a valid content hash,
     and (b) a `SUCCEEDED` outbox record for that approval. The decision entry
     records both `approval_id` and `outbox_id`; `work_item.completed` is
     audited. Failed/dead-lettered outbox rows cannot complete an item.
   - Handoff and state changes require the current owner or a leadership role;
     external/parent identities are rejected; cross-tenant access raises
     `TenantViolation` and logs `tenant.cross_denied`.

2. **Artifact exports (`domain_engines/investigation/artifacts.py`)**
   - Formats: DOCX, PPTX, XLSX, PDF, HTML, generated with the Python standard
     library only (OOXML ZIP packages, minimal PDF, HTML).
   - Output is deterministic for a given spec (fixed ZIP timestamps, stable
     ordering, SHA-256 checksum) with school branding, bilingual English/Arabic
     content and a provenance footer (school, generator, timestamp, sources,
     evidence ids). Provenance source refs and ISO timestamp are mandatory.
   - PDF keeps full bilingual text in UTF-16BE document metadata and renders
     Latin body text; HTML/DOCX/PPTX/XLSX carry both language variants inline.

3. **Parent communications (`domain_engines/comms/parent_messaging.py`)**
   - `ParentMessagingService.stage_message` requires a staff actor permitted on
     the `COMMS` domain and an allowed `DisclosureService` decision (verified
     channel, approved template, verified external recipient, consent,
     curfew/bypass, anti-fatigue, PII scrub). Blocked requests create zero
     approvals and zero receipts and are audited.
   - Allowed messages are staged through `ApprovalService` (L3 external send)
     and executed only via the outbox `GuardedHandler`; direct handler calls
     raise `DirectHandlerCallRejected`.
   - `ReceiptLedger` enforces monotonic states
     `STAGED → SENT → DELIVERED → READ` with terminal `FAILED`/`DEAD_LETTER`;
     downgrades raise `MONOTONIC_RECEIPT`. Retryable failures stay staged and
     audit `comms.delivery_failed`; exhausted retries mark `DEAD_LETTER` and
     audit `comms.dead_lettered`.
   - `InboundReplyService` scrubs PII before storage, triages to staff roles
     (safeguarding urgent, clinic, attendance, registrar), enforces tenant
     access and a default 30-day retention purge with audit tombstones. Parents
     never get staff workspace access.

## Consequences

- Services remain in-memory/synthetic adapters; persistent Postgres and live
  provider transports stay external gates (see Phase 1 evidence).
- New UI screens for the work queue and provider webhooks can build on these
  contracts without changing the Gate/outbox/audit invariants.
