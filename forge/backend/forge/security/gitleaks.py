"""Gitleaks pre-flight secrets scanning (NFR4 / VAL-EXEC-002/003/004).

Runs ``gitleaks detect`` on a target repository directory before any
OpenHands agent is invoked. If secrets are detected, the calling code
blocks execution, sets ``agent_runs.gitleaks_status='fail'``, files a
security Work Order, and records an audit event.

Supported detection (VAL-EXEC-004): AWS access keys, GitHub PATs (ghp_),
GitLab tokens (glpat-), private SSH key blocks, Slack tokens, and generic
high-entropy strings. Gitleaks' built-in ruleset covers all of these.

Usage::

    result = run_gitleaks_scan("/path/to/repo")
    if result.has_secrets:
        # block execution, file security Work Order
    else:
        # proceed to orchestrator node
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Gitleaks binary path — check $PATH, then common Homebrew locations.
_GITLEAKS_CANDIDATES = [
    "gitleaks",  # $PATH
    "/opt/homebrew/bin/gitleaks",  # Apple Silicon Homebrew
    "/usr/local/bin/gitleaks",  # Intel Homebrew
]


def _find_gitleaks_binary() -> str | None:
    """Locate the gitleaks binary."""
    for candidate in _GITLEAKS_CANDIDATES:
        path = shutil.which(candidate) if candidate != "gitleaks" else None
        if path:
            return path
        # For bare "gitleaks", let shutil.which search $PATH.
        if candidate == "gitleaks":
            path = shutil.which("gitleaks")
            if path:
                return path
        elif os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


@dataclass
class GitleaksFinding:
    """A single secret finding from gitleaks."""

    rule_id: str
    description: str
    file: str
    start_line: int
    end_line: int
    secret: str  # The matched secret value (redacted in logs)
    match: str  # The raw match string

    def to_dict(self) -> dict:
        """Full serialization including secret and match values.

        WARNING: This exposes raw secrets. Use ``to_redacted_dict()`` for
        any serialization that will be persisted to audit_events.metadata,
        returned in API responses, or written to logs.
        """
        return asdict(self)

    def to_redacted_dict(self) -> dict:
        """Serialize excluding secret and match fields.

        This is the safe serialization method for audit event metadata,
        API response bodies, and any other surface where raw secrets
        must not appear. The ``secret`` and ``match`` fields are removed
        and a boolean ``secret_redacted`` flag is added so consumers know
        a secret was detected without seeing its value.
        """
        d = asdict(self)
        d.pop("secret", None)
        d.pop("match", None)
        d["secret_redacted"] = True
        return d


@dataclass
class GitleaksResult:
    """Result of a gitleaks scan.

    Attributes:
        status: "pass" if no secrets found, "fail" if secrets detected,
                "error" if the scan itself failed.
        findings: List of detected secrets (empty if status="pass").
        error: Error message if status="error".
        scan_duration_seconds: How long the scan took.
        binary_path: Path to the gitleaks binary used.
    """

    status: str  # "pass", "fail", "error"
    findings: list[GitleaksFinding] = field(default_factory=list)
    error: str | None = None
    scan_duration_seconds: float | None = None
    binary_path: str | None = None

    @property
    def has_secrets(self) -> bool:
        """True if secrets were detected (status='fail')."""
        return self.status == "fail"

    @property
    def finding_count(self) -> int:
        return len(self.findings)

    def to_dict(self) -> dict:
        """Serialize to a JSON-safe dict for audit events / API responses.

        WARNING: This includes raw secret and match values in the findings.
        Use ``to_redacted_dict()`` for any serialization that will be
        persisted to audit_events.metadata, returned in API responses,
        or written to logs.
        """
        return {
            "status": self.status,
            "finding_count": self.finding_count,
            "findings": [f.to_dict() for f in self.findings],
            "error": self.error,
            "scan_duration_seconds": self.scan_duration_seconds,
            "binary_path": self.binary_path,
        }

    def to_redacted_dict(self) -> dict:
        """Serialize excluding secret and match fields from findings.

        This is the safe serialization method for audit event metadata,
        API response bodies, and any other surface where raw secrets
        must not appear. Each finding's ``secret`` and ``match`` fields
        are excluded via ``GitleaksFinding.to_redacted_dict()``.
        """
        return {
            "status": self.status,
            "finding_count": self.finding_count,
            "findings": [f.to_redacted_dict() for f in self.findings],
            "error": self.error,
            "scan_duration_seconds": self.scan_duration_seconds,
            "binary_path": self.binary_path,
        }


def _parse_gitleaks_json(raw: str) -> list[GitleaksFinding]:
    """Parse gitleaks JSON output into structured findings.

    Gitleaks v8.x emits a JSON **array** of finding objects, e.g.::

        [{"Description":"AWS Access Key","RuleID":"aws-access-token",...}, ...]

    When no secrets are found, it emits ``[]``.
    """
    raw = raw.strip()
    if not raw:
        return []

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Fallback: try JSON Lines format (one object per line).
        findings: list[GitleaksFinding] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Unparseable gitleaks output line: %s", line[:100])
                continue
            if isinstance(obj, dict):
                findings.append(_finding_from_dict(obj))
        return findings

    # Standard case: JSON array of finding objects.
    if isinstance(data, list):
        return [_finding_from_dict(obj) for obj in data if isinstance(obj, dict)]

    # Single object (unlikely but handle gracefully).
    if isinstance(data, dict):
        return [_finding_from_dict(data)]

    return []


def _finding_from_dict(obj: dict) -> GitleaksFinding:
    """Build a GitleaksFinding from a gitleaks JSON dict."""
    return GitleaksFinding(
        rule_id=obj.get("RuleID", "unknown"),
        description=obj.get("Description", ""),
        file=obj.get("File", ""),
        start_line=obj.get("StartLine", 0),
        end_line=obj.get("EndLine", 0),
        secret=obj.get("Secret", ""),
        match=obj.get("Match", ""),
    )


def run_gitleaks_scan(
    repo_path: str | Path,
    *,
    config_path: str | Path | None = None,
    timeout: int = 300,
) -> GitleaksResult:
    """Run a gitleaks scan on the given repository directory.

    Args:
        repo_path: Path to the repository to scan.
        config_path: Optional custom gitleaks config (toml). If omitted,
            gitleaks uses its built-in ruleset which covers AWS keys,
            GitHub PATs, GitLab tokens, SSH private keys, Slack tokens,
            and generic high-entropy patterns.
        timeout: Scan timeout in seconds.

    Returns:
        GitleaksResult with status "pass", "fail", or "error".

    Note:
        Gitleaks exits with code 0 when no secrets are found and code 1
        when secrets ARE found. Both are valid outcomes. Non-zero,
        non-one exit codes indicate an error.
    """
    repo_path = Path(repo_path)
    if not repo_path.is_dir():
        return GitleaksResult(
            status="error",
            error=f"repo_path does not exist or is not a directory: {repo_path}",
        )

    binary = _find_gitleaks_binary()
    if binary is None:
        return GitleaksResult(
            status="error",
            error=(
                "gitleaks binary not found. Install via 'brew install gitleaks' "
                "or download from https://github.com/gitleaks/gitleaks/releases."
            ),
        )

    # Build the gitleaks command.
    # `detect` with --no-git scans the working tree directly (no git history
    # needed). This is appropriate for pre-flight scanning of a repo before
    # OpenHands touches it — we care about secrets in the current files.
    cmd: list[str] = [
        binary,
        "detect",
        "--source",
        str(repo_path),
        "--no-git",
        "--report-format",
        "json",
        "--report-path",
        "-",  # stdout
        "--no-banner",
        "--exit-code",
        "1",  # exit 1 when leaks found (default, but explicit)
    ]
    if config_path:
        cmd.extend(["--config", str(config_path)])

    logger.info("Running gitleaks scan on %s", repo_path)
    import time

    start = time.monotonic()
    try:
        proc = subprocess.run(  # noqa: S603 — binary path is validated
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,  # we handle exit codes ourselves
        )
    except subprocess.TimeoutExpired:
        return GitleaksResult(
            status="error",
            error=f"gitleaks scan timed out after {timeout}s",
            binary_path=binary,
        )
    except FileNotFoundError:
        return GitleaksResult(
            status="error",
            error=f"gitleaks binary not found at {binary}",
        )

    duration = time.monotonic() - start

    # Exit code 0 = no leaks, exit code 1 = leaks found.
    # Any other exit code is an error.
    if proc.returncode not in (0, 1):
        return GitleaksResult(
            status="error",
            error=(
                f"gitleaks exited with code {proc.returncode}. "
                f"stderr: {proc.stderr[:500]}"
            ),
            scan_duration_seconds=duration,
            binary_path=binary,
        )

    findings = _parse_gitleaks_json(proc.stdout)

    if findings:
        logger.warning(
            "Gitleaks detected %d secret(s) in %s", len(findings), repo_path
        )
        return GitleaksResult(
            status="fail",
            findings=findings,
            scan_duration_seconds=duration,
            binary_path=binary,
        )

    logger.info("Gitleaks scan passed (no secrets) for %s", repo_path)
    return GitleaksResult(
        status="pass",
        scan_duration_seconds=duration,
        binary_path=binary,
    )
