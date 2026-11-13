# Release gate — final commit / Alan branch readiness

Use this before a release commit or before creating `alan-v1`.

## 1. Tree and branch

- [ ] `git status --short` reviewed; only intended files are changed.
- [ ] Current branch is the expected branch (`grading-v1` before Alan).
- [ ] No `.env`, secrets, real PII, `my-video/`, `web/node_modules/`,
      `web/dist/` or `scratch/` staged.
- [ ] `git diff --check` is clean.

## 2. Product invariants

- [ ] No unapproved write path added.
- [ ] No direct email/WhatsApp/portal send added.
- [ ] No `write` tool added to `agent/`.
- [ ] No invented policy/count/student fact.
- [ ] Tenant isolation preserved.
- [ ] PII scrub and curfew preserved.
- [ ] Offline path (`MSOE_LLM_EXTERNAL=off`) preserved.
- [ ] DDL is additive; no `DROP`.

## 3. Tests

- [ ] Targeted Python suite green.
- [ ] Adjacent Python suite green.
- [ ] Integration test added/updated for DB/approval changes.
- [ ] Web `npx tsc --noEmit` green.
- [ ] Web `npm test` green.
- [ ] Web `npm run build` green.
- [ ] Full `make test` / `make test-full` run, or environment failures
      documented with exact reasons.

## 4. Review

- [ ] `alan-reviewer` review completed.
- [ ] P0/P1 findings resolved or explicitly accepted by the owner.
- [ ] Missing tests called out and either added or ticketed.

## 5. Docs and handoff

- [ ] `docs/` updated if behavior/contracts/env vars changed.
- [ ] `IMPLEMENTATION-LEDGER.md` updated.
- [ ] Handoff written with exact commands and results.
- [ ] Known limitations and next step recorded.

## 6. Commit

- [ ] Commits are small and logically grouped.
- [ ] Commit messages use the project prefixes.
- [ ] No force-push, no `git reset --hard` on shared work.
- [ ] Push only when the owner explicitly asks.

## 7. Alan branch

- [ ] `grading-v1` is clean and verified.
- [ ] `alan-v1` does not already exist.
- [ ] Alan Day 1 kickoff prompt reviewed.
- [ ] Alan plan moved to `docs/planning/alan/` as the first Day 1 commit.

## Sign-off

```text
RELEASE: PASS | FAIL | BLOCKED
BRANCH:
COMMIT:
TESTS:
REVIEW:
DOCS:
OWNER:
NOTES:
```
