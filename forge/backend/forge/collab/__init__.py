"""Real-time collaboration (M7 — Multiplayer UI Polish).

Components:
- ``server`` — y-websocket-compatible WebSocket server (port 3103) built
  on `ypy-websocket <https://github.com/y-crdt/ypy-websocket>`_. Speaks
  the standard y-websocket sync protocol so the JavaScript ``y-websocket``
  client can connect directly. Awareness updates carry live cursor and
  presence state between connected editors.
- ``persistence`` — Postgres-backed Yjs document persistence. The full
  Yjs update binary is stored in the ``yjs_documents`` table so document
  state survives server restart (VAL-COLLAB-012).
- ``comments`` (in :mod:`forge.api.comments`) — REST API for threaded
  comments on any node type (Requirement, FeatureNode, WorkOrder) with
  threaded replies (VAL-COLLAB-005/006/011).
"""

from __future__ import annotations
