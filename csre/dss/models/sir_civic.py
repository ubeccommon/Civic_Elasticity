"""
SIR Civic Compartmental Model
==============================

System-level model classifying Kreise into compartments:
    S (Stable)    : θ > θ_crit — functioning, potentially vulnerable
    I (Impaired)  : θ < θ_crit — in the depletion trap
    R (Recovered) : returned above θ_crit after impairment

Estimates transmission rate β (depletion contagion) and recovery rate γ.
Basic reproduction number R₀ = β/γ determines whether depletion is
spreading (R₀ > 1) or contracting (R₀ < 1).

STATUS: Interface defined. Implementation pending.
        Depends on: bistable_rd (for θ_crit), spatial graph (for β).

Forecasting capabilities (when implemented):
    • R₀ estimation — is civic depletion spreading or contracting?
    • Cascade threshold — what fraction must be resilient to stop spread?
    • Aggregate trajectory — S/I/R fractions over time
    • Herd resilience threshold — minimum healthy fraction for stability
"""

from __future__ import annotations

from ..base import (
    AquiferLayer,
    AggregateModel,
    ForecastResult,
    ModelFamily,
    ModelParameters,
    ModelScope,
    Scenario,
    SystemState,
)
from ..registry import registry


class SIRCivicModel(AggregateModel):
    """SIR compartmental model for civic depletion contagion.

    dS/dt = -β·S·I/N + ν·R
    dI/dt =  β·S·I/N - γ·I
    dR/dt =  γ·I - ν·R

    Parameters:
        β : transmission rate (depletion contagion between neighboring Kreise)
        γ : recovery rate (rate at which impaired Kreise restore civic capacity)
        ν : resusceptibility rate (recovered Kreise losing resilience again)
    """

    name = "sir_civic"
    family = ModelFamily.EPIDEMIOLOGICAL
    layer = AquiferLayer.CROSS_CUTTING

    @property
    def scope(self) -> ModelScope:
        return ModelScope.AGGREGATE

    def calibrate(self, historical_states, **kwargs):
        """Estimate β, γ, ν from historical S/I/R transition counts.

        TODO: Classify Kreise into S/I/R using θ_crit from bistable_rd,
              then fit transition rates via maximum likelihood.
        """
        raise NotImplementedError(
            "SIR calibration pending. Requires θ_crit from bistable_rd model "
            "to classify Kreise into compartments."
        )

    def step_aggregate(self, compartments, dt, params):
        raise NotImplementedError("SIR step pending.")

    def forecast(self, initial_state, scenario, params=None):
        raise NotImplementedError("SIR forecast pending.")

    def compute_indicators(self, state, params=None):
        return {
            "R0": None,                   # basic reproduction number
            "fraction_S": None,           # stable Kreise
            "fraction_I": None,           # impaired Kreise
            "fraction_R": None,           # recovered Kreise
            "herd_threshold": None,       # minimum S for stability
            "cascade_risk": None,         # R₀ > 1?
        }


registry.register(SIRCivicModel())
