# ADR 0023 — Phase 5 P5.8 production hardening, synthetic KMS, uploads and security scan

- Status: implemented for P5.8 (2026-12-18); synthetic/local security
  primitives only; no production HSM, malware scanner or penetration-test
  claim
- Branch: `phase-1-foundation`
- Scope: synthetic/sandbox data and values only; no real student/parent/staff
  PII, no secrets, no `.env*` reads, no new dependency, config key or schema
  rewrite.

## Context

P5.1–P5.5/P5.19 delivered the fail-closed API/config skeleton, additive schema
and RLS, auth middleware, repositories, durable workers and sentinels. Phase 3
already defined the BYOK envelope contract and D4 masking in
`alan_platform.deployment` / `alan_platform.pii` / `alan_platform.policy`.
P5.8 adds the production-hardening layer without changing existing routes,
config keys or migrations: D4 field encryption, config validation, PII/secret
log redaction, security middleware, upload validation/quarantine and an
offline dependency SBOM/secret scanner.

## Decisions

1. **KMS adapter contract, explicitly synthetic local implementation.**
   `app/security.py` defines `KmsAdapter` (matching `SyntheticKms`'s
   `derive`/`wrap`/`unwrap` shape), `SyntheticLocalKms(SyntheticKms)` with
   `provider="synthetic-local"` and `is_synthetic=True`, and a fail-closed
   `ExternalKmsAdapter` stub that raises plain-language `KMS_NOT_CONFIGURED`
   with no network call until an external cloud KMS/HSM adapter is injected
   under external gate E9. `repr` never renders root key material. No
   `cryptography` or other third-party crypto dependency is imported; the
   existing HMAC-SHA256 stream + tag contract in `SyntheticKms` is reused.
   This is explicitly not a production HSM and does not claim FIPS/AES-GCM.
2. **Tenant/AAD-bound D4 field encryption.** `D4FieldCipher` reuses
   `ByokKeyManager` for tenant-scoped key registration, rotation, version
   checks, cross-tenant denial and authenticated envelopes. A canonical AAD
   document binds tenant `group/school`, field name, record id and optional
   sorted string context; it is length-prefixed into the encrypted frame and
   compared with `hmac.compare_digest` on decrypt. Wrong tenant ->
   `TENANT_DENIED`; wrong field/record/context -> `AAD_MISMATCH`; tampered
   ciphertext/tag/nonce -> `TAMPERED`; unknown version -> `INVALID_KEY_VERSION`;
   malformed dict -> `INVALID_ENVELOPE`. Key rotation increments the active
   version; old envelopes remain readable while new writes use the new
   version. `EncryptedField.__repr__` redacts ciphertext and errors never echo
   plaintext, keys, tokens or actor secrets. `encrypt_record_fields` /
   `decrypt_record_fields` provide a storage-agnostic top-level utility for
   D4/sensitive fields (markers from `pii.D4_KEY_MARKERS` and
   `policy.MASKED_D4_FIELDS`); envelopes can be stored later in existing JSONB
   columns with no schema rewrite.
3. **Config validation helpers.** `validate_security_config`,
   `require_secure_config`, `safe_config_diagnostics` and
   `SecurityConfigError(ConfigError)` sit on top of `app.config` as a
   fail-closed second line of defence for directly constructed `Settings`:
   production requires PostgreSQL URL, >=32-char session secret, non-synthetic
   auth mode, valid port/host and explicit HTTPS CORS/host-embed origins;
   wildcards/paths/userinfo/whitespace are rejected. Errors name only the env
   variable and never echo values; diagnostics use `to_public_dict()`.
4. **PII/secret log guard.** `scrub_log_text` composes
   `alan_platform.pii.scrub_text` (email, UAE phone, Emirates ID, long ids)
   with safe regex redaction for DSNs, bearer/basic auth, JWT/known token
   shapes, cookies, private-key blocks, key-value secret assignments and
   secret-like values, plus optional `extra_terms` for configured secrets.
   `sanitize_prompt_text` applies the same scrub before prompt logging/storage;
   `redact_log_value` recursively redacts structured values and sensitive
   keys; `PIIRedactingFilter` scrubs formatted messages, exception text and
   custom extras; `install_pii_log_guard(logger, secrets=...)` attaches it to a
   logger and existing handlers. Secrets never appear in filter reprs.
5. **Pure ASGI security middleware.** `SecurityMiddleware` and
   `install_security_middleware(app, settings, max_body_bytes=...)` are
   idempotent and safe around `create_app` before serving. It emits exactly
   one of each owned header, strips conflicting inner/P5.1 copies, keeps the
   P5.1 CSP (`frame-ancestors` from `MSOE_HOST_EMBED_ORIGINS`, default
   `'none'`), never sends `X-Frame-Options`, adds HSTS only in production, and
   adds security headers to all middleware errors (CSRF/CORS/413/500). CORS is
   closed by default, exact-origin scoped from `MSOE_CORS_ORIGINS`, supports
   preflight with the approved method/header allowlist, and denies unknown
   origins with plain-language envelopes. Unsafe methods with a disallowed
   Origin are refused `CSRF_FAILED`; cookie CSRF/audit remains owned by
   P5.3 `AuthMiddleware` (helper `verify_csrf_double_submit` available).
   Requests are bounded by `Content-Length` and a limited pre-read replay
   (`PAYLOAD_TOO_LARGE` 413); no request body exceeds the configured limit.
6. **Upload/attachment validation and quarantine findings.** `validate_upload`
   is a pure in-memory bytes/MIME/filename validator with no storage write,
   no network and no `python-multipart` import. It enforces a 5 MiB default
   limit, rejects empty/oversized/archive (zip/gzip/7z/rar) content without
   unpacking, path traversal/absolute/encoded traversal/control names, unsafe
   characters, hidden/trailing-dot names, dangerous script/HTML/SVG/executable
   extensions anywhere, double extensions, and mismatched extension/declared
   MIME/magic bytes. Magic checks cover PDF (`%PDF-`), JPEG (`FF D8 FF`), PNG
   signature and HEIC/HEIF ISO-BMFF `ftyp` brands. Rejections return
   `UploadValidationResult` plain-language messages plus blocking
   `QuarantineFinding`s; accepted files carry honest advisory findings stating
   only structural checks ran and no malware scan was performed. Filenames are
   sanitized to safe ASCII names; `assert_upload_accepted` raises safe
   `UploadRejected` before any caller storage operation.
7. **Offline stdlib secret scanner and requirements SBOM.**
   `app/security_scan.py` (CLI `python3 -m app.security_scan`) scans allowed
   text source paths for private keys, credentialed DSNs, known API/GitHub/
   Slack/AWS/JWT/bearer token patterns and secret assignments. It skips `.env*`
   anywhere (including explicitly passed paths), VCS/dependency/cache dirs,
   binary suffixes, symlinks and oversized/binary files **before reading**;
   findings contain only code/path/line/plain-language message (never matched
   values or file content). `build_sbom(requirements.txt)` emits a
   deterministic `alan-requirements-sbom/v1` JSON document (sorted components,
   normalised names, extras/specifiers/exact versions/purls, no timestamps).
   CLI exits 0 clean, 1 findings, 2 input error and prints deterministic JSON
   with no secret values. No network and no new dependencies.
8. **No new migration or config key.** No schema change is needed: D4 field
   encryption envelopes are a storage helper for existing JSONB/text columns
   and future owning routes/repositories; existing migrations 0001–0005 are
   untouched. No new env name or dependency was added.

## Coverage and tests

`evals/phase5/test_p5_8_security.py` (offline, deterministic, no skips, no
network, no `.env*` reads) covers: synthetic KMS/provider reprs and external
stub fail-closed; D4 encryption round-trip, storage JSON round-trip, wrong
tenant/AAD/field/record, tamper/version/key-ref/malformed errors, rotation and
unauthorized rotation; record utility; production config fail-closed cases and
non-echo; PII/secret log filter for emails/phones/EIDs/DSNs/bearer/API keys/
cookies/private values/structured extras/exceptions/prompts; middleware
success/error headers without duplicates, closed/scoped CORS, preflight
allow/deny, CSRF origin, body limit exact/chunked and `create_app` compatibility;
upload valid types + honest findings, traversal/extension/magic/MIME/archive/
empty/oversized attacks and sanitization; scanner fixture catches synthetic
secrets without printing them, skips `.env*`/`node_modules`, never reads env
values, deterministic SBOM and CLI exit codes; scanner is clean on its own
security modules.

## Open items / deferred

- Real cloud KMS/HSM provider wiring and production key custody remain external
  gate E9; `ExternalKmsAdapter` only fails closed.
- Multipart form parsing and route/storage wiring of `validate_upload` belong
  to the API route/ingest packages (`python-multipart` is approved in
  `requirements.txt` but not installed in the current local env; no import was
  added here). A real malware-scanner provider port is not claimed; only
  structural validation and honest advisory findings exist.
- Lead wiring: call `install_pii_log_guard()` and
  `install_security_middleware(app, settings)` before serving; P5.3
  `AuthMiddleware` continues to own cookie CSRF/session enforcement/audit and
  `RequestContextMiddleware` rate limits remain as shipped.
- Request body buffering is bounded by `max_body_bytes` (default 10 MiB) for
  deterministic 413 handling; streaming upload endpoints should use a dedicated
  bounded spool when P5.11/P5.25 wire real uploads.
