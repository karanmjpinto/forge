"""Huly API client — one-way push only (Forge -> Huly).

This client implements the push side of the one-way mirror. It sends
Feature Nodes as epics and Work Orders as tasks to the Huly platform via
its JSON-RPC over HTTP API. It NEVER reads back from Huly into Forge.

Huly (EPL-2.0) exposes a JSON-RPC style API. The self-hosted instance runs
on port 8087. The relevant operations for the mirror are:
- ``tracker.createSpace`` (if needed, but typically a project space exists)
- ``tracker.createIssue`` — creates an issue (epic or task) in a Huly project

Since Huly is disabled on this host (RAM fallback), this client is exercised
via unit tests with mocked HTTP responses. On hosts where Huly IS running
(``FORGE_HULY_ENABLED=true``), the client makes real HTTP calls.

The client is designed to fail gracefully: any exception is caught by the
caller (``mirror.py``) and logged, never blocking the Forge approval.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

import httpx

logger = logging.getLogger(__name__)

# Huly JSON-RPC method names (self-hosted Huly uses JSON-RPC over HTTP/WS).
_METHOD_CREATE_EPIC = "createIssue"
_METHOD_CREATE_TASK = "createIssue"


class HulyPushError(Exception):
    """Raised when a push to Huly fails (network, auth, or API error)."""


class HulyClient:
    """Thin HTTP client for pushing entities to Huly (one-way mirror).

    Only push operations are exposed. There are no read-back methods — this
    enforces the one-way mirror principle at the API surface
    (VAL-BLUEPRINT-008, VAL-CROSS-030).
    """

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        workspace: str = "forge",
        timeout: float = 10.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._workspace = workspace
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON-RPC request to Huly and return the result.

        Raises ``HulyPushError`` on any network or API failure.
        """
        payload = {"method": method, "params": params, "jsonrpc": "2.0", "id": 1}
        try:
            resp = httpx.post(
                f"{self._base_url}/rpc",
                json=payload,
                headers=self._headers(),
                timeout=self._timeout,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise HulyPushError(f"Huly RPC '{method}' failed: {exc}") from exc

        data = resp.json()
        if "error" in data and data["error"] is not None:
            err = data["error"]
            raise HulyPushError(
                f"Huly RPC '{method}' returned error: {err.get('message', err)}"
            )
        return data.get("result", {})

    # ------------------------------------------------------------------
    # Push operations (one-way: Forge -> Huly). No read-back methods.
    # ------------------------------------------------------------------

    def push_epic(
        self,
        *,
        forge_entity_id: UUID,
        title: str,
        description: str,
        requirement_id: UUID,
    ) -> str:
        """Push a Feature Node to Huly as an epic.

        Returns the Huly epic ID on success. Raises ``HulyPushError`` on
        failure — the caller must catch and log without blocking approval.
        """
        params = {
            "workspace": self._workspace,
            "kind": "epic",
            "title": title,
            "description": description,
            "externalId": str(forge_entity_id),
            "metadata": {
                "forge_entity_type": "feature_node",
                "forge_entity_id": str(forge_entity_id),
                "forge_requirement_id": str(requirement_id),
            },
        }
        result = self._rpc(_METHOD_CREATE_EPIC, params)
        huly_id = result.get("id") or result.get("_id") or ""
        if not huly_id:
            raise HulyPushError("Huly push_epic returned no ID")
        return str(huly_id)

    def push_task(
        self,
        *,
        forge_entity_id: UUID,
        title: str,
        description: str,
        parent_epic_huly_id: str,
        feature_node_id: UUID,
    ) -> str:
        """Push a Work Order to Huly as a task under an epic.

        Returns the Huly task ID on success. Raises ``HulyPushError`` on
        failure.
        """
        params = {
            "workspace": self._workspace,
            "kind": "task",
            "title": title,
            "description": description,
            "parent": parent_epic_huly_id,
            "externalId": str(forge_entity_id),
            "metadata": {
                "forge_entity_type": "work_order",
                "forge_entity_id": str(forge_entity_id),
                "forge_feature_node_id": str(feature_node_id),
            },
        }
        result = self._rpc(_METHOD_CREATE_TASK, params)
        huly_id = result.get("id") or result.get("_id") or ""
        if not huly_id:
            raise HulyPushError("Huly push_task returned no ID")
        return str(huly_id)
