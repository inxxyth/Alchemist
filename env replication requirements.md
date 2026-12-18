# Environment and credential requirements for the synthetic school battle test

Purpose: make a complete synthetic school environment around Alan and run a
brutal, honest integration/security/UX test against real test accounts where
possible, with realistic local fakes where API access is blocked.

## Safety rules (read first)

- **Never put secret values in this file, the repo, git history, screenshots or chat.**
  This file lists variable **names** and setup steps only.
- Use **dedicated test accounts**, not your primary personal/business accounts.
  Test emails must be synthetic or your own test accounts. Never use real
  student/parent/staff PII.
- Store values in a password manager / secret store or a local file outside the
  repository (for example under `~/.config/alan-test/` with `chmod 600`). Do not
  create `.env*` files inside the repository (project rule).
- When we run live tests, inject secrets as environment variables or via the
  secret manager; scripts must never print or log values. I will not ask you to
  paste secrets in chat.
- Outbound tests must be allowlisted to your test mailboxes/test recipients only.
  No real parents, students, staff or external customers.
- Least privilege: use read-only scopes unless a scope is explicitly needed for
  an approved test send (Gmail/Outlook send from Alan's test mailbox to your test
  recipient only).

## What I can create locally without you

These are generated locally and do not need to be supplied by you:

- `MSOE_DATABASE_URL` / `MSOE_TEST_DATABASE_URL` (ephemeral local Postgres 16 via
  podman or Compose; synthetic password generated locally)
- `MSOE_SESSION_SECRET` (32+ random characters generated locally)
- `MSOE_APP_ENV`, `MSOE_AUTH_MODE`, `MSOE_BIND_HOST`, `MSOE_BIND_PORT`,
  `MSOE_FEATURE_FLAGS`, `MSOE_LLM_EXTERNAL`, `MSOE_HOST_EMBED_ORIGINS`,
  `MSOE_CORS_ORIGINS` (local review/test values only)
- the deterministic synthetic school dataset (students, staff, guardians,
  sections, timetable, attendance, assessments, clinic, finance, documents)
- local fake ERP/SIS and fake provider servers used for deterministic tests

No real roster data or PII is needed from you for the synthetic dataset.

---

## 1. Google (Gmail + Google Classroom)

### Recommended account setup

1. Create/use a **Google Cloud project** dedicated to this test.
2. Enable these APIs in the project:
   - **Gmail API** (`gmail.googleapis.com`)
   - **Google Classroom API** (`classroom.googleapis.com`)
   - Optional: **Cloud Pub/Sub API** (`pubsub.googleapis.com`) if we test Gmail
     push notifications instead of polling.
3. Configure the OAuth consent screen (External/Testing is fine for a short
   test; add every test account as a test user). For longer-lived refresh tokens
   and fewer limits, use a **Google Workspace for Education / Workspace test
   domain** rather than consumer accounts.
4. Create an OAuth client:
   - Type: **Web application** (or Desktop app)
   - Authorised redirect URI: `http://127.0.0.1:8765/oauth2callback`
   - Save the **client ID** and **client secret** in your secret store.

### Test accounts and content

| Item | Minimum setup | Why |
|---|---|---|
| Alan Gmail account | 1 dedicated test Google account; Gmail API allowed; used as sender and reader of replies | Gmail send/read battle test |
| Gmail recipient account | 1 test Google account (or the second personal Gmail you mentioned) | Receive approved outbound mail and reply inbound |
| Google Classroom teacher | 1 test teacher account (can be the same Google account as Alan Gmail if scopes allow) | Create/own a test class |
| Google Classroom students | 1–3 test student accounts; can reuse the two Gmail accounts if they can join Classroom; Workspace test domain recommended for more synthetic students | Roster, coursework and announcement sync |
| Classroom fixture | 1–2 test classes with a readable name, 2+ students enrolled, 1 assignment, 1 announcement, 1 material/post | Realistic Classroom read test |

**Google Classroom limitation:** Classroom features/API availability can differ
between consumer Google accounts and Google Workspace for Education. A dedicated
Workspace for Education trial/test domain is strongly recommended for reliable
API access and multi-student rosters. If you only have two personal Gmail
accounts, we can still test Gmail fully and Classroom with those two roles, but
we will record any Classroom API limitation honestly.

### OAuth scopes

Gmail (Alan sender/reader token):

- `https://www.googleapis.com/auth/gmail.send`
- `https://www.googleapis.com/auth/gmail.readonly`
- `https://www.googleapis.com/auth/userinfo.email`
- `openid`

Google Classroom (read-only):

- `https://www.googleapis.com/auth/classroom.courses.readonly`
- `https://www.googleapis.com/auth/classroom.rosters.readonly`
- `https://www.googleapis.com/auth/classroom.coursework.students.readonly`
- `https://www.googleapis.com/auth/classroom.coursework.me.readonly`
- `https://www.googleapis.com/auth/classroom.announcements.readonly`
- `https://www.googleapis.com/auth/classroom.profile.emails`
- `openid`
- `email`
- `profile`

If you choose **domain-wide delegation** instead of user OAuth tokens (only for
a Workspace test domain), we need the service account JSON key path, the OAuth
client ID from the Admin console delegation entry, and the same scopes.

### Google env variable names (values go in your secret store only)

Needed for OAuth token refresh / new live wiring:

- `MSOE_GOOGLE_CLIENT_ID`
- `MSOE_GOOGLE_CLIENT_SECRET`
- `MSOE_GOOGLE_REDIRECT_URI` (should be `http://127.0.0.1:8765/oauth2callback`)
- `MSOE_GOOGLE_REFRESH_TOKEN` (for the Gmail sender/reader test account)
- `MSOE_GOOGLE_CLASSROOM_REFRESH_TOKEN` (for the Classroom teacher account; may
  be the same value if the same account holds both scope sets)
- `MSOE_GMAIL_SENDER_ADDRESS` (the Alan test sender email)
- `MSOE_GMAIL_RECIPIENT_ADDRESS` (your test recipient email)
- `MSOE_GOOGLE_CLASSROOM_TEACHER_EMAIL` (optional if same as sender)

Optional if we test Gmail push instead of polling:

- `MSOE_GOOGLE_CLOUD_PROJECT_ID`
- `MSOE_GMAIL_PUBSUB_TOPIC` (full topic name)
- `MSOE_GMAIL_PUBSUB_SUBSCRIPTION` (full subscription name if pull mode)
- `MSOE_GOOGLE_SERVICE_ACCOUNT_JSON_PATH` (only for domain-wide delegation or
  Pub/Sub auth; path outside the repo)

Existing code contracts that use a short-lived access token (we can mint these
from the refresh token; do not provide long-lived access tokens if we have the
refresh token):

- `MSOE_GMAIL_ACCESS_TOKEN`
- `MSOE_GMAIL_API_BASE_URL` (default `https://gmail.googleapis.com`)
- `MSOE_CONNECTOR_GOOGLE_TOKEN`
- `MSOE_CONNECTOR_GOOGLE_BASE_URL` (we can point Classroom/Google Workspace
  tests at the appropriate Google API base URL)

---

## 2. Microsoft 365 (Teams + Outlook)

### Recommended tenant setup

**Recommended:** a dedicated **Microsoft 365 Developer Program test tenant** (or
a school/work test tenant you control with admin rights). This gives you Teams
and Exchange Online/Outlook mail plus test user accounts.

A personal `outlook.com` account can be used for basic Outlook mail testing, but
it generally **does not provide Teams Graph API access**. For Teams and
unattended Graph testing, use a Microsoft 365 work/school test tenant.

### Entra ID / Azure app registration

1. Sign in to the Microsoft 365 test tenant admin center / Microsoft Entra
   admin center.
2. Create an **App registration**, single-tenant.
3. Add redirect URI (Web): `http://127.0.0.1:8765/oauth2callback` (and
   `http://localhost:8765/oauth2callback` if you prefer).
4. Create a client secret (or upload a certificate if you prefer; certificate
   path/password then go in the secret store).
5. Add Microsoft Graph permissions and **grant admin consent**. Use delegated
   permissions for the interactive test user (recommended first) or application
   permissions for unattended daemon tests.

**Delegated scopes (recommended for local test):**

- `openid`
- `profile`
- `offline_access`
- `User.Read`
- `Team.ReadBasic.All`
- `Channel.ReadBasic.All`
- `ChannelMessage.Read.All`
- `TeamMember.Read.All`
- `Mail.Read`
- `Mail.Send`
- optional: `Mail.ReadWrite` (drafts/labels only if needed)
- optional: `OnlineMeetingTranscript.Read.All` (Teams transcript/voice tests)
- optional: `Calendars.Read`

**App-only (unattended) alternative:** application permissions
`Team.ReadBasic.All`, `ChannelMessage.Read.All`, `TeamMember.Read.All`,
`Mail.Read`, `Mail.Send`, with tenant admin consent. For application `Mail.*`,
Exchange Online also requires an application access policy scoped to the test
mailbox(es). Some Teams application permissions can require tenant admin
approval; mark this as a second option if delegated works.

### Test accounts and content

| Item | Minimum setup | Why |
|---|---|---|
| M365 admin | Admin account able to grant app consent | App registration/permissions |
| Teams test user | 1 licensed test user with Teams + Exchange Online mailbox; can be the same account as admin for a tiny test tenant | Read Teams messages and mail |
| Teams fixture | 1 test team ("Synthetic School Ops") with channels General + Attendance, 2–4 posted messages, 1 reply/mention; 2–3 members | Teams sync test |
| Outlook mailbox | 1 test mailbox for Alan sender/reader; your Outlook test account as recipient | Approved outbound mail + inbound reply test |
| Optional Teams transcript | 1 scheduled test meeting with transcript enabled | Voice/transcript connector test; skip if tenant/license does not allow it |

### Microsoft env variable names (values in secret store only)

- `MSOE_MICROSOFT_TENANT_ID` (directory/tenant GUID)
- `MSOE_MICROSOFT_CLIENT_ID` (application/client ID GUID)
- `MSOE_MICROSOFT_CLIENT_SECRET` (client secret value; or use certificate below)
- `MSOE_MICROSOFT_REDIRECT_URI` (`http://127.0.0.1:8765/oauth2callback`)
- `MSOE_MICROSOFT_REFRESH_TOKEN` (after the OAuth sign-in flow for the test user)
- `MSOE_MICROSOFT_TEST_USER_EMAIL` (UPN of the Teams/Outlook test user)
- `MSOE_OUTLOOK_SENDER_ADDRESS` (mailbox address; often the same test user)
- `MSOE_OUTLOOK_RECIPIENT_ADDRESS` (your test Outlook recipient)
- optional `MSOE_MICROSOFT_TEAM_ID` (can also be discovered via Graph at runtime)
- optional `MSOE_MICROSOFT_CHANNEL_ID` (can also be discovered at runtime)
- optional certificate auth: `MSOE_MICROSOFT_CERT_PATH`,
  `MSOE_MICROSOFT_CERT_PASSWORD`

Existing code contracts that currently read short-lived tokens (we can populate
from OAuth refresh once wired; do not put long-lived tokens here):

- `MSOE_OUTLOOK_ACCESS_TOKEN`
- `MSOE_OUTLOOK_API_BASE_URL` (default `https://graph.microsoft.com`)
- `MSOE_CONNECTOR_M365_TOKEN`
- `MSOE_CONNECTOR_M365_BASE_URL` (default `https://graph.microsoft.com`)

**Personal `outlook.com` fallback:** if you only have a personal Outlook account
for mail, we can test Outlook mail through OAuth SMTP/IMAP with the consumer
endpoints and record that Teams/Graph tenant tests need a separate M365 test
tenant. Tell me which path you have and I will adapt the test scope honestly.

---

## 3. Optional external providers (only if we expand the battle test)

These are not required for the first Google/Microsoft battle test; they reuse
existing env-name contracts if added later:

- **WhatsApp Business Cloud:** `MSOE_WHATSAPP_ACCESS_TOKEN`,
  `MSOE_WHATSAPP_PHONE_NUMBER_ID`, `MSOE_WHATSAPP_API_BASE_URL`,
  `MSOE_META_WEBHOOK_APP_SECRET`, `MSOE_INBOUND_WEBHOOK_SECRET`,
  `MSOE_STAFF_CALLBACK_SECRET`
- **TTS / transcript / OCR:** `MSOE_TTS_*`, `MSOE_TRANSCRIPT_*`, `MSOE_OCR_*`
  (base URL + access token env names in `infra/compose/env.template`)
- **Local inference GPU node:** `MSOE_LOCAL_INFERENCE_BASE_URL`,
  `MSOE_LOCAL_INFERENCE_TOKEN`, `MSOE_LOCAL_INFERENCE_MODEL`,
  `MSOE_RESIDENCY_COUNTRY`, `MSOE_EXTERNAL_ZDR`
- **Policy MCP / GCC regulators:** `MSOE_POLICY_MCP_URL`,
  `MSOE_POLICY_MCP_TOKEN`, `MSOE_REGULATOR_MOE_*` env names
- **Marketplace signing:** `MSOE_MARKETPLACE_SIGNING_KEY`,
  `MSOE_MARKETPLACE_KEY_ID`

---

## 4. Deployment / protocol details needed for webhooks

If we test real inbound webhooks/replies rather than polling:

- Gmail push (optional): Pub/Sub topic/subscription above, plus a reachable HTTPS
  callback or a pull worker. For local-only testing, polling Gmail
  `users.messages.list`/`history` is enough; webhook signatures/replay will be
  tested against local signed fixtures first.
- Outlook/Teams notifications (optional): Graph change notifications require a
  public HTTPS notification URL or local tunnel with a valid certificate. We can
  start with polling for read-only sync and test webhook verification with local
  signed fixtures, then add a tunnel if you want end-to-end live callbacks.
- Meta/WhatsApp webhooks (only if included later): public HTTPS callback with
  verify token and app secret; not needed for Google/Microsoft test.

---

## 5. Checklist for what to collect

Copy this checklist outside the repo and tick items as you create them:

### Google
- [ ] Google Cloud project created
- [ ] Gmail API enabled
- [ ] Google Classroom API enabled (and optionally Pub/Sub API)
- [ ] OAuth consent screen configured + test users added
- [ ] OAuth Web client created with redirect `http://127.0.0.1:8765/oauth2callback`
- [ ] Client ID + client secret stored outside repo
- [ ] Dedicated Gmail test sender/reader account ready
- [ ] Dedicated Gmail test recipient account ready
- [ ] Classroom teacher account + 1–2 test classes ready
- [ ] 1–3 Classroom student test accounts joined, with assignment/announcement
- [ ] Refresh token(s) obtained (I can provide a local OAuth helper/instructions once project exists)
- [ ] (Optional) Workspace domain-wide delegation or Pub/Sub setup if chosen

### Microsoft
- [ ] Microsoft 365 test tenant or work/school tenant admin access ready
- [ ] App registration created (single tenant)
- [ ] Redirect URI `http://127.0.0.1:8765/oauth2callback` added
- [ ] Client secret (or certificate) stored outside repo
- [ ] Graph delegated permissions added and admin consent granted
  (or application permissions + app access policy if chosen)
- [ ] Teams test user licensed with mailbox ready
- [ ] Test team + channels + messages ready
- [ ] Outlook test mailbox/sender and recipient ready
- [ ] Refresh token obtained via local OAuth flow (or app-only auth configured)
- [ ] (Optional) Teams test meeting transcript enabled

### Local / test data
- [ ] No real student/parent/staff PII will be used
- [ ] All outbound test recipients are your own test accounts
- [ ] Secrets kept outside repo (secret manager or `chmod 600` file outside repo)
- [ ] Tell me which variables are populated (names/status only, never values) and
  confirm we can run a non-printing secret-injection wrapper for live tests
