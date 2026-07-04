"""Declarative base for all Forge ORM models."""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for the Forge knowledge-graph models."""
