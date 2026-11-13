# Composio / Gmail setup — school IT handover

**Audience:** the school's IT lead (and anyone who approves new SaaS connections).
**Purpose:** connect the school's Gmail mailbox to Alchemist so approved emails
are sent from the school's own address — and collect exactly the details we need
to do that safely.
**Time:** ~15 minutes, plus one Google consent screen.

---

## 1. What we are asking for, in one paragraph

Alchemist already prepares every parent email and holds it for a staff member to
approve. Today those emails leave through the school's SMTP server. This setup
lets them leave through the school's **Gmail** mailbox instead, using Composio as
the connector. It does not give Alchemist a mailbox, a password, or the ability
to send on its own.

---

## 2. What Alchemist will and will not do

| Will | Will not |
|---|---|
| Stage a drafted email as `PENDING_HUMAN_APPROVAL` | Send anything without a named staff approval |
| Send through the school's Gmail after approval | Read the school's inbox |
| Record the provider message id and an audit row | Store the Google password or OAuth token |
| Refuse loudly if the connection is missing | Fall back to another provider silently |

**Alan** (the agent) can only *propose* an email through its `notification.draft`
tool. It has no write tool and cannot execute an approval. A human presses
approve; only then does `mail_transport` hand the message to Composio.

---

## 3. Two ways to connect — pick one

### Option A — Composio-hosted Gmail connection (recommended)

1. Create a Composio organisation/project for the school at
   <https://composio.dev>.
2. In the project, connect a **Gmail** account for the school's sending mailbox
   (e.g. `office@yourschool.ae`). This is a standard Google OAuth consent.
3. Enable only the sending tool. With Composio-managed OAuth the session's tool
   list determines the scopes; we enable only `GMAIL_SEND_EMAIL`. If you use the
   school's own Google OAuth app instead, request `gmail.send` only — **not**
   mailbox-wide read/modify scopes.
4. Hand over **one** of the following (see §5):
   - **A1 — session endpoint:** the MCP session URL and its headers, or
   - **A2 — project API key:** Alchemist creates a Gmail-scoped session at
     runtime and caches the MCP endpoint.
5. Tell us the sending address so it is set as the `From` header.

> Composio is the data processor for the send. Google receives the message only
> at the moment of sending. No email content is retained by Alchemist beyond the
> approval payload and the outbox result.

### Option B — keep SMTP (no action needed)

If the school prefers its existing mail relay, no change is required:
`MSOE_EMAIL_TRANSPORT=host` is the default. We only need the SMTP host, port and
`From` address (already in the current configuration).

---

## 4. What we need from IT — handover checklist

Fill this in and return it through your secure channel (§6). Do **not** send
secrets by ordinary email or WhatsApp.

| # | Item | Value | Notes |
|---|---|---|---|
| 1 | School / campus name | | |
| 2 | Sending mailbox (`From`) | | e.g. `office@yourschool.ae` |
| 3 | Chosen option | A1 / A2 / B | A recommended |
| 4 | Composio project name | | |
| 5 | Composio `user_id` used for the Gmail connection | | default `alchemist-school` |
| 6 | A1: MCP session URL | | starts `https://` |
| 7 | A1: session headers (JSON) | | usually `{"x-api-key":"…"}` |
| 8 | A2: project API key | | the key shown once in the Composio project settings |
| 9 | Data region / residency requirement | | e.g. UAE only |
| 10 | Who can revoke the connection | | name + role |
| 11 | IT contact for the test approval | | name + email |
| 12 | Approved sending window | | e.g. 07:00–20:00 GST |

---

## 5. What we configure on our side

These are environment variables only — never committed, never in the database,
never shown in the UI.

```bash
MSOE_EMAIL_TRANSPORT=composio

# A1 — session endpoint handed over by IT
MSOE_COMPOSIO_MCP_URL=https://...
MSOE_COMPOSIO_MCP_HEADERS={"x-api-key":"..."}

# A2 — project key handed over by IT (alternative to A1)
COMPOSIO_API_KEY=...

MSOE_COMPOSIO_USER_ID=alchemist-school
MSOE_COMPOSIO_TOOLKIT=gmail
MSOE_COMPOSIO_EMAIL_TOOL=GMAIL_SEND_EMAIL
MSOE_EMAIL_FROM=office@yourschool.ae
```

Then restart the API container so the new transport is loaded.

---

## 6. How to hand over the secret safely

Use one of:

- the school's password manager share (1Password / Bitwarden) with a one-time
  link and an expiry;
- a sealed envelope delivered to the named engineer;
- the school's own secret-management channel.

**Never** by plain email, WhatsApp, a screenshot, or a ticket comment. If a key
is exposed, revoke it in Composio and issue a new one — no code change is
needed.

---

## 7. Security questions IT will ask

**Where do the tokens live?**
In the API container's environment, sourced from the deployment's secret store.
They are never written to PostgreSQL, logs, audit rows, screenshots or prompts.

**What can the key do?**
A1 session headers reach one Composio project. A2 project key reaches the same
project and is used only to create a Gmail-scoped session. Neither is forwarded
to Google by Alchemist; Composio holds the Google OAuth token.

**What data leaves the school?**
The email itself: recipient address, subject, body. No student records, ID
numbers, clinic notes or attachments are sent unless they are part of the
approved email body.

**Can it read our mail?**
No. Alchemist only calls `GMAIL_SEND_EMAIL`. Inbox-reading tools are not
enabled in the session's tool list.

**How do we revoke it?**
Disconnect the Gmail account in Composio, unset the env vars, restart the API.
Pending approvals remain pending and will fail visibly in the outbox; nothing
silently reroutes.

**What appears in the audit log?**
The approval decision, the side effect, the provider message id, and the
outbox row. Never the key, the headers or the MCP URL.

**Is there a fallback to another provider?**
No. If Composio is selected and unconfigured, staging refuses with
`CHANNEL_NOT_CONFIGURED` and approval is blocked. That is deliberate.

---

## 8. Verification (we do this with your IT contact)

1. **Configuration check**
   ```bash
   curl -s http://<api-host>/api/v1/comms/email/status \
     -H "X-API-Key: $MSOE_API_KEY"
   ```
   Expect `"provider": "composio"`, `"configured": true`,
   `"approval_required": true`. This returns no secret values.

2. **One real approved send**
   - Stage any email in the normal flow (e.g. a parent letter) addressed to the
     IT contact's own mailbox.
   - Approve it in the approvals inbox.
   - Confirm delivery in that mailbox, and confirm the outbox row shows
     `SUCCEEDED` with a provider message id.

3. **Negative test (the important one)**
   - Temporarily unset `COMPOSIO_API_KEY` (or the MCP URL) and restart.
   - Try to stage an email: it must refuse with `CHANNEL_NOT_CONFIGURED`.
   - Try to approve a previously staged one: preflight must block with
     `EMAIL_TRANSPORT_CONFIGURED`.
   - Restore the credential and restart.

4. **Revocation test**
   - Disconnect Gmail in Composio, approve a staged email.
   - Expect the outbox row to go `FAILED` with a provider error — no fake
     success, no fallback.

---

## 9. Rollback

Set `MSOE_EMAIL_TRANSPORT=host` and restart. Email returns to the school's SMTP
relay immediately. No data migration is involved; approval and audit history are
unchanged.

---

## 10. Sign-off

| Role | Name | Date |
|---|---|---|
| School IT lead | | |
| Data protection / compliance | | |
| Alchemist engineer | | |
| Sending mailbox confirmed | | |

---

## 11. One-paragraph version for the principal

> "We are connecting the school's own Gmail to Alchemist so that letters parents
> already receive come from the school's address. Nothing is sent automatically:
> a staff member approves every email first, and the system records who approved
> it. IT keeps control of the connection and can switch it off at any time. If
> the connection is missing, the system refuses to send rather than using a
> different provider."

---

## 12. Related documents

- [`docs/email-transport.md`](email-transport.md) — technical implementation and
  provider matrix.
- [`docs/security.md`](security.md) — hardening, secrets and data residency.
- [`docs/architecture.md`](architecture.md) — where the approval gate sits.

---

## 7. Alan read/draft connectors (Composio, no Google token)

Alan's Gmail and Calendar connectors can read and draft through the same
Composio project. **No Google OAuth token is stored in Alchemist and none is
needed in the environment**: Composio holds the connection, and this process
holds only a Composio session plus a per-person Composio `user_id`.

### 7.0 One connection per staff member, not one per school

A school does not have one mailbox. The headmaster, the principal, the front
office and each department have their own; a teacher's Gmail is theirs. So:

- **identity** comes from the school's signed host session (Gibbon launch
  assertion / OIDC). Alchemist already receives `person_id`, `school_id` and
  `role` from that assertion — Alan never asks for, or stores, a password.
- **the Composio user is the person**: `alchemist-<school>-<person>`. Each staff
  member consents once, on their own machine, to their own Gmail/Calendar (and
  later Teams), and Alan reads only that person's connected account.
- **a service session** (`person_id="service"`, used by the school mailbox send
  path) keeps the school-level Composio user `alchemist-<school>`.
- `connector_accounts` stores `person_id`, the external account id and a
  `token_ref` — never a token. Cross-person reads are refused by construction:
  each read opens that person's session.

The browser having Gmail open does **not** grant API access; the consent click
in the Composio link is what grants it. Alan cannot read a page the user is
looking at.

### 7.1 What to configure

| Variable | Purpose |
|---|---|
| `COMPOSIO_API_KEY` **or** `MSOE_COMPOSIO_MCP_URL` | the Composio session (same pair as email sending) |
| `MSOE_COMPOSIO_TOOLS` | tools to enable on the read/draft session, comma separated, e.g. `GMAIL_FETCH_EMAILS,GMAIL_CREATE_EMAIL_DRAFT,GOOGLECALENDAR_EVENTS_LIST` |
| `MSOE_COMPOSIO_USER_ID` | optional override for a single-user deployment; otherwise the user id is `alchemist-<school_id>-<person_id>` |
| `MSOE_COMPOSIO_CONNECT_URL_GMAIL` / `_CALENDAR` | optional: surface the OAuth link the Composio dashboard produced |

Leaving `MSOE_COMPOSIO_TOOLS` unset keeps the original send-only session
(`GMAIL_SEND_EMAIL`), so mail behaviour is unchanged.

### 7.2 The connect link

Composio mints the OAuth URL per school/user and it is short-lived, so it is
never committed. Either:

- open the Composio project, add the Gmail/Calendar connection, and send the
  consent URL Composio shows to the account holder; or
- paste that URL into `MSOE_COMPOSIO_CONNECT_URL_GMAIL` /
  `MSOE_COMPOSIO_CONNECT_URL_CALENDAR` and run:

```bash
python3 scripts/alan_connector_connect.py gmail        # link or manual steps
python3 scripts/alan_connector_connect.py --status     # per-connector health
```

After consent, the session's `tools/list` exposes the read tools and the
connector health flips from `BLOCKED` to `PROVEN`. Tool names are discovered at
runtime, not hardcoded, because Composio renames actions between versions.

### 7.3 Guardrails that still hold

- Alan can read and draft; it cannot send. `send` raises even with an approval
  id — the approved outbox remains the only sender.
- Each **person** gets their own Composio session and user id; the cache is
  keyed by `(user, tools)` and connectors cache transports by
  `(school_id, person_id)`, so two staff members or two schools can never share
  one connection.
- A teacher's mailbox is not a school-wide source: the connector reads only the
  acting person's account, and evidence records an `actor_ref` digest rather
  than the person id.
- Inbound text is PII-scrubbed before it becomes a ConnectorItem or an event.
- No token, header or API key is logged, stored or returned by health/status.
