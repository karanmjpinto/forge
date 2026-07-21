"""Simple in-memory item store (baseline for the feature-addition benchmark).

Task 2 asks the agent to add a ``search_items`` function that filters
items by a case-insensitive substring match on the name. The baseline
below intentionally contains only ``add_item`` and ``get_item`` so the
pre-baked diff (and a real agent run) has a feature to add.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Item:
    id: int
    name: str
    quantity: int


@dataclass
class ItemStore:
    _items: dict[int, Item] = field(default_factory=dict)
    _next_id: int = 1

    def add_item(self, name: str, quantity: int) -> Item:
        item = Item(id=self._next_id, name=name, quantity=quantity)
        self._items[item.id] = item
        self._next_id += 1
        return item

    def get_item(self, item_id: int) -> Optional[Item]:
        return self._items.get(item_id)

    def list_all(self) -> list[Item]:
        """Return all items in the store (ordered by id)."""
        return [self._items[k] for k in sorted(self._items)]
