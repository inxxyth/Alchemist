"""Production GCC regional config and group benchmark persistence (P5.26)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from alan_platform.gcc import RegionalConfigService
from alan_platform.group_console import GroupBenchmarkService, GroupConsoleService


class GccPersistenceError(RuntimeError):
    def __init__(self, message: str, *, code: str = "GCC_PERSISTENCE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def save_gcc_state(
    path: str | os.PathLike[str],
    *,
    regional: RegionalConfigService,
    benchmarks: GroupBenchmarkService,
) -> dict[str, int]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "regional_configs": regional.export_configs(),
        "benchmark_metrics": benchmarks.export_metrics(),
        "benchmark_threshold": benchmarks.threshold,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    fd, temp_name = tempfile.mkstemp(prefix=".gcc-state-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return {
        "regional_configs": len(payload["regional_configs"]),
        "benchmark_metrics": len(payload["benchmark_metrics"]),
    }


def load_gcc_state(
    path: str | os.PathLike[str],
    *,
    regional: RegionalConfigService,
    benchmarks: GroupBenchmarkService,
    console: GroupConsoleService,
) -> dict[str, int]:
    target = Path(path)
    if not target.exists():
        return {"regional_configs": 0, "benchmark_metrics": 0}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GccPersistenceError("GCC state file could not be read", code="STATE_CORRUPT") from exc
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise GccPersistenceError("GCC state file has an unsupported version", code="STATE_CORRUPT")
    configs = raw.get("regional_configs")
    metrics = raw.get("benchmark_metrics")
    if not isinstance(configs, list) or not isinstance(metrics, list):
        raise GccPersistenceError("GCC state file is malformed", code="STATE_CORRUPT")
    restored_configs = regional.import_configs(configs)
    restored_metrics = benchmarks.import_metrics(metrics)
    return {"regional_configs": restored_configs, "benchmark_metrics": restored_metrics}
