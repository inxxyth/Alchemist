# ADR 0015 — Phase 4 network-and-depth contracts (synthetic scope)

- Status: accepted for synthetic/sandbox scope
- Date: 2026-12-17
- Branch: `phase-1-foundation`

## Context

Phase 4 deepens capability after the Phase 0–3 core and enterprise controls.
All work in this slice is synthetic-scope backend contracts and deterministic
tests; real marketplaces, live regulator credentials, local GPU hardware,
production telephony/OCR/transcription providers and Arabic dialect review
remain external/owner gates. No Phase 1–3 invariant is relaxed.

## Decisions

1. **Skill marketplace is a signed quarantine pipeline.** `MarketplaceService`
   exports portable packs of versioned skill packages with provenance and an
   HMAC signature (synthetic stand-in for managed KMS). Imports verify the
   signature/digest and land `quarantined`; scanning runs validation,
   PII/secret/injection checks and provenance checks; a named curator
   certifies a clean scan; install rehomes packages into the target school
   registry as `draft`/`unscheduled` only. Protected core skills cannot be
   replaced by marketplace installs. Group sharing is explicit per target
   school and scoped to the actor's group. Curator telemetry/reward points are
   recorded and passed to an optional hook without storing secrets.
2. **Advanced analytics are advisory and human-reviewed.**
   `ForecastService` (`forecast_series`) is a deterministic OLS linear-trend
   planning estimate with minimum-history checks and explicit caveats.
   `EarlyWarningService` uses an explicit weighted-indicator model card and
   always returns `human_review_required=true` /
   `automated_decision_allowed=false`; reviews are recorded separately and
   stage no automated action. `fairness_review` suppresses small cells under
   the threshold and flags disparity for human review without re-identification.
   `optimise_cover` is deterministic, constrained-first and proposals-only.
   `InspectionSimulationService` answers only from live Policy MCP snapshots
   plus verified evidence IDs, otherwise returning the standard plain-language
   refusal.
3. **Voice, meetings and multimodal ingestion preserve controls.** Voice
   briefings scrub PII, support AR/EN direction and produce deterministic text
   scripts offline with no TTS call; missing evidence refuses. Meeting
   transcripts scrub PII, quarantine embedded instructions, and extract
   decision/action/commitment proposals that only enter the Gate as L2
   internal proposals after named-human review. Photo/PDF documents are
   quarantined without logging raw content; extraction scrubs text and
   quarantines injection; a different named human verifies extracted fields
   before an L3 RECORD_WRITE import can be staged; nothing writes directly.
   Two-way parent conversations reuse the existing inbound triage and
   Gate/disclosure/outbox messaging path; injected drafts are rejected.
4. **UAE-local inference routes behind the product API.** `LocalModelGateway`
   and `LocalInferenceTransport` keep PII scrub, budget caps, audit and
   `MSOE_LLM_EXTERNAL=off` zero-call behavior. `ResidencyModelGateway` exposes
   the same `complete(...)` shape: restricted task classes never fall back
   externally, normal tasks prefer local and may fall back to OpenRouter only
   when external fallback and the explicit ZDR attestation are enabled, and an
   authorization hook runs before any transport call. Route evaluation and the
   residency profile are labelled synthetic/not-provisioned; local inference
   never bypasses Gate, ACL or refusal contracts.
5. **GCC expansion uses configurable country profiles, not hardcoded UAE
   assumptions.** `COUNTRY_PROFILES` covers AE/SA/QA/KW/BH/OM with timezone,
   school week, weekend, locale/dialect, curfew, currency, residency region and
   regulator defaults; schools can override via tenant-scoped
   `RegionalConfigService`. `dialect_profile`/`resolve_dialect` support GCC
   Arabic tags with an explicit Modern Standard Arabic fallback and flag that
   native review is required. Regulator connectors reference credential env
   names only and reuse `PolicyHttpTransport`/`PolicyMCPClient` cache/refusal
   behavior; local partners are tenant-scoped and reject secret literals.
   `alan_platform.i18n.resolve_locale` now recognises the GCC Arabic tags.

## Consequences

- Phase 4 synthetic contracts pass normal and offline suites with no new
  third-party dependency, config key, schema/migration or destructive change.
- The review front end is unchanged; no Phase 2–4 capability is wired into
  the preview by this slice.
- External gates still apply: real marketplace/curator program, certified
  production connectors, local UAE GPU procurement/DPA updates, live regulator
  credentials, production TTS/transcription/OCR providers, native Arabic
  dialect review, real partner validation and cloud KMS.
