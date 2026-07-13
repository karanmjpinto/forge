"""Security modules — Gitleaks pre-flight secrets scanning (NFR4).

Before OpenHands touches any code, the target repo is scanned with Gitleaks
for secrets. If secrets are detected, execution is blocked and a security
Work Order is filed (VAL-EXEC-002/003/004, VAL-CROSS-014/015/017).
"""

from __future__ import annotations

from forge.security.gitleaks import (
    GitleaksFinding,
    GitleaksResult,
    run_gitleaks_scan,
)

__all__ = [
    "GitleaksFinding",
    "GitleaksResult",
    "run_gitleaks_scan",
]
