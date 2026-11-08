# Epic 0 & Epic 1 (Episodes 1.1–1.3) — Architectural Implementation Specification

**Status:** Architect Pass Only (Zero production code modified)  
**Target Scope:**
- **Epic 0 (Episodes 0.1–0.2):** Multi-Model Task-Tier Router (`FAST_JSON`, `VISION_SANITY`, `POLICY_SYNTHESIS`) + strict `chat_json()` helper with deterministic fallback in `llm_client.py`.
- **Epic 1 (Episodes 1.1–1.3):** WhatsApp Business Cloud API Inbound Webhook (`POST /api/v1/comms/whatsapp/webhook` + `GET` challenge verification) with `X-Hub-Signature-256` HMAC verification and replay protection (`security.py`, `main.py`), UAE PDPL PII broadcast scrubber (`pii_guard.py`), and bilingual English/Arabic parent message classifier (`classify_parent_message()` in `llm_client.py`).

---

## 0. Plan-vs-Codebase Conflicts Flagged During Inspection

Every item below is a concrete discrepancy between `docs/planning/uae-edtech-gap-analysis-and-execution-plan.md` (and prompt assumptions) and the live repository as inspected:

1. **No `tests/` Directory Exists; Tests Live at Repo Root and Use `unittest` (`Makefile:40-50`, `requirements.txt:1-7`):**
   - **Plan/Prompt assumption:** References a `tests/` directory and `pytest` execution.
   - **Codebase reality:** There is no `tests/` directory. All 15 test suites reside at the repository root as `test_*.py` (e.g., `test_security.py:1-106`, `test_query_scope.py:1-54`, `test_api.py:1-292`, `test_fixes.py:1-535`) and are executed directly via `python3 -u test_*.py` in `Makefile:40-50`. Furthermore, `requirements.txt:1-7` does not install `pytest`.
   - **Resolution:** Place new test files at the repository root (`test_llm_router.py`, `test_whatsapp_bridge.py`) and author them using `unittest.TestCase` (identical to `test_security.py:19` and `test_query_scope.py:10`). `pytest` natively discovers and runs `unittest.TestCase` classes at root, while `python3 -u test_*.py` and `python3 -m unittest` continue to work without installing new packages.

2. **`security.py` Has Zero Replay Protection or Webhook HMAC Logic Today (`security.py:1-71` vs `auth_gibbon.py:42-43, 118-134`):**
   - **Plan claim (`docs/planning/uae-edtech-gap-analysis-and-execution-plan.md:107`):** *"Add POST /api/v1/comms/whatsapp/webhook in main.py with HMAC signature verification (X-Hub-Signature-256) and replay protection (security.py)."*
   - **Codebase reality:** `security.py:1-71` only implements `RateLimiter` (`security.py:18-50`), `rate_limiter` (`security.py:53`), `csrf_token()` (`security.py:56-63`), and `verify_csrf()` (`security.py:66-70`). Nonce replay protection currently lives exclusively inside `auth_gibbon.py:42-43, 118-134` (`_SEEN_NONCES`, `_purge_nonces`, `_consume_nonce`, `reset_replay_cache`), and `X-MSOE-Signature` HMAC verification is inlined inside `main.py:224-243`.
   - **Resolution:** Episode 1.1 must add `ReplayProtection` (`ReplayGuard` class + module-level `webhook_replay_guard`) and `verify_whatsapp_signature()` to `security.py`.

3. **`require_api_key` Middleware Blocks Unauthenticated Webhooks Before Route Handlers Run (`main.py:111-118, 165-305`):**
   - **Plan claim (`docs/planning/uae-edtech-gap-analysis-and-execution-plan.md:107`):** Adds `POST /api/v1/comms/whatsapp/webhook` in `main.py` with `X-Hub-Signature-256`.
   - **Codebase reality:** `require_api_key` (`main.py:165-305`) intercepts every `/api/v1/*` request not listed in `_PUBLIC_PATHS` (`main.py:111-112`) or `_AUTH_EXCHANGE_PATHS` (`main.py:114-118`). If `X-API-Key` and `msoe_session`/`Bearer` are absent (as is true for Meta WhatsApp Cloud API webhooks, which authenticate via `X-Hub-Signature-256: sha256=<hex>`), `main.py:255-257` immediately returns `401 Missing X-API-Key or session token`. Additionally, browser sessions (`msoe_session` / `Bearer`) fall through to `_required_permission(path)` (`main.py:136-140`), which defaults unmapped routes to `"approvals"` rather than rejecting browser sessions like `/api/v1/sis/webhook` does at `main.py:273-279`.
   - **Resolution:** Add `_WHATSAPP_WEBHOOK_PATH = "/api/v1/comms/whatsapp/webhook"` handling in `require_api_key` (`main.py:165-305`) and allow `X-Hub-Signature-256` in `CORSMiddleware` (`main.py:93-100`). Browser sessions must be rejected with `403` (`webhook_requires_hmac_or_service_key`), `GET` challenge verification (`hub.mode=subscribe`) is handled via `MSOE_WHATSAPP_VERIFY_TOKEN`, and `POST` requests must pass `X-Hub-Signature-256` HMAC verification + `security.webhook_replay_guard` before the route handler executes.

4. **`audit_log.py` Enforces a Closed `EVENT_TYPES` Frozenset (`audit_log.py:42-47, 102-103`):**
   - **Plan claim (`docs/planning/uae-edtech-gap-analysis-and-execution-plan.md:108-109`):** *"log redactions to audit_log.py."*
   - **Codebase reality:** `audit_log.py:43-47` defines `EVENT_TYPES = frozenset({EVENT_APPROVAL, EVENT_SIDE_EFFECT, EVENT_SYNC, EVENT_AUTH})`. In `audit_log.record()` (`audit_log.py:102-103`), passing any other `event_type` raises `ValueError(f"unknown audit event_type: {event_type!r}")`, which is caught at `audit_log.py:121-124`, logged to `stderr` as `[audit] WRITE FAILED`, and returns `False` **without inserting a row**.
   - **Resolution:** Extend `audit_log.py:43-47` with `EVENT_PII_REDACTION = "pii_redaction"` in `EVENT_TYPES` (while keeping the existing 4 constants intact). Inbound webhook executions log under `EVENT_SYNC` (`action="comms.whatsapp.webhook"`) and HMAC/replay rejections log under `EVENT_AUTH` (matching `main.py:151-162` and `main.py:2565-2583`).

5. **Module-Import-Time Model Constants in `llm_client.py` (`llm_client.py:37-49, 200-217, 466-476`):**
   - **Codebase reality:** `DEFAULT_MODEL` (`llm_client.py:37-40`) and `FALLBACK_MODEL` (`llm_client.py:41-44`) are evaluated once when `llm_client` is imported, whereas `OPENROUTER_API_KEY` and `MSOE_LLM_EXTERNAL` are re-evaluated inside `LLMClient.__init__()` (`llm_client.py:201-205`) when `reset_llm()` (`llm_client.py:473-476`) is called.
   - **Resolution:** Tier model slots (`MSOE_MODEL_FAST`, `MSOE_MODEL_VISION`, `MSOE_MODEL_REASONING`) must be resolved dynamically inside `LLMClient.__init__()` so `reset_llm()` picks up environment overrides in tests.

6. **Emirates ID Storage vs. Redaction Formats (`schema.sql:14` vs Plan Episode 1.2):**
   - **Plan claim (`docs/planning/uae-edtech-gap-analysis-and-execution-plan.md:108`):** Mentions `Emirates IDs (784-...)`.
   - **Codebase reality:** `schema.sql:14` defines `emirates_id VARCHAR(15)` (unhyphenated 15-digit string `784YYYYNNNNNNNC`, enforced at `sis_adapter.py:282`), whereas user-typed WhatsApp text contains both hyphenated (`784-1984-1234567-1`) and unhyphenated/space-separated (`784198412345671`) variants.
   - **Resolution:** `pii_guard.py` regexes must match both hyphenated/spaced (`784[-\s]?\d{4}[-\s]?\d{7}[-\s]?\d`) and raw 15-digit (`\b784\d{12}\b`) Emirates IDs, as well as `+971`, `00971`, and local `05X`/`04` UAE phone numbers.

7. **Missing `school_id` in `ApprovalStore` Payloads Defaults to `'default'` (`main.py:409-413, 800-825`):**
   - **Codebase reality:** `ApprovalStore.stage()` (`main.py:409-413`) populates `approval_actions.school_id` solely from `str(payload.get("school_id") or "default")[:64]`. Note that `audit_compliance` (`main.py:800-825`) currently omits `"school_id"` in `note_payload`.
   - **Resolution:** Every payload staged or returned by WhatsApp webhook handlers (and prepared for Episode 1.4) must explicitly stamp `"school_id": school_id` inside the payload dict.

---

## 1. Exact Files to Create / Modify, Concrete Function Signatures, and Environment Variables

### 1.1 Environment Variables Contract

All secrets and model overrides are read by environment variable name only (never hardcoded, preserving secret hygiene per `llm_client.py:16-17` and `docs/security.md:21-24`):

| Env Var Name | Default Value | Used In | Purpose |
|---|---|---|---|
| `MSOE_LLM_EXTERNAL` | `"on"` | `llm_client.py:50` | Existing kill-switch; `"off"`/`"false"`/`"0"`/`"no"`/`"disabled"`/`"deterministic"` forces offline `DeterministicLLM` (`llm_client.py:51-57`). |
| `OPENROUTER_API_KEY` | `None` | `llm_client.py:36, 201` | Existing OpenRouter bearer token (`llm_client.py:265`). |
| `OPENROUTER_MODEL` | `"nvidia/nemotron-3.5-lightning"` | `llm_client.py:37-40` | Existing default model; acts as fallback default when a tier env var is unset. |
| `OPENROUTER_FALLBACK_MODEL` | `"nvidia/nemotron-3.5-super-vl"` | `llm_client.py:41-44` | Existing secondary model when primary fails in `_chat_or_none()`. |
| `MSOE_MODEL_FAST` | `os.environ.get("OPENROUTER_MODEL", "deepseek/deepseek-chat")` | `llm_client.py` | **New (Ep 0.1):** Model slot for `FAST_JSON` tier (high-speed JSON classification: `classify_executive_query`, `classify_parent_message`). |
| `MSOE_MODEL_VISION` | `os.environ.get("OPENROUTER_FALLBACK_MODEL", "nvidia/nemotron-3.5-super-vl")` | `llm_client.py` | **New (Ep 0.1):** Model slot for `VISION_SANITY` tier (DOM/OCR sanity checks). |
| `MSOE_MODEL_REASONING` | `os.environ.get("OPENROUTER_MODEL", "google/gemini-2.5-pro")` | `llm_client.py` | **New (Ep 0.1):** Model slot for `POLICY_SYNTHESIS` tier (`summarize_violations`, `draft_parent_notification`, `rewrite_lesson`, `answer_grounded`). |
| `MSOE_WHATSAPP_APP_SECRET` | `""` | `security.py`, `main.py` | **New (Ep 1.1):** Default HMAC-SHA256 secret used to verify `X-Hub-Signature-256` on `POST /api/v1/comms/whatsapp/webhook`. |
| `MSOE_WHATSAPP_SECRETS` | `""` | `main.py` | **New (Ep 1.1):** Optional per-school secret map `"school_a:secret1,school_b:secret2"` (mirrors `MSOE_API_KEYS` format in `main.py:143-155`). |
| `MSOE_WHATSAPP_PHONE_MAP` | `""` | `main.py` | **New (Ep 1.1):** Optional mapping `"phone_number_id:school_id,..."` to resolve `school_id` from Meta webhook `metadata.phone_number_id`. |
| `MSOE_WHATSAPP_VERIFY_TOKEN` | `""` | `main.py` | **New (Ep 1.1):** Shared token for `GET /api/v1/comms/whatsapp/webhook` Meta hub challenge (`hub.verify_token`). |
| `MSOE_WEBHOOK_REPLAY_TTL_S` | `"300"` | `security.py` | **New (Ep 1.1):** Replay cache TTL window in seconds (default 5 minutes) for inbound webhook message IDs / payload digests. |

---

### 1.2 File 1 (Modify): `llm_client.py` — Episodes 0.1, 0.2, and 1.3

**Current state cited:**
- Constants and kill-switch at `llm_client.py:33-57`.
- `DeterministicLLM` class at `llm_client.py:130-266`.
- `LLMClient` class at `llm_client.py:273-460`.
- `_extract_json(text: str) -> Optional[dict[str, Any]]` at `llm_client.py:350-364`.

**Additions & modifications:**

1. **Task-Tier Constants & Slot Resolution (Episode 0.1):**
   ```python
   TIER_FAST_JSON = "FAST_JSON"
   TIER_VISION_SANITY = "VISION_SANITY"
   TIER_POLICY_SYNTHESIS = "POLICY_SYNTHESIS"
   MODEL_TIERS = frozenset({TIER_FAST_JSON, TIER_VISION_SANITY, TIER_POLICY_SYNTHESIS})

   MODEL_FAST_ENV = "MSOE_MODEL_FAST"
   MODEL_VISION_ENV = "MSOE_MODEL_VISION"
   MODEL_REASONING_ENV = "MSOE_MODEL_REASONING"

   PARENT_MESSAGE_INTENTS = frozenset({
       "ABSENCE_NOTICE",
       "FEE_QUERY",
       "CONSENT_REPLY",
       "GENERAL_INQUIRY",
   })
   ```

2. **`LLMClient.__init__`, `model_for_tier`, and `status` (Episode 0.1):**
   ```python
   def model_for_tier(self, tier: Optional[str] = None) -> str:
       """Return the configured OpenRouter model name for ``tier``.

       Raises ValueError if ``tier`` is not None and not in MODEL_TIERS.
       """

   def chat(
       self,
       system: str,
       user: str,
       model: Optional[str] = None,
       *,
       tier: Optional[str] = None,
   ) -> dict[str, Any]:
       """Call OpenRouter chat/completions. Resolves model via tier when model is None."""

   def _chat_or_none(
       self,
       system: str,
       user: str,
       *,
       tier: Optional[str] = None,
   ) -> Optional[str]:
       """Try primary model for ``tier``, then ``self.fallback_model``; None on failure."""
   ```
   - `LLMClient.status(self) -> dict[str, Any]` (`llm_client.py:224-237`) keeps all 11 existing keys and adds:
     - `"model_tiers"`: `{"FAST_JSON": ..., "VISION_SANITY": ..., "POLICY_SYNTHESIS": ...}` (or mapped to `self._fallback.model` when `not self.has_api_key`).
     - `"last_tier"`: `Optional[str]`.
   - Existing methods route to their semantic tiers:
     - `classify_executive_query` (`llm_client.py:428`) -> `tier=TIER_FAST_JSON`
     - `summarize_violations` (`llm_client.py:379`), `draft_parent_notification` (`llm_client.py:406`), `rewrite_lesson` (`llm_client.py:430`), `answer_grounded` (`llm_client.py:482`) -> `tier=TIER_POLICY_SYNTHESIS`

3. **Strict JSON-Schema Validation Helper `chat_json()` (Episode 0.2):**
   ```python
   @staticmethod
   def validate_json_schema(
       data: Any,
       required_keys: dict[str, type | tuple[type, ...]],
       allowed_values: Optional[dict[str, set[Any] | frozenset[Any]]] = None,
   ) -> bool:
       """Verify ``data`` is a dict containing ``required_keys`` with matching types
       and optional enum constraints in ``allowed_values``."""

   def chat_json(
       self,
       system: str,
       user: str,
       *,
       required_keys: dict[str, type | tuple[type, ...]],
       fallback_fn: Callable[[], dict[str, Any]],
       allowed_values: Optional[dict[str, set[Any] | frozenset[Any]]] = None,
       tier: str = TIER_FAST_JSON,
   ) -> dict[str, Any]:
       """Execute a tier-routed LLM call expecting strict JSON output.

       If MSOE_LLM_EXTERNAL=off, API key is missing, network/HTTP fails, JSON
       extraction (_extract_json) fails, or validate_json_schema() returns False,
       automatically returns fallback_fn() and sets last_provider='deterministic'.
       """
   ```

4. **Bilingual English + Arabic Parent Message Classifier `classify_parent_message()` (Episode 1.3):**
   - Added on **both** `DeterministicLLM` (`llm_client.py:130`) and `LLMClient` (`llm_client.py:273`) to preserve the interchangeable interface contract (`llm_client.py:19-20, 276-277`):
   ```python
   # On DeterministicLLM:
   @staticmethod
   def classify_parent_message(
       message: str,
       *,
       reference_date: Optional[str] = None,
   ) -> dict[str, Any]:
       """Deterministic English + Arabic keyword/regex parser for inbound parent WhatsApp texts.

       Returns strict shape:
       {
           "intent": "ABSENCE_NOTICE" | "FEE_QUERY" | "CONSENT_REPLY" | "GENERAL_INQUIRY",
           "student_ref": Optional[str],
           "date": Optional[str],       # ISO YYYY-MM-DD when extractable or reference_date
           "reason": Optional[str],     # e.g. "medical", "family", "fee_inquiry", "approved", ...
           "language": "ar" | "en" | "mixed",
           "confidence": "deterministic",
       }
       """

   # On LLMClient:
   def classify_parent_message(
       self,
       message: str,
       *,
       reference_date: Optional[str] = None,
   ) -> dict[str, Any]:
       """Classify inbound parent WhatsApp text via chat_json(tier=TIER_FAST_JSON)
       with automatic fallback to DeterministicLLM.classify_parent_message()."""
   ```

---

### 1.3 File 2 (Modify): `audit_log.py` — Episode 1.2 Prerequisite

**Current state cited:** `audit_log.py:43-47` defines `EVENT_TYPES`.  
**Modification:**
```python
EVENT_APPROVAL = "approval_decision"
EVENT_SIDE_EFFECT = "side_effect"
EVENT_SYNC = "sync_run"
EVENT_AUTH = "auth_rejection"
EVENT_PII_REDACTION = "pii_redaction"
EVENT_TYPES = frozenset({
    EVENT_APPROVAL,
    EVENT_SIDE_EFFECT,
    EVENT_SYNC,
    EVENT_AUTH,
    EVENT_PII_REDACTION,
})
```
No signature changes to `audit_log.record()` (`audit_log.py:94-96`) or `audit_log.query()` (`audit_log.py:127-128`).

---

### 1.4 File 3 (Create): `pii_guard.py` — Episode 1.2

**Purpose:** UAE PDPL (Federal Decree-Law No. 45 of 2021) outbound group/broadcast text scrubber that redacts UAE phone numbers, Emirates IDs, email addresses, and third-party student names, and logs redaction counts (never raw PII) to `audit_log.py`.

**Concrete function signatures and data structures:**
```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

@dataclass(frozen=True)
class RedactionResult:
    sanitized_text: str
    redacted_count: int
    counts_by_type: dict[str, int] = field(default_factory=dict)
    pii_detected: bool = False

def strip_pii_for_broadcast(
    text: str,
    *,
    school_id: str = "default",
    actor: str = "pii_guard",
    student_names: Optional[Iterable[str]] = None,
    allowed_student_names: Optional[Iterable[str]] = None,
    log_to_audit: bool = True,
) -> dict[str, Any]:
    """Redact PII from an outbound group/broadcast message and record an audit_log entry.

    Redaction rules:
    1. UAE Phone numbers (+971..., 00971..., 05X-XXX-XXXX, 04-XXX-XXXX) -> '[REDACTED_PHONE]'
    2. Emirates IDs (784-YYYY-NNNNNNN-C or 15-digit 784YYYYNNNNNNNC)     -> '[REDACTED_EMIRATES_ID]'
    3. Email addresses                                                   -> '[REDACTED_EMAIL]'
    4. Third-party student names (in ``student_names`` or loaded from PG ``students``
       for ``school_id``, excluding ``allowed_student_names``)           -> '[REDACTED_STUDENT]'

    When ``redacted_count > 0`` and ``log_to_audit=True``, calls:
        audit_log.record(
            event_type=audit_log.EVENT_PII_REDACTION,
            action="pii_guard.strip_pii_for_broadcast",
            outcome="REDACTED",
            actor=actor,
            school_id=school_id,
            detail={"redacted_count": total, "counts_by_type": counts_by_type},
        )
    Note: Raw PII values are NEVER written to ``audit_log.detail`` (per docs/security.md:72-73).

    Returns:
        {
            "sanitized_text": str,
            "redacted_count": int,
            "counts_by_type": {"phone": int, "emirates_id": int, "email": int, "student_name": int},
            "pii_detected": bool,
        }
    """

def load_school_student_names(school_id: str) -> list[str]:
    """Fetch active student full names and first+last tokens for ``school_id`` from PostgreSQL
    ``students`` table (scoped by ``WHERE school_id = %s``). Returns [] if PG is unreachable."""
```

---

### 1.5 File 4 (Modify): `security.py` — Episode 1.1

**Current state cited:** `security.py:1-71` (`RateLimiter`, `rate_limiter`, `csrf_token`, `verify_csrf`).  
**Additions:**
```python
WHATSAPP_SECRET_ENV = "MSOE_WHATSAPP_APP_SECRET"
WEBHOOK_REPLAY_TTL_ENV = "MSOE_WEBHOOK_REPLAY_TTL_S"
DEFAULT_WEBHOOK_REPLAY_TTL_S = 300
WEBHOOK_MAX_CLOCK_SKEW_S = 300


class ReplayGuard:
    """Thread-safe TTL replay cache for webhook message IDs and payload digests."""

    def __init__(self, ttl_s: int = DEFAULT_WEBHOOK_REPLAY_TTL_S) -> None: ...
    def reset(self) -> None:
        """Test hook — clears seen keys."""
    def check_and_consume(
        self,
        replay_key: str,
        *,
        timestamp: Optional[int] = None,
        now: Optional[float] = None,
        ttl_s: Optional[int] = None,
    ) -> bool:
        """Return True and record ``replay_key`` if unseen and within timestamp window;
        return False on replay or expired/future timestamp (> WEBHOOK_MAX_CLOCK_SKEW_S)."""


webhook_replay_guard = ReplayGuard()


def verify_hub_signature_256(
    secret: str,
    raw_body: bytes,
    signature_header: Optional[str],
) -> bool:
    """Verify Meta/WhatsApp ``X-Hub-Signature-256: sha256=<hex>`` using hmac.compare_digest."""
```

---

### 1.6 File 5 (Modify): `main.py` — Episode 1.1 (and wiring to Episode 1.3)

**Current state cited:**
- `CORSMiddleware` headers at `main.py:97-99`.
- `require_api_key` middleware at `main.py:165-305`.
- `SISWebhookPayload` & `POST /api/v1/sis/webhook` at `main.py:1141-1149, 2553-2585`.

**Additions & modifications:**

1. **CORS Header Allow-List (`main.py:98-99`):**
   Add `"X-Hub-Signature-256"` to `allow_headers`.
2. **Webhook Auth & Replay Gate in `require_api_key` (`main.py:165-305`):**
   - Define `_WHATSAPP_WEBHOOK_PATH = "/api/v1/comms/whatsapp/webhook"`.
   - For `path == _WHATSAPP_WEBHOOK_PATH`:
     - If `request.method == "GET"`: allow through to route handler for Meta `hub.challenge` verification (which validates `hub.verify_token` against `MSOE_WHATSAPP_VERIFY_TOKEN` and logs `audit_log.EVENT_AUTH` on mismatch).
     - If `request.method == "POST"`:
       - Reject browser cookie/Bearer sessions with `403` (`"The WhatsApp webhook requires X-Hub-Signature-256"` / `"webhook_requires_hmac"`).
       - Resolve school secret: if `X-API-Key` is provided, resolve `school_id` via `_resolve_school_from_key(provided)` (`main.py:157-162`) and lookup school secret in `MSOE_WHATSAPP_SECRETS` (falling back to `MSOE_WHATSAPP_APP_SECRET` or the school's API key secret); if `X-API-Key` is not provided, verify `X-Hub-Signature-256` against `MSOE_WHATSAPP_SECRETS` / `MSOE_WHATSAPP_APP_SECRET`.
       - Missing `X-Hub-Signature-256` -> `_auth_rejection(request, 401, "Missing X-Hub-Signature-256 header", "missing_whatsapp_signature", ...)` (`main.py:165`).
       - Invalid HMAC -> `_auth_rejection(request, 401, "WhatsApp webhook signature verification failed", "bad_whatsapp_signature", ...)`.
       - Store verified `request.state.whatsapp_school_id` and raw body on `request.state`.
3. **Route Handlers in `main.py`:**
   ```python
   class WhatsAppWebhookResponse(BaseModel):
       status: str
       school_id: str
       processed: int
       messages: list[dict[str, Any]]

   @app.get("/api/v1/comms/whatsapp/webhook")
   def whatsapp_webhook_verify(request: Request) -> Response:
       """Meta Cloud API webhook verification challenge (hub.mode, hub.verify_token, hub.challenge)."""

   @app.post("/api/v1/comms/whatsapp/webhook", response_model=WhatsAppWebhookResponse)
   async def whatsapp_webhook_receive(request: Request) -> WhatsAppWebhookResponse:
       """Receive inbound WhatsApp Cloud API messages, enforce replay protection via
       security.webhook_replay_guard, classify parent intent via llm.classify_parent_message()
       ( after scrubbing any PII before external LLM calls via pii_guard ), and log to audit_log."""
   ```

---

## 2. Preserving the `MSOE_LLM_EXTERNAL=off` Deterministic Path

Alchemist's sovereign kill-switch (`MSOE_LLM_EXTERNAL=off` in `llm_client.py:50-57`) is a hard non-negotiable invariant (`llm_client.py:203-205`: *"Kill switch wins over any configured key — nothing leaves the box"*). Here is how each component preserves it:

1. **Episode 0.1 (`model_for_tier` & `LLMClient`):**
   - In `LLMClient.__init__()` (`llm_client.py:201-205`), `self.external_allowed = external_inference_allowed()` runs first. When `MSOE_LLM_EXTERNAL` is in `{"off", "false", "0", "no", "disabled", "deterministic"}` (`llm_client.py:51`), `self.api_key` is forced to `None` and `self.has_api_key` (`llm_client.py:221`) is `False`.
   - `LLMClient.chat()` (`llm_client.py:242-245`) checks `if not self.external_allowed: raise RuntimeError(...)` before constructing any `urllib.request.Request` (`llm_client.py:261`), regardless of which `tier` (`FAST_JSON`, `VISION_SANITY`, `POLICY_SYNTHESIS`) or `model` was requested.
   - `LLMClient.status()` (`llm_client.py:224-237`) reports `"provider": "deterministic"`, `"external_allowed": False`, and maps every entry in `"model_tiers"` to `"msoe-deterministic-v1"` when `not self.has_api_key`.

2. **Episode 0.2 (`chat_json`):**
   - `chat_json()` checks `if not self.has_api_key or not self.external_allowed:` as its very first statement. When `MSOE_LLM_EXTERNAL=off`, it immediately invokes `fallback_fn()`, sets `self.last_provider = "deterministic"`, `self.last_model = self._fallback.model`, and returns the deterministic dictionary with **zero network calls**.
   - Even when `MSOE_LLM_EXTERNAL=on` and `OPENROUTER_API_KEY` is set, if OpenRouter returns malformed JSON, markdown prose without a JSON object, `REFUSED_INSUFFICIENT_DATA`, or a JSON object that fails `validate_json_schema()`, `chat_json()` catches the failure, updates `self.last_provider = "deterministic"`, and returns `fallback_fn()`.

3. **Episode 1.2 (`pii_guard.py`):**
   - `strip_pii_for_broadcast()` is 100% deterministic regex + token matching. It never imports or calls `llm_client`. Additionally, in Episode 1.1/1.3, before an inbound WhatsApp text is ever sent to external OpenRouter in `classify_parent_message()`, `strip_pii_for_broadcast(..., log_to_audit=False)` scrubs phone numbers and Emirates IDs from the prompt (extending the Phase 6 / K.4 data-minimisation rule at `llm_client.py:384-386`).

4. **Episode 1.3 (`classify_parent_message`):**
   - `DeterministicLLM.classify_parent_message(message, reference_date=...)` implements full offline bilingual (English + Arabic) classification:
     - **Arabic detection:** Unicode block `[\u0600-\u06FF]`.
     - **`ABSENCE_NOTICE` keywords:**
       - English: `\b(absent|absence|sick|ill|fever|hospital|clinic|doctor|medical|appointment|won't attend|will not attend|not coming|staying home|excuse|excused)\b`
       - Arabic: `(غائب|غياب|مريض|مريضة|تعبان|تعبانة|حمى|حرارة|مستشفى|عيادة|طبيب|موعد طبي|لن يحضر|لن تحضر|ما يقدر يداوم|إجازة مرضية|عذر)`
     - **`FEE_QUERY` keywords:**
       - English: `\b(fee|fees|tuition|invoice|payment|installment|instalment|bursar|receipt|balance|overdue|aed|dirhams?)\b`
       - Arabic: `(رسوم|الرسوم|أقساط|قسط|فاتورة|دفع|سداد|إيصال|متأخرات|المالية|المحاسب|درهم)`
     - **`CONSENT_REPLY` keywords:**
       - English: `\b(consent|agree|approved|approve|permission|sign|signed|i confirm|field trip|yes i allow)\b`
       - Arabic: `(موافق|موافقة|أوافق|أقر|تصريح|إذن|رحلة|نعم أوافق|توقيع)`
     - **Date extraction:** ISO `YYYY-MM-DD`, `DD/MM/YYYY`, `today`/`اليوم` (-> `reference_date` or `date.today().isoformat()`), `tomorrow`/`غدا`/`غداً` (-> `+1 day`).
     - **Student reference extraction:** Matches `"for <Name>"`, `"student <Name>"`, `"child <Name>"`, `"my son/daughter <Name>"`, Arabic `"الطالب <Name>"`, `"الطالبة <Name>"`, `"ابني <Name>"`, `"ابنتي <Name>"`, or Grade mentions.
   - When `MSOE_LLM_EXTERNAL=off`, `LLMClient.classify_parent_message()` delegates via `chat_json()` directly to `DeterministicLLM.classify_parent_message()`.

---

## 3. `schema.sql` Additions and Migration Note

### 3.1 Are `schema.sql` Changes Required for Epic 0 and Epic 1 (Episodes 1.1–1.3)?

**No `schema.sql` table additions are required for Epic 0 or Epic 1 Episodes 1.1–1.3.**

- **Ground truth citation (`docs/planning/uae-edtech-gap-analysis-and-execution-plan.md:94-116`):**
  - Epic 0 (`llm_client.py`) is stateless in-process routing.
  - Episode 1.1 (`POST /api/v1/comms/whatsapp/webhook`) uses `security.webhook_replay_guard` (process-local TTL cache matching `security.RateLimiter` at `security.py:18-50` and `auth_gibbon._SEEN_NONCES` at `auth_gibbon.py:42-43`) and logs to the existing `audit_log` table (`schema.sql:233-246`).
  - Episode 1.2 (`pii_guard.py`) reads student names from the existing `students` table (`schema.sql:9-33`) and writes redaction events to the existing `audit_log` table (`schema.sql:233-246`).
  - Episode 1.3 (`classify_parent_message()`) is a pure classification function in `llm_client.py`.
  - Even Episode 1.4 stages `UPDATE_ATTENDANCE_EXCUSED` into the existing `approval_actions` table (`schema.sql:183-199`) matching students via `students.parent_phone` (`schema.sql:25`).
  - **Only Episode 1.5** (`docs/planning/uae-edtech-gap-analysis-and-execution-plan.md:114-115`) introduces the `consent_tokens` table to `schema.sql`.

### 3.2 Optional Index Addition for `students.parent_phone` + Forward-Looking Migration Note

While no new table is needed in Episodes 1.1–1.3, inbound WhatsApp sender matching (`students.parent_phone` scoped by `school_id`) benefits from a composite index in `schema.sql` (currently `schema.sql:46-51` only indexes `(school_id, emirates_id)`, `(school_id, source_student_id)`, `curriculum_track`, and `grade_level`):

```sql
-- Optional additive index in schema.sql (after line 51) for WhatsApp parent_phone lookup:
CREATE INDEX IF NOT EXISTS idx_students_school_parent_phone
    ON students (school_id, parent_phone);
```

**Migration Note:**
- Follows the repository's strict idempotent DDL contract (`schema.sql:2-4`: *"every statement is CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS / ALTER TABLE ... ADD COLUMN IF NOT EXISTS. Never DROPs data."*).
- Safe to execute against both greenfield and live PostgreSQL databases without downtime or table locks affecting existing rows.
- `retention_sweep.py:39-42` (`ALLOWED_TABLES = {"attendance_logs": ..., "audit_log": ...}`) requires no modification because all WhatsApp webhook and PII redaction audit events land in `audit_log` (`occurred_at`), which is already swept at the `MSOE_RETENTION_DAYS` horizon.

---

## 4. How `school_id` Isolation and `audit_log` Entries Are Enforced

### 4.1 `school_id` Multi-Tenant Isolation

1. **Never Trust an Unauthenticated Body's `school_id`:**
   - In `main.py:209-244`, service callers using `X-API-Key` have `request.state.school_id` bound cryptographically to their API key via `_resolve_school_from_key(provided)` (`main.py:157-162`).
   - For `POST /api/v1/comms/whatsapp/webhook`:
     - **Path A (Per-school HMAC secret in `MSOE_WHATSAPP_SECRETS` or `X-API-Key`):** The HMAC key that validates `X-Hub-Signature-256` (or `X-API-Key`) cryptographically binds `request.state.school_id`. If the JSON payload also contains a `school_id` or `phone_number_id` mapped to a *different* school in `MSOE_WHATSAPP_PHONE_MAP`, the request is rejected with `403 Cross-school webhook payload refused` and logged to `audit_log` with `EVENT_AUTH` (`outcome="cross_school_denied"`, matching `main.py:2631-2642` and `main.py:2669-2680`).
     - **Path B (Shared Meta App Secret `MSOE_WHATSAPP_APP_SECRET`):** `school_id` is resolved deterministically from `entry[].changes[].value.metadata.phone_number_id` via `MSOE_WHATSAPP_PHONE_MAP` (defaulting to `"default"` only when a single-school deployment does not set `MSOE_WHATSAPP_PHONE_MAP`).
2. **Scoped Student Name Lookup in `pii_guard.py`:**
   - `load_school_student_names(school_id)` queries `SELECT first_name, last_name FROM students WHERE school_id = %s AND is_active = TRUE` (mirroring `main.py:1244-1250`). A broadcast for `school_a` never loads or leaks roster names from `school_b`.
3. **Scoped Parent Phone Lookup (`students.parent_phone`):**
   - Any sender phone lookup queries `WHERE school_id = %s AND parent_phone = %s` so a parent phone number registered in two schools cannot cross-contaminate another school's `ApprovalStore` (`approval_actions.school_id` at `schema.sql:185`).

### 4.2 `audit_log` Enforcement Contract

Every execution path across Episodes 1.1–1.3 writes a structured row via `audit_log.record()` (`audit_log.py:94-124`):

| Trigger Point | `event_type` | `action` | `outcome` | `actor` | `school_id` | `detail` JSONB (Zero Raw PII / Zero Secrets) |
|---|---|---|---|---|---|---|
| Missing `X-Hub-Signature-256` (`main.py`) | `EVENT_AUTH` (`"auth_rejection"`) | `"POST /api/v1/comms/whatsapp/webhook"` | `"missing_whatsapp_signature"` | `"whatsapp_webhook"` | Resolved `school_id` or `"unauthenticated"` | `{"path": "/api/v1/comms/whatsapp/webhook", "method": "POST"}` |
| Bad `X-Hub-Signature-256` (`main.py`) | `EVENT_AUTH` (`"auth_rejection"`) | `"POST /api/v1/comms/whatsapp/webhook"` | `"bad_whatsapp_signature"` | `key_fingerprint(sig)` | Resolved `school_id` or `"unauthenticated"` | `{"path": "/api/v1/comms/whatsapp/webhook", "method": "POST"}` |
| Replayed `wamid` / payload (`main.py`) | `EVENT_AUTH` (`"auth_rejection"`) | `"POST /api/v1/comms/whatsapp/webhook"` | `"replay_rejected"` | `"whatsapp_webhook"` | `school_id` | `{"replay_key_hash": sha256(key)[:12]}` |
| Cross-school mismatch (`main.py`) | `EVENT_AUTH` (`"auth_rejection"`) | `"POST /api/v1/comms/whatsapp/webhook"` | `"cross_school_denied"` | `caller_school` | `caller_school` | `{"requested_school_id": target_school}` |
| Valid inbound WhatsApp message processed (`main.py`) | `EVENT_SYNC` (`"sync_run"`) | `"comms.whatsapp.webhook"` | `"OK"` | `"whatsapp_webhook"` | `school_id` | `{"processed": N, "intents": [...], "message_id_hashes": [...]}` |
| Outbound PII redacted (`pii_guard.py`) | `EVENT_PII_REDACTION` (`"pii_redaction"`) | `"pii_guard.strip_pii_for_broadcast"` | `"REDACTED"` | Caller `actor` | `school_id` | `{"redacted_count": N, "counts_by_type": {"phone": ..., "emirates_id": ..., "email": ..., "student_name": ...}}` |

---

## 5. `pytest` / `unittest` Test Plan (Test Files & Cases)

As noted in Section 0.1, test files are placed at the repository root so both `pytest` and `make test` (`python3 -u ...`) discover and execute them without modifying `requirements.txt`.

### 5.1 Test File 1: `test_llm_router.py` (Covers Epic 0: Episodes 0.1 & 0.2)

- **`TestTaskTierRouting` (`unittest.TestCase`):**
  1. `test_default_tier_models_and_env_overrides`: Sets `MSOE_MODEL_FAST`, `MSOE_MODEL_VISION`, `MSOE_MODEL_REASONING`, calls `reset_llm()`, and verifies `llm.model_for_tier("FAST_JSON")`, `llm.model_for_tier("VISION_SANITY")`, `llm.model_for_tier("POLICY_SYNTHESIS")` and `llm.status()["model_tiers"]`.
  2. `test_unknown_tier_raises_value_error`: Verifies `llm.model_for_tier("UNKNOWN_TIER")` raises `ValueError`.
  3. `test_kill_switch_overrides_all_tiers`: Sets `MSOE_LLM_EXTERNAL=off` and `OPENROUTER_API_KEY=sk-test-123` + all three `MSOE_MODEL_*` env vars; verifies `llm.has_api_key` is `False`, `llm.external_allowed` is `False`, `llm.chat(..., tier="FAST_JSON")` raises `RuntimeError`, and `llm.status()["provider"] == "deterministic"`.
- **`TestChatJsonValidation` (`unittest.TestCase`):**
  4. `test_chat_json_valid_response_passes_schema`: Mocks `LLMClient.chat` returning `'```json\n{"intent": "ABSENCE_NOTICE", "date": "2026-11-02"}\n```'`; verifies `chat_json()` extracts the JSON, validates `required_keys={"intent": str}` and `allowed_values={"intent": {"ABSENCE_NOTICE"}}`, and records `last_provider == "openrouter"`.
  5. `test_chat_json_malformed_output_falls_back_to_deterministic`: Mocks `LLMClient.chat` returning truncated JSON `'{"intent": '` or prose without braces; verifies `chat_json()` invokes `fallback_fn()` and sets `last_provider == "deterministic"`.
  6. `test_chat_json_schema_violation_falls_back_to_deterministic`: Mocks `LLMClient.chat` returning JSON with wrong type (`{"intent": 123}`) or disallowed enum (`{"intent": "HALLUCINATED_INTENT"}`); verifies `chat_json()` rejects it and returns `fallback_fn()`.
  7. `test_chat_json_respects_external_off_with_zero_network`: Sets `MSOE_LLM_EXTERNAL=off` and patches `urllib.request.urlopen` to raise `AssertionError("network called")`; verifies `chat_json()` returns `fallback_fn()` without touching the network.

### 5.2 Test File 2: `test_whatsapp_bridge.py` (Covers Epic 1: Episodes 1.1, 1.2, 1.3)

- **`TestPiiGuard` (`unittest.TestCase` — Episode 1.2):**
  1. `test_strips_uae_phone_variants`: Verifies `+971501234567`, `+971 50 123 4567`, `00971521234567`, and `050-123-4567` are replaced with `[REDACTED_PHONE]` and `counts_by_type["phone"] == 4`.
  2. `test_strips_emirates_id_hyphenated_and_compact`: Verifies both `784-1984-1234567-1` and `784198412345671` are replaced with `[REDACTED_EMIRATES_ID]` and `counts_by_type["emirates_id"] == 2`.
  3. `test_strips_third_party_student_names_preserving_allowed_student`: Passes `student_names=["Zayed Al Nahyan", "Fatima Al Mansoori"]` and `allowed_student_names=["Zayed Al Nahyan"]`; verifies `"Fatima Al Mansoori"` becomes `[REDACTED_STUDENT]` while `"Zayed Al Nahyan"` is preserved.
  4. `test_audit_log_records_redaction_without_raw_pii`: Mocks/captures `audit_log.record` (and tests against `audit_log.EVENT_TYPES`), verifying `event_type == audit_log.EVENT_PII_REDACTION`, `school_id` matches caller, and neither the phone number nor Emirates ID string appears anywhere in `json.dumps(detail)`.
- **`TestParentMessageClassifier` (`unittest.TestCase` — Episode 1.3):**
  5. `test_english_absence_notice_deterministic`: Classifies `"Hello, my son Omar in Grade 5 will be absent today 2026-11-02 due to fever and clinic visit"` with `MSOE_LLM_EXTERNAL=off`; asserts `intent == "ABSENCE_NOTICE"`, `date == "2026-11-02"`, `language == "en"`, and medical/fever reason.
  6. `test_arabic_absence_notice_deterministic`: Classifies `"السلام عليكم، ابني زايد غائب اليوم بسبب حمى وموعد طبي في العيادة"` with `MSOE_LLM_EXTERNAL=off`, `reference_date="2026-11-02"`; asserts `intent == "ABSENCE_NOTICE"`, `date == "2026-11-02"`, `language == "ar"`.
  7. `test_english_and_arabic_fee_query_deterministic`: Classifies `"Can you send the tuition fee invoice balance for Term 1?"` and `"كم رصيد الرسوم الدراسية والفاتورة المتبقية؟"` -> both return `intent == "FEE_QUERY"`.
  8. `test_english_and_arabic_consent_reply_deterministic`: Classifies `"I approve and give permission for the museum field trip"` and `"نعم أوافق على مشاركة ابني في الرحلة المدرسية"` -> both return `intent == "CONSENT_REPLY"`.
- **`TestWhatsAppWebhookEndpoint` (`unittest.TestCase` — Episode 1.1):**
  9. `test_get_webhook_challenge_verification`: Sends `GET /api/v1/comms/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=<token>&hub.challenge=1158201444`; asserts `200` plain text `"1158201444"` on valid token and `403` + `audit_log` `EVENT_AUTH` on invalid token.
  10. `test_post_webhook_missing_or_bad_hmac_rejected`: Sends `POST /api/v1/comms/whatsapp/webhook` without `X-Hub-Signature-256` (`401`) and with wrong HMAC (`401`); asserts `audit_log` records `missing_whatsapp_signature` / `bad_whatsapp_signature`.
  11. `test_post_webhook_replay_protection_blocks_duplicate_delivery`: Sends a validly signed Meta WhatsApp payload with `wamid.HBgMOTcxNTAxMjM0NTY3...` twice; first call returns `200` (`processed: 1`), second identical call returns `401`/`409` (`replay_rejected`).
  12. `test_post_webhook_cross_school_isolation`: Signs a webhook with `school_a` credentials (`MSOE_WHATSAPP_SECRETS="school_a:sec_a,school_b:sec_b"`) but supplies `school_b` in payload/phone map; asserts `403` (`cross_school_denied`).

---

## 6. Ordered 15-Minute Episode Checklist with Verification Gates

### Episode 0.1 — Task-Tier Model Router (`llm_client.py`) [15 min]
- [ ] Add `TIER_FAST_JSON`, `TIER_VISION_SANITY`, `TIER_POLICY_SYNTHESIS`, `MODEL_TIERS`, and env var constants `MSOE_MODEL_FAST`, `MSOE_MODEL_VISION`, `MSOE_MODEL_REASONING` to `llm_client.py`.
- [ ] Update `LLMClient.__init__()`, `model_for_tier()`, `chat()`, `_chat_or_none()`, and `status()` in `llm_client.py` to resolve tier models dynamically while keeping `MSOE_LLM_EXTERNAL=off` authoritative.
- [ ] Route `classify_executive_query` to `TIER_FAST_JSON` and `summarize_violations`, `draft_parent_notification`, `rewrite_lesson`, `answer_grounded` to `TIER_POLICY_SYNTHESIS`.
- **Verification Gate 0.1:**
  ```bash
  MSOE_LLM_EXTERNAL=off MSOE_MODEL_FAST=deepseek/deepseek-chat python3 -c "import llm_client; c = llm_client.get_llm(); assert not c.external_allowed and c.status()['provider'] == 'deterministic' and c.model_for_tier('FAST_JSON') == 'deepseek/deepseek-chat'"
  python3 -u test_query_scope.py
  ```

### Episode 0.2 — Strict `chat_json()` Validator & Fallback (`llm_client.py`, `test_llm_router.py`) [15 min]
- [ ] Add `LLMClient.validate_json_schema()` and `LLMClient.chat_json()` in `llm_client.py`.
- [ ] Refactor `LLMClient.classify_executive_query()` (`llm_client.py:428-460`) to use `chat_json()` with `DeterministicLLM.classify_executive_query` as `fallback_fn`.
- [ ] Create `test_llm_router.py` covering tier resolution, `MSOE_LLM_EXTERNAL=off`, valid JSON extraction, and malformed/schema-invalid fallback.
- **Verification Gate 0.2:**
  ```bash
  python3 -u test_llm_router.py && python3 -u test_query_scope.py
  ```

### Episode 1.1 — WhatsApp Webhook, `X-Hub-Signature-256` & Replay Guard (`security.py`, `main.py`) [15 min]
- [ ] Add `ReplayGuard`, `webhook_replay_guard`, and `verify_hub_signature_256()` to `security.py`.
- [ ] Update `main.py` CORS `allow_headers` (`main.py:98`) to include `"X-Hub-Signature-256"` and update `require_api_key` (`main.py:165-305`) to authenticate `/api/v1/comms/whatsapp/webhook` via `X-Hub-Signature-256` and block browser sessions (`403`).
- [ ] Add `GET /api/v1/comms/whatsapp/webhook` (challenge verification) and `POST /api/v1/comms/whatsapp/webhook` (replay check + message extraction + `audit_log.record`) to `main.py`.
- **Verification Gate 1.1:**
  ```bash
  python3 -u test_security.py
  ```

### Episode 1.2 — UAE PDPL PII Broadcast Scrubber (`audit_log.py`, `pii_guard.py`) [15 min]
- [ ] Add `EVENT_PII_REDACTION = "pii_redaction"` to `audit_log.EVENT_TYPES` in `audit_log.py:43-47`.
- [ ] Create `pii_guard.py` implementing `strip_pii_for_broadcast()` and `load_school_student_names()` for UAE phones (`+971...`, `00971...`, `05X...`), Emirates IDs (`784-...` and 15-digit `784...`), emails, and third-party student names, logging counts-only metadata to `audit_log.record()`.
- **Verification Gate 1.2:**
  ```bash
  python3 -c "import pii_guard; r = pii_guard.strip_pii_for_broadcast('Call +971501234567 or EID 784-1984-1234567-1', log_to_audit=False); assert r['redacted_count'] == 2 and '+971' not in r['sanitized_text'] and '784-' not in r['sanitized_text']"
  ```

### Episode 1.3 — Bilingual English/Arabic Parent Message Classifier (`llm_client.py`, `main.py`, `test_whatsapp_bridge.py`) [15 min]
- [ ] Implement `DeterministicLLM.classify_parent_message()` and `LLMClient.classify_parent_message()` (using `chat_json(tier=TIER_FAST_JSON)` + `pii_guard.strip_pii_for_broadcast(..., log_to_audit=False)` prompt scrubbing) in `llm_client.py`.
- [ ] Wire `llm.classify_parent_message()` into `POST /api/v1/comms/whatsapp/webhook` in `main.py` so each inbound message returns its structured intent (`ABSENCE_NOTICE` | `FEE_QUERY` | `CONSENT_REPLY` | `GENERAL_INQUIRY`), `student_ref`, `date`, `reason`, and `school_id`.
- [ ] Create `test_whatsapp_bridge.py` and run the full test suite.
- **Verification Gate 1.3:**
  ```bash
  python3 -u test_whatsapp_bridge.py && python3 -u test_llm_router.py && python3 -u test_security.py
  ```
