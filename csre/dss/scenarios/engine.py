"""
CSRE Decision Support System — Scenario Engine
================================================

Orchestrates model execution across multiple scenarios and models,
producing comparable forecast results for decision support.

Usage
-----
    from csre.dss.scenarios.engine import ScenarioEngine
    from csre.dss.models.bistable_rd import BistableReactionDiffusion
    from csre.dss.spatial.graph import build_synthetic_graph

    graph = build_synthetic_graph(n=50)
    model = BistableReactionDiffusion(graph=graph)

    engine = ScenarioEngine()
    engine.add_model(model)

    baseline = Scenario(name="baseline", t_start=2024, t_end=2035)
    intervention = Scenario(
        name="civic_investment",
        t_start=2024, t_end=2035,
        interventions={
            "theta_crit": 0.25,  # lower tipping point (more robust)
        },
    )

    results = engine.run(initial_state, [baseline, intervention])
    comparison = engine.compare(results)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from ..base import (
    BaseModel,
    ForecastResult,
    ModelParameters,
    Scenario,
    SystemState,
)


@dataclass
class ComparisonResult:
    """Summary comparison across scenarios for a single model."""
    model_name: str
    scenarios: list[str]
    # Per-scenario final state metrics
    final_metrics: dict[str, dict] = field(default_factory=dict)
    # Differences between scenarios
    deltas: dict[str, dict] = field(default_factory=dict)


class ScenarioEngine:
    """Orchestrates model execution across scenarios.

    The engine manages:
      • Running multiple models on the same scenarios
      • Comparing baseline vs. intervention outcomes
      • Computing differential impacts per Kreis
      • Producing decision-support summaries
    """

    def __init__(self):
        self._models: dict[str, BaseModel] = {}
        self._params: dict[str, ModelParameters] = {}

    def add_model(
        self,
        model: BaseModel,
        params: Optional[ModelParameters] = None,
    ) -> None:
        """Add a model to the engine, optionally with pre-calibrated params."""
        self._models[model.name] = model
        if params is not None:
            self._params[model.name] = params

    def calibrate_all(
        self,
        historical_states: list[SystemState],
        **kwargs,
    ) -> dict[str, ModelParameters]:
        """Calibrate all registered models from historical data."""
        results = {}
        for name, model in self._models.items():
            params = model.calibrate(historical_states, **kwargs)
            self._params[name] = params
            results[name] = params
        return results

    def run(
        self,
        initial_state: SystemState,
        scenarios: list[Scenario],
        model_names: Optional[list[str]] = None,
    ) -> dict[str, dict[str, ForecastResult]]:
        """Run scenarios across models.

        Returns
        -------
        dict[model_name, dict[scenario_name, ForecastResult]]
        """
        if model_names is None:
            model_names = list(self._models.keys())

        results = {}
        for m_name in model_names:
            model = self._models[m_name]
            params = self._params.get(m_name)
            results[m_name] = {}

            for scenario in scenarios:
                forecast = model.forecast(initial_state, scenario, params)
                results[m_name][scenario.name] = forecast

        return results

    def compare(
        self,
        results: dict[str, dict[str, ForecastResult]],
        baseline_name: str = "baseline",
    ) -> dict[str, ComparisonResult]:
        """Compare intervention scenarios against a baseline.

        Parameters
        ----------
        results : output of `run()`
        baseline_name : name of the baseline scenario

        Returns
        -------
        dict[model_name, ComparisonResult]
        """
        comparisons = {}

        for m_name, scenario_results in results.items():
            if baseline_name not in scenario_results:
                continue

            baseline = scenario_results[baseline_name]
            final_metrics = {}
            deltas = {}

            for s_name, forecast in scenario_results.items():
                # Final state metrics
                final_state = forecast.states[-1] if forecast.states else None
                if final_state:
                    theta = final_state.to_vector("theta_c")
                    valid = ~np.isnan(theta)
                    metrics = {
                        "mean_theta": float(np.nanmean(theta[valid])) if valid.any() else np.nan,
                        "frac_depleted": float(
                            np.mean(theta[valid] < 0.35)
                        ) if valid.any() else np.nan,
                        "min_theta": float(np.nanmin(theta[valid])) if valid.any() else np.nan,
                        "max_theta": float(np.nanmax(theta[valid])) if valid.any() else np.nan,
                    }
                    final_metrics[s_name] = metrics

                    # Delta from baseline
                    if s_name != baseline_name:
                        base_final = baseline.states[-1]
                        base_theta = base_final.to_vector("theta_c")
                        delta_theta = theta - base_theta
                        valid_d = ~np.isnan(delta_theta)
                        deltas[s_name] = {
                            "mean_delta": float(np.nanmean(delta_theta[valid_d])) if valid_d.any() else np.nan,
                            "max_improvement": float(np.nanmax(delta_theta[valid_d])) if valid_d.any() else np.nan,
                            "max_deterioration": float(np.nanmin(delta_theta[valid_d])) if valid_d.any() else np.nan,
                            "n_improved": int(np.sum(delta_theta[valid_d] > 0.01)),
                            "n_deteriorated": int(np.sum(delta_theta[valid_d] < -0.01)),
                        }

            comparisons[m_name] = ComparisonResult(
                model_name=m_name,
                scenarios=list(scenario_results.keys()),
                final_metrics=final_metrics,
                deltas=deltas,
            )

        return comparisons

    def sensitivity_analysis(
        self,
        initial_state: SystemState,
        model_name: str,
        param_name: str,
        values: list[float],
        base_scenario: Optional[Scenario] = None,
    ) -> list[ForecastResult]:
        """Run the model with different values of a parameter.

        Useful for exploring how sensitive the forecast is to
        uncertain parameters like D, θ_crit, or r.
        """
        model = self._models[model_name]

        if base_scenario is None:
            base_scenario = Scenario(name="sensitivity", t_start=2024, t_end=2035)

        results = []
        for val in values:
            scenario = Scenario(
                name=f"{param_name}={val:.3f}",
                t_start=base_scenario.t_start,
                t_end=base_scenario.t_end,
                dt=base_scenario.dt,
                interventions={param_name: val},
            )
            params = self._params.get(model_name)
            forecast = model.forecast(initial_state, scenario, params)
            results.append(forecast)

        return results
