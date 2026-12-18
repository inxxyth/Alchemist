# ADR 0027 — Parent channel and ingestion adapters (P5.24–P5.25)

- **Status:** Accepted (2026-12-18)
- **Context:** Parent messaging and multimodal ingestion need production-shaped
  adapters without direct-send or unapproved-write paths.
- **Decision:**
  - `domain_engines/comms/channel_adapters.py` provides Gmail, Outlook and
    WhatsApp Cloud adapters, an approved template registry, Meta/inbound
    webhook verification with idempotent receipt/reply processing and signed
    staff approval callback replay protection. Adapters are invoked only from
    the approved dispatch path and never from read handlers.
  - `ReceiptLedger.system_by_provider_ref` resolves receipts within one tenant
    only.
  - `domain_engines/comms/ingestion_adapters.py` provides TTS, transcript and
    OCR provider adapters that fall back offline, quarantine injected content
    and route document imports through the dual-control Gate.
- **Consequences:** Real provider credentials/sandboxes and live webhook
  registration remain gate E3. No direct email/WhatsApp send is added.
