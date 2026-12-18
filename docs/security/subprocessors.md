# Subprocessor register

Status: **template — no live subprocessors contracted** (external gate E1/E3).

| Category | Candidate / contract status | Data classes | Purpose | Region / transfer | Contract |
|---|---|---|---|---|---|
| Cloud/database hosting | Not contracted | D1–D4 | API/DB/worker hosting | UAE/GCC per residency profile | Pending E1/E9 |
| Local GPU inference node | Not provisioned | D1–D3 scrubbed | Restricted local inference | Customer/UAE site per E5 | Pending E5 |
| OpenRouter / external inference | Disabled in offline mode; optional with ZDR | PII-scrubbed prompts only | Optional deep research/fallback | Requires explicit ZDR/DPA | Pending E1/E3 |
| Email delivery (Gmail/Outlook API) | Adapter exists, no live credentials | D3 recipient contact | Approved parent/staff email | Provider region | Pending E3 |
| WhatsApp Business Cloud API | Adapter exists, no live credentials | D3 recipient contact | Approved template messages | Provider region | Pending E3 |
| TTS/transcript/OCR providers | Adapter ports exist, no live credentials | Scrubbed/approved content | Voice briefing, meeting import, document extraction | Provider region | Pending E3 |
| Policy MCP / GCC regulators | Client exists, no live credentials | Policy documents | Policy citations and updates | Regulator endpoint | Pending E10 |
| SIEM/observability | Hooks exist, no live account | Redacted logs | Security monitoring | Configurable | Pending E1/E9 |

No subprocessor is currently engaged. Credentials are referenced by environment
variable name only; no secrets are stored in this repository.
