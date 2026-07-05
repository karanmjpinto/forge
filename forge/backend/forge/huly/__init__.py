"""Huly one-way mirror sync package.

Forge Postgres is the canonical source of truth. Approved Feature Nodes (and
later Work Orders) are pushed FROM Forge TO Huly as epics/tasks. No writes
ever flow back from Huly to Forge (VAL-BLUEPRINT-008, VAL-CROSS-028).

When Huly is unavailable (``FORGE_HULY_ENABLED=false`` — the default on this
host due to RAM constraints), the fallback ``task_tracking`` table in Forge
Postgres is used instead (VAL-BLUEPRINT-019, VAL-CROSS-032).

Huly sync failures are logged but never block approval or roll back the
Forge transaction (VAL-BLUEPRINT-018).
"""

from __future__ import annotations

from forge.huly.mirror import sync_feature_node

__all__ = ["sync_feature_node"]
