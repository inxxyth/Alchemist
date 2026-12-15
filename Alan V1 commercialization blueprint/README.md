# Alan — Synthetic Front-End Demo

A quick, self-contained front-end preview of the **Alan K-12 proactive school agent**
described in [`../docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md`](../docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md).

> **Synthetic demo only.** All people, counts, messages, records and
> organisations are invented. There is no backend, no database, no network
> calls and no real student or staff data. Approvals and writes are simulated
> in browser memory only.

## Run it

Open `index.html` directly in a browser, or serve the folder:

```bash
cd "Alan V1 commercialization blueprint"
python3 -m http.server 8765
# then open http://127.0.0.1:8765
```

No build step, no dependencies, no `npm install`. (The only external request is
an optional Google Fonts stylesheet; the demo falls back to system fonts offline.)

## What to click

1. **Today** — role-scoped morning brief with sentinels, priority cards, "what
   can wait" and the school rhythm. Switch **Viewing as** in the top-right to
   see the brief and access matrix change for 15 roles.
2. **Ask Alan** — click the Grade 8 prompt to see a cross-system, evidence-linked
   answer; try the attendance, medication consent, admissions and fee prompts.
3. **Investigation** — the full "Why did Grade 8 attendance and grades drop?"
   canvas: KPIs, driver decomposition, weekly trend with control, hypotheses,
   data-quality caveats, evidence ledger, staged actions. Click **Stage all for
   approval**.
4. **Approvals** — inspect The Gate cards (destination, recipients, content,
   evidence, policy checks, recommendation, content hash). Approve / reject /
   request changes; the sidebar badge updates. Card 5 is a dual-control L5 item
   blocked on prerequisites.
5. **Work Queue** — tasks, owners, coordination graph (who is waiting on whom)
   and decision log.
6. **Skill Library** — inspect a skill's procedure, guardrails, evals and
   illustrative package. Promote the suggested "Lateness pattern notice" draft.
7. **Knowledge Graph** — click nodes in the Grade 8 subgraph to inspect source
   links and ACL scope.
8. **Memory** — five memory stores, the "never memorise student facts" rule,
   staff profile controls and the learning journey.
9. **Access Matrix** — role × data domain; click any cell for the access rule
   and obligations. The current role row is highlighted.
10. **Connectors** — connector health and data health; click **Run schema
    discovery** on the custom ERP card to watch the step-by-step mapping flow.
11. **ROI & Plan** — synthetic pilot metrics, the AED 70,000 Foundation price,
    break-even note and delivery phases.

## Files

| File | Purpose |
|---|---|
| `index.html` | App shell and view templates |
| `styles.css` | Visual system (warm paper, hairline grid, ink green, coral signal) |
| `app.js` | Synthetic data, role briefs, interactions and simulations |

## Scope notes

- This is a **concept preview**, not production UI and not connected to the
  Alchemist/Alan backend.
- All numbers, names and approval cards are synthetic fixtures.
- The design follows the blueprint's invariants: read-first, no unapproved
  send/write, evidence links, role-scoped access, staff-only, no student facts
  memorised.
