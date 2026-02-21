"""
Economics Elasticity Indicators
================================

Computes responsiveness ratios from CSRE time-series data.
These feed into the other models as diagnostic indicators
and parameter calibration inputs.

STATUS: Interface defined. Implementation pending.
        Depends on: CSRE observation tables for engagement, stress, prosperity.

Indicators computed:
    CSEE  : Civic Stress Elasticity of Engagement (mobilization vs. withdrawal)
    PECP  : Prosperity Elasticity of Civic Participation (luxury vs. necessity)
    E_AB  : Cross-Dimension Elasticity between CEI dimensions
    EIS   : Elasticity of Institutional Substitution (channel redundancy)
"""

from __future__ import annotations

from typing import Optional

import numpy as np

from ..base import (
    AquiferLayer,
    ForecastResult,
    KreisState,
    ModelFamily,
    ModelParameters,
    ModelScope,
    PointModel,
    Scenario,
    SystemState,
)
from ..registry import registry


def arc_elasticity(y1: float, y2: float, x1: float, x2: float) -> float:
    """Compute arc elasticity using the midpoint method.

    E = [(y2-y1) / ((y2+y1)/2)] / [(x2-x1) / ((x2+x1)/2)]

    Returns NaN if denominators are zero.
    """
    mid_y = (y1 + y2) / 2
    mid_x = (x1 + x2) / 2
    dx = x2 - x1
    if abs(mid_x) < 1e-10 or abs(dx) < 1e-10:
        return np.nan
    return ((y2 - y1) / mid_y) / (dx / mid_x)


class ElasticityIndicators(PointModel):
    """Economics elasticity indicators computed per Kreis.

    These are diagnostic indicators, not forecasting models.
    They feed calibration of the other models (e.g., CSEE sign
    determines reaction term shape in bistable_rd).
    """

    name = "elasticity_indicators"
    family = ModelFamily.ECONOMICS_ELASTICITY
    layer = AquiferLayer.CROSS_CUTTING

    @property
    def scope(self) -> ModelScope:
        return ModelScope.POINT

    def calibrate(self, historical_states, **kwargs):
        """Compute elasticity indicators from historical pairs.

        TODO: For each consecutive year-pair and each Kreis,
              compute CSEE, PECP, and cross-dimension elasticities.
        """
        raise NotImplementedError(
            "Elasticity indicator computation pending. Requires engagement "
            "and stress composites per Kreis per year."
        )

    def step_single(self, kreis, dt, params):
        # Elasticity indicators are diagnostic, not dynamic
        return kreis

    def forecast(self, initial_state, scenario, params=None):
        raise NotImplementedError(
            "Elasticity indicators are diagnostic, not predictive. "
            "Use bistable_rd or zener_sls for forecasting."
        )

    def compute_indicators(self, state, params=None):
        return {
            "csee": None,                  # stress elasticity of engagement
            "csee_sign": None,             # mobilization (+) or withdrawal (-)
            "pecp": None,                  # prosperity elasticity
            "civic_good_type": None,       # luxury / normal / inferior / necessity
            "cross_dim_AB": None,          # assoc_regen ↔ bridging
            "cross_dim_AC": None,          # assoc_regen ↔ normative
            "cross_dim_BC": None,          # bridging ↔ normative
            "dim_relationship": None,      # substitutes / complements / independent
            "eis": None,                   # institutional substitution
        }


registry.register(ElasticityIndicators())
