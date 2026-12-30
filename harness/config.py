"""Centralized path and environment configuration for the Harness."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPECS_DIR = REPO_ROOT / "specs"
CONTRACTS_DIR = SPECS_DIR / "contracts"
WORKSPACE_DIR = REPO_ROOT / "workspace"
DESIGNS_DIR = WORKSPACE_DIR / "designs"
PIPELINES_DIR = WORKSPACE_DIR / "pipelines"
TESTS_DIR = WORKSPACE_DIR / "tests"
LOGS_DIR = WORKSPACE_DIR / ".harness_logs"
STAGING_DIR = WORKSPACE_DIR / ".staging"
OUTPUTS_DIR = WORKSPACE_DIR / "outputs"
METRICS_REPO_DIR = WORKSPACE_DIR / "metrics_repo"


def get_vault_dir() -> Path:
    """Return the isolated Vault path (configurable via HARNESS_VAULT_DIR)."""
    env_val = os.environ.get("HARNESS_VAULT_DIR")
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (REPO_ROOT / ".vault").resolve()


def get_dev_data_dir() -> Path:
    return get_vault_dir() / "data_raw" / "dev"


def get_hidden_data_dir() -> Path:
    return get_vault_dir() / "data_raw" / "hidden"


def get_oracle_dir() -> Path:
    return get_vault_dir() / "oracle"


def get_hidden_eval_dir() -> Path:
    return get_vault_dir() / "hidden_eval"


MIN_CELL_COUNT = 10
MAX_STDOUT_LINES = 30
