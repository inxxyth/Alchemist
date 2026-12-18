# Battle-test results

This folder holds the battle-test scoreboard and per-round logs. See
`../veylora-battletest.md` for the full instructions, matrix and 100% success
definition.

- `RESULTS.md` — live status table; update after every run/fix.
- `round-NN.md` — one file per battle-test/fix round with commands, evidence
  excerpts, timings and failure root causes.
- `screens/` — synthetic-only screenshots for UI/polish checks.

Rules:
- Never put secrets, tokens, API keys, `.env` contents or real PII in logs.
- Use synthetic data only; mask account identifiers when noting provider
  accounts.
- `PASS` requires recorded evidence against the live bench; `FAIL` requires
  reproduction and fix tracking; `BLOCKED` requires the exact missing credential
  or fixture.
