# OpenCode system for Alchemist / Alan

This folder is the **canonical** OpenCode setup for the repository. It keeps
project context, agent roles, commands, templates and sync tooling in one
place.

## Layout

```text
opencode/
├── opencode.md                 # project bible: context, invariants, workflow
├── README.md                   # this file
├── agent/                      # canonical agent definitions (9)
│   ├── README.md               # roster, routing, handoff protocol
│   ├── alan-lead.md            # primary orchestrator
│   ├── alan-explorer.md        # read-only reconnaissance
│   ├── alan-domain.md          # domain services
│   ├── alan-connectors.md      # SIS/connectors/transports
│   ├── alan-knowledge.md       # graph/policy/evidence
│   ├── alan-ui.md              # React/TypeScript SPA
│   ├── alan-reviewer.md        # adversarial review
│   ├── alan-qa.md              # verification/release gate
│   └── alan-docs.md            # docs/handoff
├── commands/                   # slash commands
│   ├── README.md
│   ├── alan-plan.md
│   ├── alan-status.md
│   ├── alan-review.md
│   ├── alan-verify.md
│   ├── alan-handoff.md
│   ├── alan-release.md
│   └── alan-kickoff.md
├── templates/                  # task brief, handoff, review, verification, release gate
├── sync-opencode.sh            # canonical → .opencode/
└── check-opencode.sh           # frontmatter, JSON and drift checks
```

OpenCode discovers:

- `AGENTS.md` at the repo root (short, mandatory pointer);
- `opencode/opencode.md` via `instructions` in `opencode.json`;
- `.opencode/agents/*.md` and `.opencode/commands/*.md` (synced copies).

## Why the split

OpenCode only discovers project agents in `.opencode/agents/`, but the team
wants a readable, reviewable canonical folder. The sync step keeps both in
lockstep:

```bash
make opencode-sync     # opencode/agent + opencode/commands → .opencode/
make opencode-check    # validate frontmatter, JSON and sync drift
```

Edit **only** `opencode/`. Never edit `.opencode/` directly.

## First use

1. Read `opencode/opencode.md`.
2. Read `opencode/agent/README.md`.
3. Run `make opencode-check`.
4. Start a session. `alan-lead` is the default agent.
5. Use `/alan-plan`, `/alan-status`, `/alan-review`, `/alan-verify`,
   `/alan-handoff` for the standard workflow.

## Adding an agent

1. Create `opencode/agent/<name>.md` with V2 frontmatter:
   `description`, `mode`, `permissions`, optional `steps`/`color`/`model`.
2. Put the system prompt in the body.
3. Add it to `opencode/agent/README.md` and the routing table.
4. Run `make opencode-sync && make opencode-check`.
5. Test it on a small task before relying on it.

## Adding a command

1. Create `opencode/commands/<name>.md`.
2. Add frontmatter (`description`, optional `agent`, `model`, `subagent`).
3. Use `$ARGUMENTS` or `$1`, `$2` for inputs.
4. Add it to `opencode/commands/README.md`.
5. Run `make opencode-sync && make opencode-check`.

## Guardrails in this setup

- `alan-lead` is the only primary agent; specialists cannot spawn subagents.
- `alan-explorer` and `alan-reviewer` are read-only.
- `alan-ui` can only edit `web/**`.
- `alan-docs` can only edit Markdown.
- Global permissions ask for shell, allow routine git/test commands, and deny
  push/reset/sudo/`rm -rf`.
- Policies hard-deny push, sudo, `rm -rf` and `.env` edits.

These are convenience and safety rails, not a substitute for the product’s own
approval, tenancy, PII and evidence invariants.
