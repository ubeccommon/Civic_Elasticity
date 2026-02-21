"""
CSRE Decision Support System — Base Classes
=============================================

All models in the DSS implement these interfaces.  The design ensures:
  • Every model can be calibrated from the same CSRE data structures
  • Every model can produce forecasts over a common time horizon
  • Every model can be composed with others in scenario analysis
  • New models can be added without modifying existing code

Architecture
------------
                    ┌──────────────────┐
                    │  BaseModel (ABC) │
                    └──────┬───────────┘
          ┌────────────────┼────────────────┐
          │                │                │
   SpatialModel     PointModel     AggregateModel
   (PDE on graph)   (per-Kreis)    (system-level)
          │                │                │
  BistableRD         Zener SLS        SIR Civic
  Richards Eq.     Elasticity idx   Compartmental
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Optional

import numpy as np


# ── Enums ──────────────────────────────────────────────────────────────

class ModelFamily(Enum):
    """Analytical tradition a model belongs to."""
    HYDROLOGICAL = auto()      # Darcy-Richards
    PHYSICS_ELASTICITY = auto() # Stress-strain, viscoelastic
    ECONOMICS_ELASTICITY = auto() # Responsiveness ratios
    EPIDEMIOLOGICAL = auto()    # SIR compartmental
    REACTION_DIFFUSION = auto() # Bistable RD, Fisher-KPP


class ModelScope(Enum):
    """Spatial scope of the model's operation."""
    POINT = auto()       # Operates on a single Kreis independently
    SPATIAL = auto()     # Operates on the full Kreis graph (PDE)
    AGGREGATE = auto()   # Operates on system-level aggregates


class AquiferLayer(Enum):
    """Which layer of the Aquifer Model the model primarily addresses."""
    SURFACE = "surface"
    PERCOLATION = "percolation"
    DEEP = "deep"
    CROSS_CUTTING = "cross_cutting"


# ── Data containers ────────────────────────────────────────────────────

@dataclass
class KreisState:
    """State of a single Kreis at a point in time.

    This is the common data contract between the CSRE database
    and all DSS models.  Models consume and produce these.
    """
    ags_code: str                         # 5-digit Kreis code
    year: int
    theta_c: float = np.nan               # civic saturation [0,1]
    h_c: float = np.nan                   # civic pressure head
    q_c: float = np.nan                   # civic signal flux
    stress: float = np.nan                # composite civic stress
    strain: float = np.nan                # composite civic deformation
    engagement: float = np.nan            # composite civic engagement
    layer_scores: dict = field(default_factory=dict)  # {layer: score}
    cei_score: float = np.nan             # Civic Elasticity Index
    metadata: dict = field(default_factory=dict)


@dataclass
class SystemState:
    """State of the entire Kreis landscape at a point in time."""
    year: int
    kreise: dict[str, KreisState] = field(default_factory=dict)
    adjacency: Optional[np.ndarray] = None   # N×N spatial weight matrix
    ags_index: list[str] = field(default_factory=list)  # ags order in matrix

    @property
    def n_kreise(self) -> int:
        return len(self.kreise)

    def to_vector(self, field_name: str) -> np.ndarray:
        """Extract a field from all Kreise as a numpy array (ordered by ags_index)."""
        return np.array([
            getattr(self.kreise[ags], field_name, np.nan)
            for ags in self.ags_index
        ])

    def from_vector(self, field_name: str, values: np.ndarray) -> None:
        """Write a numpy array back into all Kreise."""
        for i, ags in enumerate(self.ags_index):
            setattr(self.kreise[ags], field_name, float(values[i]))


@dataclass
class Scenario:
    """A scenario defines interventions applied to a baseline state."""
    name: str
    description: str = ""
    # Interventions: {ags_code: {param: new_value}} or {param: new_value} for global
    interventions: dict = field(default_factory=dict)
    # Time horizon
    t_start: int = 2024
    t_end: int = 2035
    dt: float = 1.0   # time step (years)


@dataclass
class ForecastResult:
    """Output of a model forecast — time series of system states."""
    model_name: str
    scenario: Scenario
    timesteps: list[float] = field(default_factory=list)
    states: list[SystemState] = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)

    def trajectory(self, ags_code: str, field_name: str) -> np.ndarray:
        """Extract the time series of a field for a single Kreis."""
        return np.array([
            getattr(s.kreise.get(ags_code, KreisState(ags_code, 0)), field_name, np.nan)
            for s in self.states
        ])


@dataclass
class ModelParameters:
    """Container for estimated model parameters.

    Models define their own parameter sets, but all store them here
    for serialization and comparison.
    """
    model_name: str
    scope: ModelScope
    # Per-Kreis parameters: {ags_code: {param_name: value}}
    per_kreis: dict[str, dict[str, float]] = field(default_factory=dict)
    # Global parameters: {param_name: value}
    global_params: dict[str, float] = field(default_factory=dict)
    # Fitting diagnostics
    fit_diagnostics: dict = field(default_factory=dict)


# ── Abstract Model Interface ──────────────────────────────────────────

class BaseModel(abc.ABC):
    """Abstract base class for all DSS models.

    Every model in the system implements this interface, ensuring
    composability and a uniform API for the scenario engine.
    """

    @property
    @abc.abstractmethod
    def name(self) -> str:
        """Unique identifier for this model."""

    @property
    @abc.abstractmethod
    def family(self) -> ModelFamily:
        """Which analytical tradition this model belongs to."""

    @property
    @abc.abstractmethod
    def scope(self) -> ModelScope:
        """Whether this model operates per-Kreis, spatially, or aggregated."""

    @property
    @abc.abstractmethod
    def layer(self) -> AquiferLayer:
        """Which Aquifer layer this model primarily addresses."""

    @property
    def description(self) -> str:
        return self.__class__.__doc__ or ""

    # ── Calibration ────────────────────────────────────────────────

    @abc.abstractmethod
    def calibrate(
        self,
        historical_states: list[SystemState],
        **kwargs,
    ) -> ModelParameters:
        """Estimate model parameters from historical data.

        Parameters
        ----------
        historical_states : list[SystemState]
            Time-ordered system states from the CSRE database.

        Returns
        -------
        ModelParameters
            Estimated parameters, stored internally and returned.
        """

    # ── Forecasting ────────────────────────────────────────────────

    @abc.abstractmethod
    def forecast(
        self,
        initial_state: SystemState,
        scenario: Scenario,
        params: Optional[ModelParameters] = None,
    ) -> ForecastResult:
        """Run the model forward from an initial state under a scenario.

        Parameters
        ----------
        initial_state : SystemState
            Starting condition (typically the latest observed state).
        scenario : Scenario
            Interventions and time horizon.
        params : ModelParameters, optional
            If None, uses the last calibrated parameters.

        Returns
        -------
        ForecastResult
            Time series of system states.
        """

    # ── Diagnostics ────────────────────────────────────────────────

    @abc.abstractmethod
    def compute_indicators(
        self,
        state: SystemState,
        params: Optional[ModelParameters] = None,
    ) -> dict[str, Any]:
        """Compute model-specific indicators for a given state.

        Returns a dict of named indicator values that can be stored
        in the CSRE database or displayed on the dashboard.
        """

    # ── Serialization ──────────────────────────────────────────────

    def to_dict(self) -> dict:
        """Serialize model metadata for the registry."""
        return {
            "name": self.name,
            "family": self.family.name,
            "scope": self.scope.name,
            "layer": self.layer.value,
            "description": self.description,
        }


# ── Specialized Base Classes ──────────────────────────────────────────

class SpatialModel(BaseModel):
    """Base for models that operate on the full Kreis graph (PDEs)."""

    scope = ModelScope.SPATIAL

    @abc.abstractmethod
    def step(
        self,
        state: SystemState,
        dt: float,
        params: ModelParameters,
    ) -> SystemState:
        """Advance the spatial system by one time step.

        This is the core numerical integration step.  The `forecast`
        method calls this repeatedly.
        """


class PointModel(BaseModel):
    """Base for models that operate on individual Kreise independently."""

    scope = ModelScope.POINT

    @abc.abstractmethod
    def step_single(
        self,
        kreis: KreisState,
        dt: float,
        params: dict[str, float],
    ) -> KreisState:
        """Advance a single Kreis by one time step."""


class AggregateModel(BaseModel):
    """Base for models that operate on system-level aggregates."""

    scope = ModelScope.AGGREGATE

    @abc.abstractmethod
    def step_aggregate(
        self,
        compartments: dict[str, float],
        dt: float,
        params: dict[str, float],
    ) -> dict[str, float]:
        """Advance the aggregate compartment state by one time step."""
