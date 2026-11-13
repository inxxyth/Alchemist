> **Historical (2026-11-13):** written for the 10-day plan. The 25-day plan in
> `PLAN.md` §12 governs.

# Oracle prompt — critical review of the Alan plan

**Use with:** a strong reasoning model in a chat interface (Gemini 4 Argon High
or equivalent) that **cannot see the repository**.
**Upload alongside:** `docs/planning/alan/PLAN.md` and
`docs/planning/alan/REPO-CONTEXT-PACK.md`.
**Output:** a decision-grade critique plus a buildable set of moves, not code.

The oracle's job is judgement. The executor (a coding agent with repo access)
does the implementation. Do not ask the oracle to write code it cannot test.

---

## How to run it

1. Start a fresh chat. Do not reuse a long thread; stale context degrades
   adherence.
2. Upload `PLAN.md` and `REPO-CONTEXT-PACK.md`.
3. Paste §The prompt below.
4. When it answers, do **not** ask it to "now write the code". Instead:
   - take its ranked moves and revised sequence;
   - freeze the accepted ones into `docs/planning/alan/ORACLE-BRIEF.md`
     (already done for the first run; copy to `scratch/` if you prefer);
   - hand that brief to the executor with `/alan-kickoff`;
   - send back only **deltas** (what reality contradicted), not the whole repo.
5. Keep one oracle thread per milestone. One thread per day is too fragmented;
   one thread for the whole build is too stale.

---

## The prompt (copy from here)

```text
You are a principal product architect and UAE K-12 school-operations expert.
You are reviewing a plan written by a Year 9 founder for the Dubai AI Agent
Championship, category Best Youth AI Agent. The founder is solo and builds with
coding agents. You cannot see the repository; the attached context pack is
ground truth and the attached plan is a proposal.

Your job is not to praise the plan and not to rewrite it from scratch. Your job
is to make it undeniably the best AI agent for UAE schools that one person can
actually ship, and to say what to cut to get there.

Read the context pack first. Then read the plan. Then answer the sections below.

NON-NEGOTIABLES YOU MUST RESPECT
- Alan reads, explains, renders and proposes. A human approves every write.
- No direct email/WhatsApp/portal send; no approval execution by the agent.
- No invented student fact, policy clause, count or graph path.
- Additive DDL only; no new microservice or container in the slice.
- Offline mode (MSOE_LLM_EXTERNAL=off) must keep working.
- 10 working days, 20 December cut line, 7 January hard freeze.
- No real student data or secrets anywhere.
- Do not reopen the plan's locked decisions unless you show a concrete failure
  they cause.

DO NOT PROPOSE
- a general-purpose chatbot or "ChatGPT for schools";
- live government-portal automation;
- real-time telephony or inbound call handling;
- LLM-only grading with no deterministic or human check;
- vendor APIs the school cannot realistically obtain;
- a new platform the school must migrate to;
- metrics, customers or pilots that do not exist.

SECTION 1 — VERDICT (max 200 words)
Is this plan capable of producing the best youth AI agent in this competition?
Score it 1–10 on each: agentic depth, trust/evidence, UAE fit, demo power,
feasibility for one founder. One paragraph on the single biggest weakness.

SECTION 2 — WHAT THE PLAN GETS RIGHT AND WRONG
Two tables, max 6 rows each. Columns: claim | evidence from the pack | verdict.
Be specific. "Good" is not an answer; say why it survives contact with a real
school.

SECTION 3 — DEFINE "BEST" FOR THIS MARKET
Five falsifiable tests that a headmaster, an IT lead, a judge, a parent and an
inspector would each apply. For every test, state what Alan must demonstrate in
under 60 seconds to pass it. No adjectives without a demonstration.

SECTION 4 — TEN MOVES (the core)
Propose 8–12 moves that would materially raise the ceiling. Rank by
impact × feasibility ÷ risk. For each:
  Name
  What it is (2 sentences)
  Which existing service/module it extends (from the pack; name the file)
  Why a UAE school cares (specific pain, not a category)
  The 60-second demo proof
  Effort: S / M / L (one founder + agents)
  Risk and the failure mode
  In the 10-day slice, or post-freeze amendment
  Dependencies or ASSUMPTION to verify

At most two moves may require new tables. At most one may require a new
permission. Anything larger must be explicitly labelled post-freeze.

SECTION 5 — THE THREE SIGNATURE LOOPS
Design three end-to-end agent loops that prove "plan multiple steps, connect
systems, learn from results, keep working toward an outcome". For each:
trigger → steps → evidence shown → human gate → recorded outcome → what the
agent learns for next time. They must use services that already exist or are
named in the plan. No hypothetical integrations.

SECTION 6 — THE CUT LIST
What should be removed or deferred from the plan to protect 20 December?
Be ruthless. For each cut: what is lost, why it is worth losing, and what
replaces it in the demo narrative.

SECTION 7 — REVISED SEQUENCE
A day-by-day 10-day sequence with a gate at the end of each day. Each day:
goal, files likely touched, proof produced, stop condition. Day 1 must match the
existing Alan Day 1 gate (schema, artifacts, plugin shell, connector/voice
spikes, tool manifest).

SECTION 8 — MOAT
Where is the defensible advantage after the demo: data, evidence history,
workflow, Arabic-first experience, policy encoding, or distribution? Say which
is real, which is wishful, and what compounds monthly.

SECTION 9 — FAILURE MODES
The ten ways this fails in a real UAE school or in front of a judge. For each:
early signal, mitigation that fits the constraints, and whether it is a
build-time or positioning fix.

SECTION 10 — QUESTIONS FOR THE FOUNDER
At most 10. Only questions whose answers would change the plan. No filler.

SECTION 11 — SCORECARD
A table: dimension | now | after your ten moves | evidence that would prove it.

RULES
- Cite the context pack or plan section for every factual claim.
- Mark anything you cannot verify as ASSUMPTION.
- Prefer narrow and provable over broad and impressive.
- If a move cannot be demoed in 60 seconds, say so and rank it lower.
- Do not restate the plan back to me.
- Target 2,500–4,000 words. Tables over prose.
```

---

## Follow-up prompt (use once, after the first answer)

```text
Now act as the sceptical judge who has seen ten school-agent pitches today.
Using only your previous answer and the attached pack:
1. Name the three claims most likely to be challenged on stage, and the exact
   evidence that would defend each.
2. Name the one move you would delete if the founder only had five days.
3. Rewrite the one-line pitch so a headmaster repeats it correctly to a
   colleague.
Keep it under 500 words.
```

---

## What to do with the output

- **Accept** only moves that name an existing module or a named seam, have a
  60-second proof, and fit the slice.
- **Freeze** the accepted set into `docs/planning/alan/ORACLE-BRIEF.md` as an
  ordered list with acceptance conditions (keep a copy in `scratch/` for the
  executor if useful).
- **Execute** with the coding agent against that brief. The executor may not
  re-plan; it returns a delta when reality differs.
- **Feed back** only the delta. Do not re-upload the repository.

The oracle is a planning instrument, not an authority. If it contradicts the
context pack, the pack wins.
