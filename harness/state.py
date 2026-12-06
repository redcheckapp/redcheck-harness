"""Where the harness keeps its state: the active contract, drafts and evidence.

It lives outside every repo (~/.redcheck-harness by default) so it never gets
committed by mistake, and the gate never lets an agent write here, except
contract drafts.
"""

from __future__ import annotations

import os
from pathlib import Path


HARNESS_CODE = Path(__file__).resolve().parents[1]  # this redcheck-harness checkout


def state_dir() -> Path:
    """Overridable with REDCHECK_HARNESS_HOME (tests use a temporary folder)."""
    return Path(os.environ.get("REDCHECK_HARNESS_HOME", Path.home() / ".redcheck-harness")).expanduser().resolve()


def active_contract_path() -> Path:
    return state_dir() / "active.json"


def drafts_dir() -> Path:
    return state_dir() / "drafts"


def evidence_dir() -> Path:
    return state_dir() / "evidence"
