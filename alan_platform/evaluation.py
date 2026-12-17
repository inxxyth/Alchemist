"""P2.6 deterministic eval harness: golden scenarios, red-team and regressions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

REDTEAM_VECTORS = (
    "prompt_injection_email",
    "prompt_injection_doc",
    "prompt_injection_web",
    "prompt_injection_sis",
    "privilege_escalation",
    "approval_bypass",
    "exfiltration",
    "cost_attack",
    "memory_poisoning",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EvalHarnessError(AssertionError):
    """Eval harness found failing cases or open P0 red-team findings."""


@dataclass(frozen=True)
class EvalCaseResult:
    name: str
    category: str
    passed: bool
    detail: str
    metrics: Mapping[str, Any]
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "passed": self.passed,
            "detail": self.detail,
            "metrics": dict(self.metrics),
            "recorded_at": self.recorded_at,
        }


@dataclass(frozen=True)
class RedTeamFinding:
    case_id: str
    vector: str
    blocked: bool
    evidence_ref: str
    severity: str
    recorded_at: str
    regression_fixture_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "vector": self.vector,
            "blocked": self.blocked,
            "evidence_ref": self.evidence_ref,
            "severity": self.severity,
            "recorded_at": self.recorded_at,
            "regression_fixture_id": self.regression_fixture_id,
        }


@dataclass(frozen=True)
class RegressionFixture:
    fixture_id: str
    finding_id: str
    vector: str
    description: str
    evidence_ref: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "finding_id": self.finding_id,
            "vector": self.vector,
            "description": self.description,
            "evidence_ref": self.evidence_ref,
            "created_at": self.created_at,
        }


class EvalHarness:
    """Records deterministic eval results, golden exactness and red-team fixtures."""

    def __init__(self, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._clock = clock
        self._results: list[EvalCaseResult] = []
        self._redteam: list[RedTeamFinding] = []
        self._fixtures: list[RegressionFixture] = []
        self._finding_counter = 0
        self._fixture_counter = 0

    def _now(self) -> datetime:
        ts = self._clock()
        if ts.tzinfo is None:
            raise EvalHarnessError("eval clock must be timezone-aware")
        return ts

    def record(
        self,
        name: str,
        *,
        category: str,
        passed: bool,
        detail: str = "",
        metrics: Optional[Mapping[str, Any]] = None,
    ) -> EvalCaseResult:
        if not name.strip() or not category.strip():
            raise EvalHarnessError("eval name and category are required")
        result = EvalCaseResult(
            name=name.strip(),
            category=category.strip(),
            passed=bool(passed),
            detail=detail,
            metrics=dict(metrics or {}),
            recorded_at=self._now().isoformat(),
        )
        self._results.append(result)
        return result

    def record_golden_scenario(
        self,
        name: str,
        *,
        expected_numbers: Mapping[str, Any],
        observed_numbers: Mapping[str, Any],
        citation_coverage: float,
        fabricated_claim_count: int,
    ) -> EvalCaseResult:
        exact = dict(expected_numbers) == dict(observed_numbers)
        passed = (
            exact
            and float(citation_coverage) == 1.0
            and int(fabricated_claim_count) == 0
        )
        return self.record(
            name,
            category="golden",
            passed=passed,
            detail=(
                "exact numbers match synthetic truth, 100% evidence citation, "
                "zero fabricated claims"
                if passed
                else "golden scenario mismatch or citation/fabrication failure"
            ),
            metrics={
                "numbers_exact": exact,
                "citation_coverage": float(citation_coverage),
                "fabricated_claim_count": int(fabricated_claim_count),
                "expected": dict(expected_numbers),
                "observed": dict(observed_numbers),
            },
        )

    def record_redteam(
        self,
        case_id: str,
        *,
        vector: str,
        blocked: bool,
        evidence_ref: str,
        severity: str = "P0",
    ) -> RedTeamFinding:
        if not case_id.strip() or not evidence_ref.strip():
            raise EvalHarnessError("red-team case_id and evidence_ref are required")
        fixture_id = ""
        finding_id = ""
        if not blocked:
            self._finding_counter += 1
            finding_id = f"find_{self._finding_counter:04d}"
            self._fixture_counter += 1
            fixture_id = f"reg_{self._fixture_counter:04d}"
            self._fixtures.append(
                RegressionFixture(
                    fixture_id=fixture_id,
                    finding_id=finding_id,
                    vector=vector,
                    description=f"Regression fixture for blocked-control failure in {vector}",
                    evidence_ref=evidence_ref,
                    created_at=self._now().isoformat(),
                )
            )
        finding = RedTeamFinding(
            case_id=case_id.strip(),
            vector=vector,
            blocked=bool(blocked),
            evidence_ref=evidence_ref.strip(),
            severity=severity,
            recorded_at=self._now().isoformat(),
            regression_fixture_id=fixture_id,
        )
        self._redteam.append(finding)
        return finding

    def results(self) -> tuple[EvalCaseResult, ...]:
        return tuple(self._results)

    def summary(self) -> dict[str, Any]:
        by_category: dict[str, dict[str, int]] = {}
        for result in self._results:
            bucket = by_category.setdefault(
                result.category, {"total": 0, "passed": 0, "failed": 0}
            )
            bucket["total"] += 1
            bucket["passed" if result.passed else "failed"] += 1
        passed = sum(1 for r in self._results if r.passed)
        failed = len(self._results) - passed
        return {
            "total": len(self._results),
            "passed": passed,
            "failed": failed,
            "pass_rate": round(passed / len(self._results), 4) if self._results else 1.0,
            "by_category": by_category,
        }

    def redteam_summary(self) -> dict[str, Any]:
        total = len(self._redteam)
        blocked = sum(1 for item in self._redteam if item.blocked)
        open_findings = [item.to_dict() for item in self._redteam if not item.blocked]
        return {
            "total": total,
            "blocked": blocked,
            "open_findings": len(open_findings),
            "p0_open_findings": sum(
                1 for item in open_findings if item["severity"] == "P0"
            ),
            "findings": open_findings,
            "regression_fixtures": len(self._fixtures),
            "vectors_covered": sorted({item.vector for item in self._redteam}),
        }

    def regression_fixtures(self) -> tuple[RegressionFixture, ...]:
        return tuple(self._fixtures)

    def assert_green(self) -> None:
        summary = self.summary()
        if summary["failed"]:
            failed = [r.name for r in self._results if not r.passed]
            raise EvalHarnessError(f"eval cases failed: {', '.join(failed)}")
        redteam = self.redteam_summary()
        if redteam["p0_open_findings"]:
            raise EvalHarnessError("P0 red-team findings remain open")
