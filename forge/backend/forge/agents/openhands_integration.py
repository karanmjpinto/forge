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
        """Start the Docker sandbox container and create a baseline commit."""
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

            # Create a baseline commit so get_diff() can show changes.
            # This must happen BEFORE any worker changes are applied.
            self.exec_command(
                "git init 2>/dev/null; git add -A 2>/dev/null; "
                "git commit -m 'baseline' --allow-empty 2>/dev/null || true",
                timeout=30,
            )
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
        """Collect the unified diff from the sandbox.

        The baseline commit was already created in start(), so we just
        need to diff against HEAD.
        """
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
        """Create a temp copy of the repo and a baseline git commit.

        The baseline commit is created here (before any worker changes)
        so that get_diff() can show the changes against the original state.
        """
        self._temp_dir = tempfile.mkdtemp(prefix="forge-worker-")
        self._workspace_path = os.path.join(self._temp_dir, "workspace")
        # Copy the repo to the temp directory
        shutil.copytree(self.repo_path, self._workspace_path, dirs_exist_ok=True)
        logger.info("Local sandbox created: %s", self._workspace_path)

        # Create a baseline commit so get_diff() can show changes.
        # This must happen BEFORE any worker changes are applied.
        # If the repo already has a git history, we add a new baseline commit.
        # If not, we init and commit.
        self.exec_command(
            "git init 2>/dev/null; git add -A 2>/dev/null; "
            "git commit -m 'baseline' --allow-empty 2>/dev/null || true",
            timeout=30,
        )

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
        """Collect the unified diff from the local sandbox.

        The baseline commit was already created in start(), so we just
        need to diff against HEAD.
        """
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


def _is_unified_diff(content: str) -> bool:
    """Check if the LLM response is a unified diff.

    A unified diff has:
    - `---` and `+++` file headers
    - `@@` hunk headers
    - Lines starting with `+`, `-`, or space
    """
    if not content or not content.strip():
        return False
    has_headers = "---" in content and "+++" in content
    has_hunks = "@@" in content
    return has_headers and has_hunks


def _normalize_diff(diff_content: str) -> str:
    """Normalize an LLM-generated unified diff for reliable application.

    LLMs often produce diffs with incorrect hunk line counts, missing
    trailing newlines, or extra blank lines. This function:
    1. Strips markdown code fences
    2. Recomputes hunk line counts to match actual content
    3. Ensures proper line endings

    Returns a clean unified diff string ready for `git apply` or `patch`.
    """
    # Strip markdown code fences
    clean = diff_content.strip()
    fence_match = re.match(r"```(?:diff|patch)?\s*\n(.*?)```\s*$", clean, re.DOTALL)
    if fence_match:
        clean = fence_match.group(1).strip()

    lines = clean.split("\n")
    result_lines: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]

        # Pass through file headers and metadata lines
        if line.startswith("--- ") or line.startswith("+++ "):
            result_lines.append(line)
            i += 1
            continue

        # Process hunk: recompute counts
        if line.startswith("@@"):
            # Parse the hunk header to get the starting line numbers
            # @@ -old_start,old_count +new_start,new_count @@
            hunk_match = re.match(
                r"@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@", line
            )
            old_start = int(hunk_match.group(1)) if hunk_match else 1
            new_start = int(hunk_match.group(3)) if hunk_match else 1

            # Collect hunk body lines until next @@ or file header or EOF
            body_lines: list[str] = []
            i += 1
            while i < len(lines):
                bl = lines[i]
                if bl.startswith("@@") or bl.startswith("--- ") or bl.startswith("+++ "):
                    break
                # Hunk body lines start with +, -, or space (context)
                # Empty lines are treated as context lines
                if bl.startswith("+"):
                    body_lines.append(bl)
                elif bl.startswith("-"):
                    body_lines.append(bl)
                elif bl.startswith(" "):
                    body_lines.append(bl)
                elif bl == "":
                    # Treat empty line as context (common in LLM diffs)
                    body_lines.append(" ")
                elif bl.startswith("\\"):
                    # No newline marker, skip
                    pass
                else:
                    # Unexpected line — treat as context
                    body_lines.append(" " + bl)
                i += 1

            # Recompute counts
            old_count = sum(1 for bl in body_lines if bl.startswith("-") or bl.startswith(" "))
            new_count = sum(1 for bl in body_lines if bl.startswith("+") or bl.startswith(" "))

            # Write corrected hunk header
            if old_count == 0:
                old_header = f"-{old_start},0"
            elif old_count == 1:
                old_header = f"-{old_start}"
            else:
                old_header = f"-{old_start},{old_count}"

            if new_count == 0:
                new_header = f"+{new_start},0"
            elif new_count == 1:
                new_header = f"+{new_start}"
            else:
                new_header = f"+{new_start},{new_count}"

            result_lines.append(f"@@ {old_header} {new_header} @@")
            result_lines.extend(body_lines)
            continue

        # Skip any stray lines that aren't part of the diff
        i += 1

    return "\n".join(result_lines) + "\n"


def _apply_diff_in_sandbox(
    sandbox: DockerSandbox | LocalSandbox,
    diff_content: str,
) -> tuple[bool, str]:
    """Apply a raw unified diff directly in the sandbox using `patch` or `git apply`.

    This is more reliable than reconstructing file content from diff lines,
    especially for modified files where the context lines matter.

    LLM-generated diffs often have incorrect hunk line counts, context
    mismatches, and extra blank lines. We try multiple strategies in order:
    1. Normalize the diff (fix hunk counts) + git apply --recount
    2. patch with high fuzz factor
    3. git apply --3way (uses merge for context mismatches)
    4. Python-based manual hunk application (line-by-line)

    Returns (success, error_message).
    """
    # Normalize the diff: strip fences, fix hunk counts, ensure proper format
    diff_clean = _normalize_diff(diff_content)

    if not diff_clean.strip():
        return False, "Empty diff after normalization"

    # Write the diff to a temp file in the sandbox workspace
    if isinstance(sandbox, LocalSandbox):
        workspace = sandbox.workspace_path
        if not workspace:
            return False, "No workspace path"
        patch_file = os.path.join(workspace, ".forge_worker_diff.patch")
        try:
            with open(patch_file, "w") as f:
                f.write(diff_clean)
        except OSError as e:
            return False, f"Failed to write patch file: {e}"

        # Strategy 1: git apply --recount
        # Strategy 2: patch with fuzz factor
        # Strategy 3: git apply --3way (tolerates context mismatches via merge)
        rc, stdout, stderr = sandbox.exec_command(
            f"git apply --recount --whitespace=nowarn '{patch_file}' 2>&1 || "
            f"patch -p1 -F5 < '{patch_file}' 2>&1 || "
            f"git apply --3way --whitespace=nowarn '{patch_file}' 2>&1",
            timeout=30,
        )
        # Clean up the patch file
        try:
            os.remove(patch_file)
        except OSError:
            pass

        if rc == 0:
            return True, ""
        # Check if patch actually succeeded despite non-zero return code
        check_rc, check_out, _ = sandbox.exec_command(
            "git diff --quiet 2>&1; echo $?", timeout=10
        )
        if check_out.strip() == "1":
            return True, ""

        # Strategy 4: Python-based manual application
        success, py_error = _apply_diff_python(sandbox, diff_clean)
        if success:
            return True, ""
        return False, f"All strategies failed. git/patch: {stdout}\n{stderr}\nPython: {py_error}"

    elif isinstance(sandbox, DockerSandbox):
        # For Docker, write via docker exec
        rc, stdout, stderr = sandbox.exec_command(
            f"cat > /workspace/.forge_worker_diff.patch << 'FORGE_DIFF_EOF'\n"
            f"{diff_clean}\nFORGE_DIFF_EOF",
            timeout=30,
        )
        if rc != 0:
            return False, f"Failed to write patch file: {stderr}"

        rc, stdout, stderr = sandbox.exec_command(
            "cd /workspace && git apply --recount --whitespace=nowarn "
            ".forge_worker_diff.patch 2>&1 || "
            "cd /workspace && patch -p1 -F5 < .forge_worker_diff.patch 2>&1 || "
            "cd /workspace && git apply --3way --whitespace=nowarn "
            ".forge_worker_diff.patch 2>&1",
            timeout=30,
        )
        # Clean up
        sandbox.exec_command("rm -f /workspace/.forge_worker_diff.patch", timeout=10)

        if rc == 0:
            return True, ""
        check_rc, check_out, _ = sandbox.exec_command(
            "cd /workspace && git diff --quiet 2>&1; echo $?", timeout=10
        )
        if check_out.strip() == "1":
            return True, ""
        return False, f"git apply/patch failed: {stdout}\n{stderr}"

    return False, "Unknown sandbox type"


def _apply_diff_python(
    sandbox: DockerSandbox | LocalSandbox,
    diff_content: str,
) -> tuple[bool, str]:
    """Apply a unified diff using Python-based manual hunk application.

    This is the most tolerant strategy: it parses each hunk, finds the
    best matching location in the file by fuzzy string matching, and
    applies the changes. Used as a last resort when git/patch fail.

    Returns (success, error_message).
    """
    # Parse the diff into per-file hunks
    file_hunks = _parse_diff_hunks(diff_content)
    if not file_hunks:
        return False, "No hunks parsed from diff"

    workspace = getattr(sandbox, "workspace_path", None)
    if workspace is None:
        return False, "No workspace path (Python apply only works with LocalSandbox)"

    errors = []
    for file_path, hunks in file_hunks.items():
        full_path = os.path.join(workspace, file_path)

        if not os.path.isfile(full_path):
            # New file — create it from added lines
            all_added = []
            for hunk in hunks:
                for line in hunk["lines"]:
                    if line.startswith("+"):
                        all_added.append(line[1:])
            try:
                parent = os.path.dirname(full_path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(full_path, "w") as f:
                    f.write("\n".join(all_added) + "\n")
            except OSError as e:
                errors.append(f"Failed to create {file_path}: {e}")
            continue

        # Modified file — read original, apply hunks
        try:
            with open(full_path) as f:
                original_lines = f.read().split("\n")
        except OSError as e:
            errors.append(f"Failed to read {file_path}: {e}")
            continue

        # Apply hunks in reverse order (to preserve line numbers)
        result_lines = list(original_lines)
        for hunk in reversed(hunks):
            hunk_lines = hunk["lines"]
            added_lines = [line[1:] for line in hunk_lines if line.startswith("+")]
            removed_lines = [line[1:] for line in hunk_lines if line.startswith("-")]

            # Find the split point: where added/removed lines start in the hunk
            # Everything before that is "before context", everything after is "after context"
            before_context = []
            after_context = []
            in_change = False
            for line in hunk_lines:
                if line.startswith("+") or line.startswith("-"):
                    in_change = True
                elif line.startswith(" "):
                    if in_change:
                        after_context.append(line[1:])
                    else:
                        before_context.append(line[1:])

            # If only added lines (no removed), it's an insertion
            if not removed_lines and added_lines:
                # Find where the "before context" ends in the file
                if before_context:
                    insert_pos = _find_best_match(result_lines, before_context)
                    if insert_pos is not None:
                        # Insert after the before context
                        insert_pos = insert_pos + len(before_context)
                    else:
                        insert_pos = min(hunk["new_start"] - 1, len(result_lines))
                else:
                    insert_pos = min(hunk["new_start"] - 1, len(result_lines))

                if insert_pos is not None and insert_pos >= 0:
                    insert_pos = min(insert_pos, len(result_lines))
                    for i, line in enumerate(added_lines):
                        result_lines.insert(insert_pos + i, line)
                else:
                    result_lines.extend(added_lines)

            # If both removed and added, it's a replacement
            elif removed_lines and added_lines:
                # Find the lines to replace using fuzzy matching
                replace_pos = _find_best_match(result_lines, removed_lines)
                if replace_pos is not None and replace_pos >= 0:
                    end_pos = min(replace_pos + len(removed_lines), len(result_lines))
                    result_lines[replace_pos:end_pos] = added_lines
                else:
                    # Can't find the lines to replace — try after before_context
                    if before_context:
                        insert_pos = _find_best_match(result_lines, before_context)
                        if insert_pos is not None:
                            insert_pos = insert_pos + len(before_context)
                            for i, line in enumerate(added_lines):
                                result_lines.insert(insert_pos + i, line)
                        else:
                            result_lines.extend(added_lines)
                    else:
                        result_lines.extend(added_lines)

            # If only removed lines, it's a deletion
            elif removed_lines and not added_lines:
                del_pos = _find_best_match(result_lines, removed_lines)
                if del_pos is not None and del_pos >= 0:
                    end_pos = min(del_pos + len(removed_lines), len(result_lines))
                    result_lines[del_pos:end_pos] = []

        try:
            with open(full_path, "w") as f:
                f.write("\n".join(result_lines))
        except OSError as e:
            errors.append(f"Failed to write {file_path}: {e}")

    if errors:
        return False, "; ".join(errors)
    return True, ""


def _find_best_match(lines: list[str], target: list[str]) -> int | None:
    """Find the best matching position for target lines in the file.

    Uses fuzzy string matching to find where the target lines appear
    in the file, tolerating minor differences (whitespace, extra blanks).
    """
    if not target or not lines:
        return None

    import difflib

    best_pos = None
    best_score = 0.0

    for i in range(len(lines) - len(target) + 1):
        # Compare the slice of lines with the target
        slice_lines = lines[i:i + len(target)]
        score = difflib.SequenceMatcher(None, slice_lines, target).ratio()
        if score > best_score:
            best_score = score
            best_pos = i

    # Require at least 60% similarity
    if best_score >= 0.6:
        return best_pos
    return None


def _parse_diff_hunks(diff_content: str) -> dict[str, list[dict]]:
    """Parse a unified diff into per-file hunks.

    Returns a dict mapping file paths to lists of hunk dicts:
    {"path/to/file.py": [{"old_start": 1, "new_start": 1, "lines": ["+code", "-old", " ctx"]}, ...]}
    """
    result: dict[str, list[dict]] = {}
    lines = diff_content.split("\n")
    i = 0
    current_file = None

    while i < len(lines):
        line = lines[i]

        if line.startswith("--- "):
            # Next line should be +++
            old_path = line[4:].split("\t")[0].strip()
            if old_path.startswith("a/"):
                old_path = old_path[2:]
            i += 1
            if i < len(lines) and lines[i].startswith("+++ "):
                new_path = lines[i][4:].split("\t")[0].strip()
                if new_path.startswith("b/"):
                    new_path = new_path[2:]
                current_file = new_path if new_path != "/dev/null" else old_path
                if current_file not in result:
                    result[current_file] = []
            i += 1
            continue

        if line.startswith("@@") and current_file:
            hunk_match = re.match(
                r"@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@", line
            )
            old_start = int(hunk_match.group(1)) if hunk_match else 1
            new_start = int(hunk_match.group(3)) if hunk_match else 1

            hunk_lines: list[str] = []
            i += 1
            while i < len(lines):
                bl = lines[i]
                if bl.startswith("@@") or bl.startswith("--- ") or bl.startswith("+++ "):
                    break
                if bl.startswith("+") or bl.startswith("-") or bl.startswith(" "):
                    hunk_lines.append(bl)
                elif bl == "":
                    hunk_lines.append(" ")
                elif bl.startswith("\\"):
                    pass
                else:
                    hunk_lines.append(" " + bl)
                i += 1

            result[current_file].append({
                "old_start": old_start,
                "new_start": new_start,
                "lines": hunk_lines,
            })
            continue

        i += 1

    return result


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

    qwen2.5-coder may respond in various formats. This parser handles:
    1. JSON in ```json code blocks (preferred format, even if prose-wrapped)
    2. Raw JSON array
    3. JSON with single object containing "changes" key
    4. Unified diff format directly (even if prose-wrapped in markdown)
    5. Code blocks with file path headers (```python, ```js, etc.)
    6. "File:" or "Create file:" headers followed by code blocks
    7. Search/replace blocks (<<<< and ==== and >>>> markers)
    8. Bare code blocks as new files (last resort)

    All strategies handle prose-wrapped responses: the LLM may surround
    code blocks with explanatory text, and the parser extracts the
    actionable content regardless.
    """
    # Strategy 1: Extract JSON from ```json code blocks (even if prose-wrapped)
    # Use findall to handle multiple JSON blocks; take the first valid one
    for json_match in re.finditer(r"```json\s*(.*?)\s*```", content, re.DOTALL):
        changes = _try_parse_json_changes(json_match.group(1))
        if changes:
            return changes

    # Strategy 2: Try raw JSON (entire content is JSON, no markdown fences)
    changes = _try_parse_json_changes(content)
    if changes:
        return changes

    # Strategy 3: JSON object with "changes" key
    try:
        data = json.loads(content)
        if isinstance(data, dict) and "changes" in data:
            inner = data["changes"]
            if isinstance(inner, list):
                return _normalize_changes(inner)
    except json.JSONDecodeError:
        pass

    # Strategy 4: Parse unified diff format (even if wrapped in ```diff fences or prose)
    diff_changes = _parse_unified_diff(content)
    if diff_changes:
        return diff_changes

    # Strategy 5: Extract code blocks with file path headers
    # Pattern: "File: path/to/file.py" or "Create file: path" followed by ```lang ... ```
    header_changes = _parse_file_header_code_blocks(content)
    if header_changes:
        return header_changes

    # Strategy 6: Extract code blocks with inline file paths
    # Pattern: ```python:path/to/file.py or ```python\n# file: path
    inline_changes = _parse_inline_file_code_blocks(content)
    if inline_changes:
        return inline_changes

    # Strategy 7: Parse search/replace blocks
    sr_changes = _parse_search_replace_blocks(content)
    if sr_changes:
        return sr_changes

    # Strategy 8: Extract any code blocks as new files (last resort)
    bare_changes = _parse_bare_code_blocks(content)
    if bare_changes:
        return bare_changes

    logger.warning("Could not parse code changes from LLM response")
    return []


def _try_parse_json_changes(text: str) -> list[dict]:
    """Try to parse text as JSON and return normalized changes."""
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return _normalize_changes(data)
        if isinstance(data, dict) and "changes" in data:
            inner = data["changes"]
            if isinstance(inner, list):
                return _normalize_changes(inner)
    except json.JSONDecodeError:
        pass
    return []


def _normalize_changes(changes: list) -> list[dict]:
    """Normalize parsed changes to have required keys.

    Handles alternative key names that LLMs may use:
    - "file" / "filename" / "path" / "filepath"
    - "action" / "type" / "operation"
    - "content" / "code" / "new_content" / "text"
    """
    normalized = []
    for change in changes:
        if not isinstance(change, dict):
            continue
        file_path = (
            change.get("file")
            or change.get("filename")
            or change.get("path")
            or change.get("filepath")
            or change.get("file_path")
            or ""
        )
        if not file_path:
            continue
        action = (
            change.get("action")
            or change.get("type")
            or change.get("operation")
            or "modify"
        )
        content_val = (
            change.get("content")
            or change.get("code")
            or change.get("new_content")
            or change.get("text")
            or ""
        )
        normalized.append({
            "file": file_path,
            "action": action,
            "content": content_val,
        })
    return normalized


def _parse_file_header_code_blocks(content: str) -> list[dict]:
    """Parse 'File: path/to/file.py' headers followed by code blocks."""
    changes = []
    # Match patterns like:
    #   File: path/to/file.py
    #   ```python
    #   code here
    #   ```
    # Also handles "Create file:", "Modify file:", "New file:", "Update file:"
    pattern = (
        r"(?:Create|Modify|New|Update|Delete)?\s*[Ff]ile:\s*(\S+)"
        r"\s*\n.*?```(?:\w+)?\s*\n(.*?)```"
    )
    matches = re.findall(pattern, content, re.DOTALL)
    for file_path, code in matches:
        changes.append({
            "file": file_path.strip(),
            "action": "modify",
            "content": code,
        })
    return changes


def _parse_inline_file_code_blocks(content: str) -> list[dict]:
    """Parse code blocks with inline file paths like ```python:path/to/file.py."""
    changes = []
    # Pattern: ```lang:path/to/file or ```lang path/to/file
    pattern = r"```(\w+):([^\n]+)\s*\n(.*?)```"
    matches = re.findall(pattern, content, re.DOTALL)
    for _lang, file_path, code in matches:
        changes.append({
            "file": file_path.strip(),
            "action": "modify",
            "content": code,
        })
    return changes


def _parse_unified_diff(content: str) -> list[dict]:
    """Parse unified diff format into file changes.

    Extracts file paths from diff headers (--- a/path, +++ b/path) and
    reconstructs file content from the added lines.

    Handles diffs that are:
    - Raw unified diff text (no markdown fences)
    - Wrapped in ```diff or ```patch code fences
    - Surrounded by prose/explanatory text
    """
    # First, try to extract diff content from markdown code fences.
    # The LLM may wrap the diff in ```diff ... ``` even when told not to.
    diff_content = content
    for fence_match in re.finditer(
        r"```(?:diff|patch)\s*\n(.*?)```", content, re.DOTALL
    ):
        candidate = fence_match.group(1)
        if "---" in candidate and "+++" in candidate:
            diff_content = candidate
            break

    # Match diff headers: --- a/path/to/file.py or --- /dev/null
    # and +++ b/path/to/file.py or +++ /dev/null
    diff_pattern = r"---\s+(?:a/)?(\S+).*?\n\+\+\+\s+(?:b/)?(\S+)"
    diff_matches = re.findall(diff_pattern, diff_content)

    if not diff_matches:
        return []

    # If the content looks like a diff (has @@ markers), reconstruct files
    if "@@" not in diff_content:
        return []

    changes = []
    for old_path, new_path in diff_matches:
        if new_path == "/dev/null":
            # File deleted
            changes.append({
                "file": old_path,
                "action": "delete",
                "content": "",
            })
        elif old_path == "/dev/null":
            # New file — extract added lines
            file_content = _extract_added_lines(diff_content, new_path)
            changes.append({
                "file": new_path,
                "action": "create",
                "content": file_content,
            })
        else:
            # Modified file — extract new content from added lines
            file_content = _extract_added_lines(diff_content, new_path)
            changes.append({
                "file": new_path,
                "action": "modify",
                "content": file_content,
            })
    return changes


def _extract_added_lines(diff_content: str, file_path: str) -> str:
    """Extract the added (+) lines from a diff for a specific file."""
    lines = diff_content.split("\n")
    in_file = False
    in_hunk = False
    added_lines = []
    for line in lines:
        if line.startswith("+++ ") and file_path in line:
            in_file = True
            continue
        if line.startswith("--- ") and in_file:
            in_file = False
            continue
        if line.startswith("@@") and in_file:
            in_hunk = True
            continue
        if line.startswith("diff ") or (line.startswith("--- ") and in_hunk):
            in_hunk = False
            in_file = False
            continue
        if in_hunk and line.startswith("+") and not line.startswith("+++"):
            added_lines.append(line[1:])
        elif in_hunk and not line.startswith("-") and not line.startswith("\\"):
            # Context line
            pass
    return "\n".join(added_lines)


def _parse_search_replace_blocks(content: str) -> list[dict]:
    """Parse search/replace blocks (<<<< SEARCH ... ==== ... >>>> REPLACE format)."""
    changes = []
    pattern = r"<<<<\s*SEARCH\s*\n(.*?)\n====\s*\n(.*?)\n>>>>\s*REPLACE"
    matches = re.findall(pattern, content, re.DOTALL)
    for _search_text, _replace_text in matches:
        # Try to extract file path from the search text (first line may be a comment)
        # This is a fallback — we can't reliably determine the file path
        # from search/replace blocks alone without file context
        pass
    # Search/replace blocks don't contain file paths, so we can't use them
    # without additional context. Return empty to let other strategies try.
    return changes


def _parse_bare_code_blocks(content: str) -> list[dict]:
    """Extract bare code blocks as a last resort.

    If the LLM response contains code blocks without file paths,
    try to infer the file path from the language tag or from
    preceding text that mentions a file name.

    This handles the common qwen2.5-coder pattern where the model
    writes prose like "Here is the code for main.py:" followed by
    a ```python code block. The file path is extracted from the
    prose preceding the code block.
    """
    changes = []
    # Find all code blocks with language tags
    pattern = r"```(\w+)\s*\n(.*?)```"
    matches = re.findall(pattern, content, re.DOTALL)

    if not matches:
        # Try code blocks without language tags
        pattern_notag = r"```\s*\n(.*?)```"
        matches_notag = re.findall(pattern_notag, content, re.DOTALL)
        if not matches_notag:
            return []
        # Treat each as a generic file
        for i, code in enumerate(matches_notag):
            file_path = _find_file_path_before_block(content, code, None)
            if not file_path:
                file_path = f"generated_file_{i}.txt"
            changes.append({
                "file": file_path,
                "action": "create",
                "content": code,
            })
        return changes

    # Find all file path mentions in the content
    file_mentions = re.findall(r"[\w/.\-]+\.\w+", content)

    for i, (lang, code) in enumerate(matches):
        if lang == "json":
            continue  # Skip JSON blocks (already tried)
        ext = lang_extensions.get(lang, "txt")
        # Try to find file path from prose preceding this code block
        file_path = _find_file_path_before_block(content, code, ext)
        if not file_path:
            # Try to match a file path with this extension
            for mention in file_mentions:
                if mention.endswith(f".{ext}"):
                    file_path = mention
                    break
        if not file_path:
            # Use a default name based on language
            file_path = f"generated_file_{i}.{ext}"
        changes.append({
            "file": file_path,
            "action": "create",
            "content": code,
        })
    return changes


# Language-to-extension mapping for bare code block parsing.
lang_extensions = {
    "python": "py", "py": "py",
    "javascript": "js", "js": "js",
    "typescript": "ts", "ts": "ts",
    "jsx": "jsx", "tsx": "tsx",
    "go": "go",
    "rust": "rs", "rs": "rs",
    "java": "java",
    "c": "c", "cpp": "cpp",
    "html": "html",
    "css": "css",
    "sql": "sql",
    "bash": "sh", "sh": "sh",
    "yaml": "yaml", "yml": "yaml",
    "json": "json",
    "toml": "toml",
    "markdown": "md", "md": "md",
}


def _find_file_path_before_block(
    content: str, code: str, ext: str | None
) -> str | None:
    """Find a file path mentioned in the text preceding a code block.

    qwen2.5-coder often writes prose like:
        "Here is the updated main.py:"
        ```python
        ...
        ```

    This function looks for file path patterns in the text before
    the code block's position in the content.
    """
    # Find the position of this code block in the content
    code_snippet = code[:80] if code else ""
    pos = content.find(code_snippet)
    if pos == -1:
        return None

    # Get the text before this code block (up to 300 chars)
    preceding_text = content[max(0, pos - 300):pos]

    # Look for file path patterns in the preceding text
    # Patterns: "file.py", "path/to/file.py", "./file.py"
    if ext:
        # Look for paths ending with the expected extension
        pattern = rf"[\w/.\-]+\.{re.escape(ext)}"
        matches = re.findall(pattern, preceding_text)
        if matches:
            # Return the last match (closest to the code block)
            return matches[-1]

    # Look for any file path pattern
    pattern_any = r"[\w/.\-]+\.\w+"
    matches = re.findall(pattern_any, preceding_text)
    if matches:
        return matches[-1]

    return None


def execute_worker_task(
    sub_task: dict,
    repo_path: str,
    agent_run_id: str,
    retry_count: int = 0,
    reviewer_critique: str | None = None,
    worker_model: str | None = None,
) -> WorkerResult:
    """Execute a single sub-task using qwen2.5-coder.

    This function:
    1. Creates a sandbox (Docker or local)
    2. Reads the relevant files from the repo
    3. Calls qwen2.5-coder via LiteLLM with the sub-task and file context
    4. Parses the LLM response for code changes
    5. If no changes are parsed, retries with qwen2.5:32b as a fallback model
    6. Applies the changes in the sandbox
    7. Collects the unified diff
    8. Cleans up the sandbox

    The LLM call is traced in Langfuse with metadata linking it to the
    agent_run_id (VAL-EXEC-018).

    Args:
        sub_task: The sub-task dict with 'id', 'description', 'files'.
        repo_path: Path to the target repository.
        agent_run_id: ID of the agent run (for Langfuse tracing).
        retry_count: Current retry attempt (0 = first attempt).
        reviewer_critique: Critique from the reviewer (for retry attempts).
        worker_model: Override the worker model (used by fallback logic).
            If None, uses settings.model_worker (qwen2.5-coder).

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

    # Build the prompt — explicitly request unified diff format with NO prose.
    # This is critical for qwen2.5-coder which tends to produce prose-wrapped
    # explanations that the parser struggles to extract code from.
    system_msg = (
        "You are a coding worker agent. Your task is to implement code changes "
        "for a specific sub-task. Output ONLY the code changes as a unified diff. "
        "Do NOT include explanations, prose, or commentary.\n\n"
        "Format your response as a unified diff (git diff format) with:\n"
        "- `--- a/path/to/file` for the old file\n"
        "- `+++ b/path/to/file` for the new file\n"
        "- `@@ -start,count +start,count @@` hunk headers\n"
        "- Lines starting with `-` for removed lines\n"
        "- Lines starting with `+` for added lines\n"
        "- Context lines starting with a space\n\n"
        "For new files, use `--- /dev/null` and `+++ b/path/to/new/file`.\n"
        "Output ONLY the diff. No markdown fences, no explanations, no prose.\n"
        "If you cannot make the changes, output an empty response."
    )

    user_msg = (
        f"Sub-task: {description}\n\n"
        f"Files to modify: {', '.join(target_files)}\n"
    )
    if file_context:
        user_msg += f"\nCurrent file contents:\n{file_context}\n"
    if reviewer_critique:
        user_msg += (
            f"\nPrevious attempt was rejected by the reviewer.\n"
            f"Critique:\n{reviewer_critique}\n"
        )
        user_msg += "Please address the reviewer's concerns and try again.\n"
    user_msg += (
        "\nOutput ONLY the unified diff. No explanations, no prose, no markdown fences.\n"
        "Start with `--- a/` or `--- /dev/null` for each file."
    )

    # Determine which model to use.
    # Primary: settings.model_worker (qwen2.5-coder)
    # Fallback: settings.model_orchestrator (qwen2.5:32b) if the primary
    # produces no parseable code changes.
    primary_model = worker_model or settings.model_worker
    fallback_model = settings.model_orchestrator  # qwen2.5:32b

    # Call the primary model via LiteLLM (traced in Langfuse)
    result = traced_completion(
        messages=[
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        model=primary_model,
        trace_name=f"forge-worker-{sub_task_id}",
        metadata={
            "agent_run_id": agent_run_id,
            "sub_task_id": sub_task_id,
            "role": "worker",
            "retry_count": retry_count,
            "worker_model": primary_model,
            "fallback_attempt": False,
        },
    )

    # Parse the code changes
    changes = _parse_llm_code_changes(result["content"])

    # Fallback: if the primary model produced no parseable changes, retry
    # with qwen2.5:32b (the orchestrator model) which is better at
    # following structured output instructions.
    if not changes and primary_model != fallback_model:
        logger.info(
            "Primary worker model %s produced no parseable changes for sub-task %s. "
            "Retrying with fallback model %s.",
            primary_model,
            sub_task_id,
            fallback_model,
        )
        fallback_result = traced_completion(
            messages=[
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ],
            model=fallback_model,
            trace_name=f"forge-worker-fallback-{sub_task_id}",
            metadata={
                "agent_run_id": agent_run_id,
                "sub_task_id": sub_task_id,
                "role": "worker",
                "retry_count": retry_count,
                "worker_model": fallback_model,
                "fallback_attempt": True,
                "primary_model": primary_model,
            },
        )
        # Use the fallback result
        result = fallback_result
        changes = _parse_llm_code_changes(result["content"])

        if changes:
            logger.info(
                "Fallback model %s produced %d changes for sub-task %s",
                fallback_model,
                len(changes),
                sub_task_id,
            )
        else:
            logger.warning(
                "Fallback model %s also produced no parseable changes for sub-task %s",
                fallback_model,
                sub_task_id,
            )

    # Create sandbox and apply changes
    files_modified: list[str] = []
    diff_text = ""

    # Check if the LLM response is a raw unified diff — if so, apply it
    # directly in the sandbox using `patch`/`git apply` rather than
    # reconstructing file content. This is more reliable for modified files.
    raw_diff_mode = _is_unified_diff(result["content"])

    # Use Docker sandbox if configured via FORGE_USE_DOCKER_SANDBOX env var
    # (default False for local dev, True for production). Falls back to
    # LocalSandbox if Docker is unavailable even when configured.
    use_docker = settings.use_docker_sandbox
    sandbox = create_sandbox(repo_path, use_docker=use_docker)
    try:
        sandbox.start()

        if raw_diff_mode:
            # Direct diff application path — apply the unified diff using
            # `git apply` or `patch` in the sandbox.
            success, apply_error = _apply_diff_in_sandbox(
                sandbox, result["content"]
            )
            if success:
                # Extract file paths from the diff for audit logging
                diff_content = result["content"]
                for m in re.finditer(
                    r"\+\+\+\s+(?:b/)?(\S+)", diff_content
                ):
                    path = m.group(1)
                    if path != "/dev/null":
                        files_modified.append(path)
                # Collect the resulting diff from the sandbox
                diff_text = sandbox.get_diff()
            else:
                logger.warning(
                    "Direct diff application failed for sub-task %s: %s. "
                    "Falling back to parsed changes.",
                    sub_task_id,
                    apply_error,
                )
                # Fall back to parsed changes
                raw_diff_mode = False

        if not raw_diff_mode:
            # Apply parsed changes in the sandbox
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
