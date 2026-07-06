"""Huly one-way mirror sync package.

Forge Postgres is the canonical source of truth. Approved Feature Nodes are
pushed FROM Forge TO Huly as epics, and Work Orders are pushed as tasks
linked to the parent Feature Node's epic. No writes ever flow back from
Huly to Forge (VAL-BLUEPRINT-008, VAL-WORKORDER-008, VAL-CROSS-028,
VAL-CROSS-029, VAL-CROSS-030).

When Huly is unavailable (``FORGE_HULY_ENABLED=false`` — the default on this
host due to RAM constraints), the fallback ``task_tracking`` table in Forge
Postgres is used instead (VAL-BLUEPRINT-019, VAL-WORKORDER-018,
VAL-CROSS-032).

Huly sync failures are logged but never block approval/creation or roll
back the Forge transaction (VAL-BLUEPRINT-018, VAL-WORKORDER-018).
"""

from __future__ import annotations

from forge.huly.mirror import sync_feature_node, sync_work_order

__all__ = ["sync_feature_node", "sync_work_order"]
