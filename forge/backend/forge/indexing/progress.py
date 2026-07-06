"""In-memory indexing progress tracker.

Records per-repo indexing progress so the API can expose it via
``GET /api/indexing/status`` (VAL-WORKORDER-020). Progress is tracked by
``repo_path``: a single indexing run updates one entry.

This is intentionally an in-memory singleton — indexing runs are short-lived
and a single API process tracks them. If the API restarts mid-index, the
client can simply re-trigger indexing (it is idempotent,
VAL-WORKORDER-010).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class IndexProgress:
    """Progress for a single indexing run."""

    repo_path: str
    status: str = "pending"  # pending, in_progress, complete, failed
    total_files: int = 0
    files_processed: int = 0
    chunks_extracted: int = 0
    chunks_embedded: int = 0
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    last_error_file: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict for API responses."""
        return {
            "repo_path": self.repo_path,
            "status": self.status,
            "total_files": self.total_files,
            "files_processed": self.files_processed,
            "chunks_extracted": self.chunks_extracted,
            "chunks_embedded": self.chunks_embedded,
            "error": self.error,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "last_error_file": self.last_error_file,
            "errors": list(self.errors),
        }


class _ProgressRegistry:
    """Thread-safe registry of indexing progress by repo_path."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, IndexProgress] = {}

    def start(self, repo_path: str, total_files: int) -> IndexProgress:
        with self._lock:
            entry = IndexProgress(
                repo_path=repo_path,
                status="in_progress",
                total_files=total_files,
                started_at=datetime.now(UTC),
            )
            self._entries[repo_path] = entry
            return entry

    def update(
        self,
        repo_path: str,
        *,
        files_processed: int | None = None,
        chunks_extracted: int | None = None,
        chunks_embedded: int | None = None,
    ) -> None:
        with self._lock:
            entry = self._entries.get(repo_path)
            if entry is None:
                return
            if files_processed is not None:
                entry.files_processed = files_processed
            if chunks_extracted is not None:
                entry.chunks_extracted = chunks_extracted
            if chunks_embedded is not None:
                entry.chunks_embedded = chunks_embedded

    def record_error(self, repo_path: str, file_path: str, error: str) -> None:
        with self._lock:
            entry = self._entries.get(repo_path)
            if entry is None:
                return
            entry.last_error_file = file_path
            entry.errors.append({"file": file_path, "error": error})

    def complete(self, repo_path: str) -> None:
        with self._lock:
            entry = self._entries.get(repo_path)
            if entry is None:
                return
            entry.status = "complete"
            entry.completed_at = datetime.now(UTC)

    def fail(self, repo_path: str, error: str) -> None:
        with self._lock:
            entry = self._entries.get(repo_path)
            if entry is None:
                return
            entry.status = "failed"
            entry.error = error
            entry.completed_at = datetime.now(UTC)

    def get(self, repo_path: str) -> IndexProgress | None:
        with self._lock:
            return self._entries.get(repo_path)

    def all(self) -> list[IndexProgress]:
        with self._lock:
            return list(self._entries.values())


# Module-level singleton.
index_progress = _ProgressRegistry()


def progress_snapshot(repo_path: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
    """Return a JSON snapshot of indexing progress.

    If ``repo_path`` is given, returns a single progress dict (or None if no
    indexing has been triggered for that repo). Otherwise returns a list of
    all progress entries.
    """
    if repo_path is not None:
        entry = index_progress.get(repo_path)
        return entry.to_dict() if entry else None
    return [e.to_dict() for e in index_progress.all()]
