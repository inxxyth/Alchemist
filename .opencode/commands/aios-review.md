---
description: "Adversarial read-only review of the current diff: approval bypass, tenant/PII leaks, invented facts, offline regressions, missing tests."
agent: aios-lead
---

Review the current uncommitted diff (`git diff`, plus untracked files if
relevant). Read-only: do not edit.

$ARGUMENTS

Report findings by severity (P0 approval bypass/data loss/tenant leak;
P1 correctness/security/missing test; P2 maintainability; P3 style), each with
file:line and a concrete fix. End with a one-line verdict: safe to verify, or
must-fix list first. No finding without evidence; no "looks fine" without
naming the checks you ran.
