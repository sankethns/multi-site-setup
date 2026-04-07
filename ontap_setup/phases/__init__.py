"""Phase registry — maps phase names to their entry-point functions.

To add a new phase: create a new file in this directory with a single
public function, then append an entry to PHASE_REGISTRY below.
"""

from __future__ import annotations

from typing import Any, Callable

from ..config import SetupConfig

from .validate_inputs import validate_inputs
from .svm_rename import configure_svm_rename
from .intercluster_lifs import configure_intercluster_lifs
from .cluster_peering import configure_cluster_peering
from .svm_peering import configure_svm_peering
from .iscsi import configure_iscsi
from .advanced_settings import configure_advanced_settings
from .mediator import configure_mediator
from .e2e_validation import run_e2e_validation

PhaseFunc = Callable[[SetupConfig], None]

PHASE_REGISTRY: list[tuple[str, PhaseFunc]] = [
    ("validate_inputs", validate_inputs),
    ("svm_rename", configure_svm_rename),
    ("intercluster_lifs", configure_intercluster_lifs),
    ("cluster_peering", configure_cluster_peering),
    ("svm_peering", configure_svm_peering),
    ("iscsi", configure_iscsi),
    ("advanced_settings", configure_advanced_settings),
    ("mediator", configure_mediator),
    ("e2e_validation", run_e2e_validation),
]
