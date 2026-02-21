"""
CSRE Decision Support System — Model Registry
===============================================

Auto-discovers and manages model plugins.  Models register themselves
on import;  the scenario engine queries the registry to compose runs.

Usage
-----
    from csre.dss.registry import registry

    # List all available models
    registry.list_models()

    # Get a specific model
    model = registry.get("bistable_rd")

    # Get all models for a layer
    models = registry.get_by_layer(AquiferLayer.PERCOLATION)
"""

from __future__ import annotations

from typing import Optional

from .base import BaseModel, ModelFamily, ModelScope, AquiferLayer


class ModelRegistry:
    """Central registry of all DSS model plugins."""

    def __init__(self):
        self._models: dict[str, BaseModel] = {}

    def register(self, model: BaseModel) -> None:
        """Register a model instance."""
        if model.name in self._models:
            raise ValueError(f"Model '{model.name}' already registered")
        self._models[model.name] = model

    def get(self, name: str) -> BaseModel:
        """Retrieve a model by name."""
        if name not in self._models:
            available = ", ".join(self._models.keys()) or "(none)"
            raise KeyError(f"Model '{name}' not found. Available: {available}")
        return self._models[name]

    def list_models(self) -> list[dict]:
        """List all registered models with metadata."""
        return [m.to_dict() for m in self._models.values()]

    def get_by_family(self, family: ModelFamily) -> list[BaseModel]:
        """Get all models belonging to a given analytical family."""
        return [m for m in self._models.values() if m.family == family]

    def get_by_scope(self, scope: ModelScope) -> list[BaseModel]:
        """Get all models with a given spatial scope."""
        return [m for m in self._models.values() if m.scope == scope]

    def get_by_layer(self, layer: AquiferLayer) -> list[BaseModel]:
        """Get all models targeting a given Aquifer layer."""
        return [m for m in self._models.values() if m.layer == layer]

    @property
    def names(self) -> list[str]:
        return list(self._models.keys())

    def __contains__(self, name: str) -> bool:
        return name in self._models

    def __len__(self) -> int:
        return len(self._models)

    def __repr__(self) -> str:
        return f"ModelRegistry({len(self)} models: {self.names})"


# Singleton instance — models register here on import
registry = ModelRegistry()
