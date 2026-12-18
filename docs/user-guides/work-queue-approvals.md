# Work Queue & Approvals

Work Queue & Approvals is the human control room for tasks and changes.

- **Work queue:** filter tasks, handoffs and decisions; tasks show status, owner
  and SLA. Completing a task requires proof/outcome where the backend asks for
  it.
- **Approvals:** open an approval to see the proposed action, payload summary,
  evidence, policy checks, risk notes, requester and expiry. You can approve,
  reject or request changes. Execution happens only after approval and is
  replay-safe; failed or dead-letter outbox records can be retried explicitly.
- **Dual control:** higher-risk (L5) actions need two distinct named approvers;
  a second fake approval is not possible. Medication safety and tenancy gates
  cannot be forced.
- **Notifications:** review and acknowledge/dismiss notifications; routine
  parent messages respect quiet hours and consent.
- **Honesty:** if an action handler or provider is unavailable, the detail page
  says so in plain language and keeps the item staged—it never claims success.
