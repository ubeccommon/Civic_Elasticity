"""
CSRE Decision Support System
=============================

A modular forecasting and scenario analysis system for civic society
resilience, built on the Aquifer Model's temporal stratification.

Core: Bistable reaction-diffusion equation on the Kreis spatial graph.
Modules: Zener viscoelastic, SIR compartmental, economics elasticity.

Quick Start
-----------
    from csre.dss import engine, registry, models
    from csre.dss.spatial.graph import build_synthetic_graph
    from csre.dss.base import Scenario, SystemState, KreisState

    # 1. Build spatial graph
    graph = build_synthetic_graph(n=50)

    # 2. Get the core model
    rd = registry.get("bistable_rd")
    rd.graph = graph

    # 3. Create initial state
    state = ...  # from CSRE database

    # 4. Define scenarios and run
    baseline = Scenario(name="baseline", t_start=2024, t_end=2035)
    engine = ScenarioEngine()
    engine.add_model(rd)
    results = engine.run(state, [baseline])
"""

# Import subpackages to trigger model auto-registration
from . import models  # noqa: F401
from .registry import registry
from .scenarios.engine import ScenarioEngine

__all__ = ["registry", "ScenarioEngine"]
