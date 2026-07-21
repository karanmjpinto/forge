"""Tests for the baseline ItemStore (feature-addition benchmark).

These tests cover the pre-existing functionality. The benchmark's
pre-baked diff (and a real agent run) adds a ``search_items`` function
plus a test for it. A correct feature addition must NOT regress these
existing tests (VAL-BENCH-014).
"""

from __future__ import annotations

from items import ItemStore


def test_add_item_returns_item_with_id():
    store = ItemStore()
    item = store.add_item("Widget", 10)
    assert item.id == 1
    assert item.name == "Widget"
    assert item.quantity == 10


def test_add_item_increments_id():
    store = ItemStore()
    store.add_item("Widget", 10)
    second = store.add_item("Gadget", 5)
    assert second.id == 2


def test_get_item_returns_existing():
    store = ItemStore()
    added = store.add_item("Widget", 10)
    fetched = store.get_item(added.id)
    assert fetched is not None
    assert fetched.name == "Widget"


def test_get_item_returns_none_for_missing():
    store = ItemStore()
    assert store.get_item(999) is None


def test_list_all_returns_all_items():
    store = ItemStore()
    store.add_item("Widget", 10)
    store.add_item("Gadget", 5)
    all_items = store.list_all()
    assert len(all_items) == 2
    assert all_items[0].name == "Widget"
    assert all_items[1].name == "Gadget"
