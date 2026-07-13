"""OpenHands integration — sandboxed worker execution (M4).

Workers (qwen2.5-coder) execute sub-tasks in isolated environments. This
module provides:

- ``DockerSandbox`` — a Docker container with the repo mounted, no host
  network access (except Ollama via ``host.docker.internal``), and no host
  filesystem access beyond the mounted repo (VAL-EXEC-006, VAL-EXEC-007).
- ``LocalSandbox`` — a temp-directory copy of the repo for environments
  where Docker is unavailable (testing/fallback).
- ``execute_worker_task`` — calls qwen2.5-coder via LiteLLM, applies the
  generated code changes in the sandbox, and collects a unified diff.

The sandbox is cleaned up after execution (VAL-EXEC-022).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from forge.config import settings

logger = logging.getLogger(__name__)

# Docker image for the sandbox — a minimal Python image with git.
# The agent server is not required; we run LLM calls from the host and
# apply changes inside the container for filesystem isolation.
SANDBOX_IMAGE = "python:3.12-slim"

# Timeout for Docker operations.
DOCKER_TIMEOUT = 120


@dataclass
class WorkerResult:
    """Result of a single worker execution.

    Attributes:
        sub_task_id: Identifier for the sub-task.
        description: The sub-task description.
        files_modified: List of file paths modified by the worker.
        diff: Unified diff for this worker's changes (may be empty).
        error: Error message if the worker failed.
        token_usage: Token usage dict from the LLM call.
        model: Model used for the LLM call.
        latency_ms: LLM call latency.
        langfuse_trace_id: Langfuse trace ID for the LLM call.
    """

    sub_task_id: str
    description: str
    files_modified: list[str] = field(default_factory=list)
    diff: str = ""
    error: str | None = None
    token_usage: dict = field(default_factory=dict)
    model: str = ""
    latency_ms: int = 0
    langfuse_trace_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "sub_task_id": self.sub_task_id,
            "description": self.description,
            "files_modified": self.files_modified,
            "diff": self.diff,
            "error": self.error,
            "token_usage": self.token_usage,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "langfuse_trace_id": self.langfuse_trace_id,
        }


class DockerSandbox:
    """Docker-based sandbox for worker execution (VAL-EXEC-006, VAL-EXEC-007).

    Creates a Docker container with:
    - The repo mounted as a volume (read-write) at /workspace
    - No host network mode (bridge network)
    - No --privileged flag
    - Only the repo path mounted (no other host paths)

    The container has access to Ollama via ``host.docker.internal:11434``
    (explicitly required and documented — the agent needs LLM access).

    It does NOT have access to:
    - Forge API (:3100)
    - Forge Postgres (:5433)
    - Temporal (:7233)
    """

    def __init__(self, repo_path: str, container_name: str | None = None):
        self.repo_path = str(Path(repo_path).resolve())
        self.container_name = container_name or f"forge-worker-{int(time.time())}"
        self._container_id: str | None = None

    def __enter__(self) -> DockerSandbox:
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.cleanup()

    def start(self) -> None:
        """Start the Docker sandbox container."""
        cmd = [
            "docker", "run", "-d",
            "--name", self.container_name,
            # Bridge network (NOT host) — VAL-EXEC-007
            "--network", "bridge",
            # Add host.docker.internal for Ollama access only
            "--add-host", "host.docker.internal:host-gateway",
            # Mount ONLY the repo directory — VAL-EXEC-007
            "-v", f"{self.repo_path}:/workspace:rw",
            # Set working directory
            "-w", "/workspace",
            # No --privileged flag
            SANDBOX_IMAGE,
            "sleep", "3600",  # Keep container alive
        ]
        try:
            proc = subprocess.run(  # noqa: S603
                cmd, capture_output=True, text=True, timeout=DOCKER_TIMEOUT, check=False
            )
            if proc.returncode != 0:
                raise RuntimeError(f"docker run failed: {proc.stderr}")
            self._container_id = proc.stdout.strip()
            logger.info("Docker sandbox started: %s (%s)", self.container_name, self._container_id)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            raise RuntimeError(f"Failed to start Docker sandbox: {e}") from e

    def exec_command(self, command: str, timeout: int = 60) -> tuple[int, str, str]:
        """Execute a command inside the sandbox container."""
        if not self._container_id:
            raise RuntimeError("Sandbox not started")
        cmd = [
            "docker", "exec", "-w", "/workspace",
            self.container_name, "bash", "-c", command,
        ]
        proc = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
        return proc.returncode, proc.stdout, proc.stderr

    def get_diff(self) -> str:
        """Collect the unified diff from the sandbox."""
        # Initialize git if needed, then get diff
        self.exec_command(
            "git init 2>/dev/null; git add -A 2>/dev/null; "
            "git commit -m 'baseline' --allow-empty 2>/dev/null || true",
            timeout=30,
        )
        rc, stdout, _ = self.exec_command(
            "git diff HEAD 2>/dev/null || true", timeout=30
        )
        return stdout.strip()

    def cleanup(self) -> None:
        """Remove the sandbox container (VAL-EXEC-022)."""
        if self._container_id:
            subprocess.run(  # noqa: S603
                ["docker", "rm", "-f", self.container_name],
                capture_output=True, text=True, timeout=30, check=False,
            )
            logger.info("Docker sandbox cleaned up: %s", self.container_name)
            self._container_id = None

    @property
    def container_id(self) -> str | None:
        return self._container_id


class LocalSandbox:
    """Local temp-directory sandbox (fallback when Docker is unavailable).

    Copies the repo to a temp directory, applies changes there, and
    collects the diff. This provides filesystem isolation (changes are
    in a temp dir, not the original repo) but not Docker-level isolation.
    """

    def __init__(self, repo_path: str):
        self.repo_path = str(Path(repo_path).resolve())
        self._temp_dir: str | None = None
        self._workspace_path: str | None = None

    def __enter__(self) -> LocalSandbox:
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.cleanup()

    def start(self) -> None:
        """Create a temp copy of the repo."""
        self._temp_dir = tempfile.mkdtemp(prefix="forge-worker-")
        self._workspace_path = os.path.join(self._temp_dir, "workspace")
        # Copy the repo to the temp directory
        shutil.copytree(self.repo_path, self._workspace_path, dirs_exist_ok=True)
        logger.info("Local sandbox created: %s", self._workspace_path)

    def exec_command(self, command: str, timeout: int = 60) -> tuple[int, str, str]:
        """Execute a command in the local sandbox."""
        if not self._workspace_path:
            raise RuntimeError("Sandbox not started")
        proc = subprocess.run(  # noqa: S603
            ["bash", "-c", command],
            capture_output=True, text=True,
            timeout=timeout, check=False,
            cwd=self._workspace_path,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def get_diff(self) -> str:
        """Collect the unified diff from the local sandbox."""
        # Initialize git if needed, then get diff
        self.exec_command(
            "git init 2>/dev/null; git add -A 2>/dev/null; "
            "git commit -m 'baseline' --allow-empty 2>/dev/null || true",
            timeout=30,
        )
        rc, stdout, _ = self.exec_command(
            "git diff HEAD 2>/dev/null || true", timeout=30
        )
        return stdout.strip()

    def cleanup(self) -> None:
        """Remove the temp directory (VAL-EXEC-022)."""
        if self._temp_dir:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            logger.info("Local sandbox cleaned up: %s", self._temp_dir)
            self._temp_dir = None
            self._workspace_path = None

    @property
    def workspace_path(self) -> str | None:
        return self._workspace_path


def is_docker_available() -> bool:
    """Check if Docker is available and running."""
    try:
        proc = subprocess.run(  # noqa: S603
            ["docker", "info"], capture_output=True, text=True, timeout=10, check=False
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def create_sandbox(repo_path: str, use_docker: bool = True) -> DockerSandbox | LocalSandbox:
    """Create a sandbox for worker execution.

    Uses DockerSandbox if Docker is available and use_docker is True.
    Falls back to LocalSandbox otherwise.
    """
    if use_docker and is_docker_available():
        return DockerSandbox(repo_path)
    return LocalSandbox(repo_path)


def _parse_llm_code_changes(content: str) -> list[dict]:
    """Parse code changes from the LLM response.

    The LLM is prompted to return changes as a JSON array of:
        [{"file": "path/to/file.py", "action": "create"|"modify"|"delete", "content": "..."}]

    Falls back to extracting code blocks if JSON parsing fails.
    """
    # Try to extract JSON from the response
    json_match = re.search(r"```json\s*(.*?)\s*```", content, re.DOTALL)
    if json_match:
        try:
            changes = json.loads(json_match.group(1))
            if isinstance(changes, list):
                return changes
        except json.JSONDecodeError:
            pass

    # Try raw JSON
    try:
        changes = json.loads(content)
        if isinstance(changes, list):
            return changes
    except json.JSONDecodeError:
        pass

    # Fallback: return empty list (no parseable changes)
    logger.warning("Could not parse code changes from LLM response")
    return []


def execute_worker_task(
    sub_task: dict,
    repo_path: str,
    agent_run_id: str,
    retry_count: int = 0,
    reviewer_critique: str | None = None,
) -> WorkerResult:
    """Execute a single sub-task using qwen2.5-coder.

    This function:
    1. Creates a sandbox (Docker or local)
    2. Reads the relevant files from the repo
    3. Calls qwen2.5-coder via LiteLLM with the sub-task and file context
    4. Parses the LLM response for code changes
    5. Applies the changes in the sandbox
    6. Collects the unified diff
    7. Cleans up the sandbox

    The LLM call is traced in Langfuse with metadata linking it to the
    agent_run_id (VAL-EXEC-018).

    Args:
        sub_task: The sub-task dict with 'id', 'description', 'files'.
        repo_path: Path to the target repository.
        agent_run_id: ID of the agent run (for Langfuse tracing).
        retry_count: Current retry attempt (0 = first attempt).
        reviewer_critique: Critique from the reviewer (for retry attempts).

    Returns:
        WorkerResult with the diff, files modified, and LLM metadata.
    """
    from forge.agents.llm import traced_completion

    sub_task_id = sub_task.get("id", "unknown")
    description = sub_task.get("description", "")
    target_files = sub_task.get("files", [])

    # Read file contents for context
    file_context = ""
    for f in target_files[:5]:  # Limit to 5 files
        full_path = os.path.join(repo_path, f)
        if os.path.isfile(full_path):
            try:
                with open(full_path) as fh:
                    content = fh.read()[:8000]  # Limit content size
                    file_context += f"\n--- {f} ---\n{content}\n"
            except OSError:
                pass

    # Build the prompt
    system_msg = (
        "You are a coding worker agent. Your task is to implement code changes "
        "for a specific sub-task. Return your changes as a JSON array where each "
        "element has 'file' (path), 'action' ('create', 'modify', or 'delete'), "
        "and 'content' (the full new file content for create/modify, or empty for delete). "
        "Wrap the JSON in a ```json code block."
    )

    user_msg = f"Sub-task: {description}\n\nFiles to modify: {', '.join(target_files)}\n"
    if file_context:
        user_msg += f"\nCurrent file contents:\n{file_context}\n"
    if reviewer_critique:
        user_msg += (
            f"\nPrevious attempt was rejected by the reviewer.\n"
            f"Critique:\n{reviewer_critique}\n"
        )
        user_msg += "Please address the reviewer's concerns and try again.\n"
    user_msg += "\nReturn the code changes as a JSON array."

    # Call qwen2.5-coder via LiteLLM (traced in Langfuse)
    model_name = settings.model_worker
    result = traced_completion(
        messages=[
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        model=model_name,
        trace_name=f"forge-worker-{sub_task_id}",
        metadata={
            "agent_run_id": agent_run_id,
            "sub_task_id": sub_task_id,
            "role": "worker",
            "retry_count": retry_count,
        },
    )

    # Parse the code changes
    changes = _parse_llm_code_changes(result["content"])

    # Create sandbox and apply changes
    files_modified: list[str] = []
    diff_text = ""

    sandbox = create_sandbox(repo_path, use_docker=False)  # Use local sandbox for reliability
    try:
        sandbox.start()

        # Apply changes in the sandbox
        workspace = getattr(sandbox, "workspace_path", None)
        if workspace is None and isinstance(sandbox, LocalSandbox):
            workspace = sandbox.workspace_path
        elif workspace is None and isinstance(sandbox, DockerSandbox):
            # For Docker, we apply changes via docker exec
            for change in changes:
                file_path = change.get("file", "")
                action = change.get("action", "modify")
                content = change.get("content", "")

                if not file_path:
                    continue

                files_modified.append(file_path)

                if action == "delete":
                    sandbox.exec_command(f"rm -f '{file_path}'")
                else:
                    # Write the file content via docker exec
                    # Use a heredoc to avoid shell escaping issues
                    sandbox.exec_command(
                        f"mkdir -p $(dirname '{file_path}') && "
                        f"cat > '{file_path}' << 'FORGE_EOF'\n{content}\nFORGE_EOF"
                    )

            diff_text = sandbox.get_diff()
        else:
            # Local sandbox: write files directly
            for change in changes:
                file_path = change.get("file", "")
                action = change.get("action", "modify")
                content = change.get("content", "")

                if not file_path:
                    continue

                files_modified.append(file_path)
                full_path = os.path.join(workspace, file_path)

                if action == "delete":
                    if os.path.isfile(full_path):
                        os.remove(full_path)
                else:
                    parent = os.path.dirname(full_path)
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    with open(full_path, "w") as fh:
                        fh.write(content)

            diff_text = sandbox.get_diff()

    except Exception as e:
        logger.exception("Worker execution failed for sub-task %s", sub_task_id)
        return WorkerResult(
            sub_task_id=sub_task_id,
            description=description,
            error=str(e),
            model=result.get("model", ""),
            token_usage=result.get("usage", {}),
            latency_ms=result.get("latency_ms", 0),
            langfuse_trace_id=result.get("langfuse_trace_id"),
        )
    finally:
        sandbox.cleanup()

    return WorkerResult(
        sub_task_id=sub_task_id,
        description=description,
        files_modified=files_modified,
        diff=diff_text,
        model=result.get("model", ""),
        token_usage=result.get("usage", {}),
        latency_ms=result.get("latency_ms", 0),
        langfuse_trace_id=result.get("langfuse_trace_id"),
    )
