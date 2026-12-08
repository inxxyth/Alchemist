# Limitations and disclosures

This file is intentionally blunt. A clear stated limit is part of the trust
case; hiding one would be worse than the limit itself.

## 1. Simulated data

- All student, parent, staff, clinic and grading data in the repository and the
  demo is **synthetic**.
- Emails use `example.test` / `example.com`; phone numbers use the reserved
  `+971500000xxx` range.
- Seeds: `scripts/seed_alan_demo.py`, `scripts/seed_clinic_demo.py`,
  `scripts/seed_grading_demo.py`. They are additive, tenant-scoped and
  re-runnable; `--reset` only removes rows created by the seed.
- The demo host is the **synthetic** host adapter. The Gibbon adapter is real
  but is not required for the judge workflow.
- No real school, student, parent or staff record is present.

## 2. Simulated or unavailable integrations

| Integration | State |
|---|---|
| Synthetic host | Real adapter, synthetic data — used by the judge demo |
| Gibbon v31 | Real adapter and optional profile; not required for the judge path |
| PowerSchool / iSAMS / OneRoster / OpenEduCat / Graph Education / Canvas / CSV | Connector code exists; not exercised against a live school in this submission |
| Email | `host` SMTP (MailHog in the demo) or Composio/Gmail; no live school mailbox |
| WhatsApp | Meta Cloud API path exists; production templates must be created by the school before delivery |
| Portal sinker | Prepare/readback/stage; never submits without approval; not part of the judge demo |
| Public hosting | **Not built**; the local URL is real, the hosted judge URL is human-only |

## 3. What the agent cannot do

- It cannot approve, execute, send, publish or mutate a school record.
- It cannot upload a file; the composer honestly says no upload endpoint exists.
- It can preview and download an artifact. DOCX, PPTX and XLSX files support a
  lean find-and-replace that creates a new version. It cannot edit PDF text or
  provide a full document editor.
- It cannot guarantee a correct answer when the school data or policy pack is
  missing; it returns `NO_EVIDENCE` or a gap.
- It is not a multi-agent swarm; it is one runtime with permission-scoped tool
  families.
- It is not a fully autonomous employee; a named human owns every consequential
  action.
- It is not “fully secure”; the controls are documented, but no absolute claim
  is made.

## 4. Known weaknesses

| Area | Weakness | Impact |
|---|---|---|
| Evaluation | Full 30-job run is **22/30**; a clean 27/30 single run is not demonstrated | The deck must say “every job passed at least once”, not “90%” |
| Evaluation | `data-02` and `long-03` remain open | Two corpus jobs can still refuse |
| Model | Free model latency 20–150 s per call and stochastic JSON | Long jobs can hit the deadline or need a repair |
| Model | A single malformed response can end in `MODEL_PROTOCOL` / `MODEL_UNAVAILABLE` | The trace remains; the answer is not invented |
| UX | PDF text editing is not supported; DOCX/PPTX/XLSX edits are lean find-and-replace only; no uploads | A prepared file is accessible, but complex edits need the original tool |
| Approvals | Approve/reject and stop exist; the approval payload itself cannot be edited in the UI | A reviewer can reject and re-stage, but cannot correct in place |
| Runtime | Per-school event concurrency is not implemented; the event and durable workers are global and opt-in | A multi-school deployment needs a queue/worker per tenant; the Python gate must stop the live worker to avoid test-tenant interference |
| Offline | Generic event goals can classify to policy because the event prompt names the policy pack | The event is still recorded; no write/send occurs |
| Tests | The full historical `pytest` suite has not been re-run under the current agentic default | The targeted release matrix and browser gate are the evidence |
| Tests | Legacy Playwright specs are partially migrated to the agent shell | The agent-home spec is green; the older tabbed specs are not the gate |
| Validation | No interviews, surveys, pilot sign-ups or willingness-to-pay evidence | The business case is not validated by users |
| Cost | Hosting and human-review cost are not measured | Only inference is measured at $0 on the free tier |

## 5. Speeds and waits

- The demo uses the **real free model**; there are no artificial speed-ups or
  pre-recorded model responses in the judge path.
- A Cowork investigation can take several minutes. The UI shows the plan and
  live status; do not interpret a long wait as a hang.
- The seed and browser fixtures are synthetic and instant; the agent work is
  not sped up.

## 6. Privacy and security disclosure

- Tenant isolation is enforced from the authenticated caller, not the model.
- Outbound text is PII-scrubbed; logs avoid raw parent phones, emails and EIDs.
- Retention and UAE residency are configurable and asserted by `/health`.
- The repository scan is clean for real emails, non-synthetic phones and key
  shapes; `.env` is gitignored and `env.example` contains placeholders only.
- Secrets must never be committed. If a key was ever exposed, rotate it before
  the portal submission.

## 7. What would make this production-ready

1. A hosted, monitored environment with a per-tenant spend cap, kept alive
   through 6 May 2027.
2. A safe upload path and a fuller document editor for complex edits.
3. Per-school event workers and a durable queue.
4. A clean 27/30+ run with `data-02` and `long-03` closed.
5. Real user validation, a measured human-input rate and a hosting cost model.
6. A security review against the school's DPIA/DPA and a real retention policy.
