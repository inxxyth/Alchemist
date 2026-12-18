"""Simulated synthetic school ERP/SIS for Alan battle testing."""

from .generator import (
    DEFAULT_AS_OF,
    DEFAULT_SEED,
    SimulationConfig,
    canonical_dataset_hash,
    generate_erp_dataset,
    summary,
)

__all__ = [
    "DEFAULT_AS_OF",
    "DEFAULT_SEED",
    "SimulationConfig",
    "canonical_dataset_hash",
    "generate_erp_dataset",
    "summary",
]
