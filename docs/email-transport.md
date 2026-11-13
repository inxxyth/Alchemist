# Email transport — one approval-gated path for the whole platform

> School-facing handover (what IT needs to provide, security answers, sign-off):
> [`docs/composio-setup.md`](composio-setup.md).

Every outbound email Alchemist sends goes through the same three steps:

```
feature stages an approval row      (PENDING_HUMAN_APPROVAL)
        ↓
a named human approves it           (/api/v1/approvals/{id}/execute)
        ↓
mail_transport.deliver()            (approval_id is mandatory)
        ↓
host adapter (SMTP)  or  Composio MCP → Gmail
```

There is no second path. `mail_transport.deliver` raises `UnapprovedSend` when
it is called without an approval id, so a future feature cannot quietly email a
parent from inside a handler.

## Providers

`MSOE_EMAIL_TRANSPORT` selects exactly one:

| Value | Transport | When to use |
|---|---|---|
| `host` (default) | SIS host adapter `write_message` → Gibbon messenger draft + SMTP, or the synthetic host | Demo, schools on SMTP/MailHog, offline runs |
| `composio` | Composio MCP session → `GMAIL_SEND_EMAIL` | Schools whose office mailbox is Gmail |

There is **no automatic fallback**. If `composio` is selected and not
configured, staging and approval refuse. A school must never discover later
that mail went out through a different provider than the one they chose.

## Which features are covered

| Feature | Approval action | Email goes through |
|---|---|---|
| Compliance / risk parent letters | `SEND_PARENT_NOTIFICATION` | `mail_transport` |
| Clinic parent notification | `SEND_PARENT_NOTIFICATION` | `mail_transport` |
| Attendance escalation ladder | `SEND_PARENT_NOTIFICATION` (`outreach_kind=ATTENDANCE_ESCALATION`) | `mail_transport` |
| Family digest | `SEND_FAMILY_DIGEST` (channel `email`) | `mail_transport` |
| Agent-drafted notifications | `SEND_PARENT_NOTIFICATION` | `mail_transport` |

`SEND_FAMILY_DIGEST` with `channel=whatsapp` uses the separate WhatsApp Cloud
API transport in `messaging.py`; it is not affected by this setting.

## Configuration — host (default)

```bash
MSOE_EMAIL_TRANSPORT=host
MSOE_SMTP_HOST=mailhog       # or smtp.office365.com / smtp.gmail.com
MSOE_SMTP_PORT=1025
MSOE_SMTP_FROM=alchemist@msoe.localhost
```

## Configuration — Composio → Gmail

Two options. Pick one.

**A. Paste the MCP session URL (simplest, no session call at runtime)**

```bash
MSOE_EMAIL_TRANSPORT=composio
MSOE_COMPOSIO_MCP_URL=https://mcp.composio.dev/<your-session-endpoint>
MSOE_COMPOSIO_MCP_HEADERS={"x-api-key":"<session-key>"}
MSOE_COMPOSIO_EMAIL_TOOL=GMAIL_SEND_EMAIL
MSOE_EMAIL_FROM=office@yourschool.ae
```

`MSOE_COMPOSIO_MCP_HEADERS` is a JSON object containing the headers Composio
returned for that session. Treat it as a secret.

**B. Let Alchemist create the session (API key only)**

```bash
MSOE_EMAIL_TRANSPORT=composio
COMPOSIO_API_KEY=<project api key>
MSOE_COMPOSIO_USER_ID=alchemist-school
MSOE_COMPOSIO_TOOLKIT=gmail
MSOE_COMPOSIO_EMAIL_TOOL=GMAIL_SEND_EMAIL
MSOE_EMAIL_FROM=office@yourschool.ae
```

On first send, Alchemist calls
`POST https://backend.composio.dev/api/v3.1/tool_router/session` with a
Gmail-scoped tool set, caches `mcp.url` + headers for 25 minutes, then speaks
MCP JSON-RPC (`initialize` → `notifications/initialized` → `tools/call`).

The Gmail account itself must already be connected to Composio for that
`user_id`. Connecting the account is a one-time OAuth step in the Composio
dashboard — it is not something the school does per email, and Alchemist never
sees the Google token.

## Checking it

```bash
curl -s http://127.0.0.1:8000/api/v1/comms/email/status \
  -H "X-API-Key: $MSOE_API_KEY"
```

```json
{
  "status": "OK",
  "school_id": "default",
  "provider": "composio",
  "configured": true,
  "source": "api_key_session",
  "tool": "GMAIL_SEND_EMAIL",
  "toolkit": "gmail",
  "approval_required": true
}
```

Never returns a key, header or MCP URL.

## Refusals (by design)

| Situation | Result |
|---|---|
| No approval id | `UnapprovedSend` — no send |
| `composio` selected, no URL/key | staging: `CHANNEL_NOT_CONFIGURED`; preflight: `EMAIL_TRANSPORT_CONFIGURED` blocker |
| Unknown `MSOE_EMAIL_TRANSPORT` value | status `provider=invalid`; delivery raises |
| Gmail tool reports failure | MCP error → outbox row `FAILED`, no fake success |
| Recipient missing | preflight blocker; no approval offered |

## Security notes

- `COMPOSIO_API_KEY`, session headers and MCP URLs are never logged, never in
  audit detail, never in the status endpoint.
- The HTTP error wrapper includes the status code and provider message only; a
  test asserts the bearer key does not appear in the exception text.
- The Composio client has no decision-making code. It transports an approved
  payload; it cannot decide to send.

## Tests

`test_composio_mail.py` (14 tests, no network, no database):

- JSON-RPC framing: `initialize` → `notifications/initialized` → `tools/call`
- `Mcp-Session-Id` propagation and `x-api-key` presence
- SSE (`text/event-stream`) response decoding
- MCP `isError` and provider `successful=false` mapping to failures
- HTTP error wrapping without leaking the key
- `GMAIL_SEND_EMAIL` argument mapping (`recipient_email`, `subject`, `body`)
- session creation from `COMPOSIO_API_KEY`
- approval-id guard, provider routing, target labels
- preflight blocker when Composio is selected but unconfigured
