"""
Bistable Reaction-Diffusion Model for Civic Capacity
=====================================================

The core forecasting engine of the CSRE Decision Support System.

Solves the bistable reaction-diffusion equation on the Kreis spatial graph:

    ∂θ/∂t = -D · L·θ + f(θ; α, θ_r, θ_s)  -  S(t)

where:
    θ(i,t)   = civic saturation of Kreis i at time t  ∈ [0, 1]
    D         = diffusion coefficient (inter-Kreis civic signal transmission)
    L         = graph Laplacian, degree minus adjacency (spatial coupling from
                PostGIS adjacency); -L·θ moves each Kreis toward its neighbours
    f(θ)      = bistable reaction term (local civic dynamics)
    S(t)      = external shock source/sink (scenario interventions)

The reaction term f(θ) has two stable equilibria:
    θ_low   ≈ θ_r (civic bedrock — the depletion trap)
    θ_high  ≈ θ_s (full civic capacity)

and one unstable equilibrium:
    θ_crit  = the tipping point between the two attractors

This structure produces:
    • Traveling wave solutions (civic depletion fronts spreading across regions)
    • Spreading-extinction dichotomy (small shocks absorbed vs. cascade)
    • Scenario analysis (interventions shift θ_crit or D, altering wave speed)

The van Genuchten conductivity function from the Aquifer formalization enters
through the diffusion term:  D_eff(θ) = D · K(θ)/K_s, making diffusion
saturation-dependent (depleted regions transmit signals poorly).

References
----------
    Allen-Cahn equation:  ∂u/∂t = ε²Δu + f(u)
    Nagumo equation:      ∂u/∂t = DΔu + u(1-u)(u-a)
    Fisher-KPP equation:  ∂u/∂t = DΔu + ru(1-u)
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.optimize import minimize

from ..base import (
    AquiferLayer,
    BaseModel,
    ForecastResult,
    KreisState,
    ModelFamily,
    ModelParameters,
    ModelScope,
    Scenario,
    SpatialModel,
    SystemState,
)
from ..registry import registry
from ..spatial.graph import KreisGraph


# ── Reaction Term Functions ────────────────────────────────────────────

def cubic_bistable(theta: np.ndarray, theta_crit: float,
                   theta_r: float = 0.05, theta_s: float = 0.95,
                   r: float = 1.0) -> np.ndarray:
    """Cubic bistable (Allen-Cahn / Nagumo) reaction term.

        f(θ) = r · (θ - θ_r) · (θ_s - θ) · (θ - θ_crit)

    Stable equilibria at θ_r and θ_s.  Unstable at θ_crit.
    Above θ_crit, θ is pulled toward θ_s (recovery attractor).
    Below θ_crit, θ is pulled toward θ_r (depletion trap).

    Parameters
    ----------
    theta : np.ndarray
        Civic saturation values.
    theta_crit : float
        Tipping point (unstable equilibrium).
    theta_r : float
        Civic bedrock (lower stable equilibrium).
    theta_s : float
        Full capacity (upper stable equilibrium).
    r : float
        Reaction rate (speed of local dynamics).
    """
    return r * (theta - theta_r) * (theta_s - theta) * (theta - theta_crit)


def van_genuchten_conductivity(theta: np.ndarray, K_s: float = 1.0,
                                theta_r: float = 0.05, theta_s: float = 0.95,
                                n_vg: float = 2.0) -> np.ndarray:
    """Van Genuchten relative conductivity K(θ)/K_s.

    The saturation-dependent diffusion coefficient that causes
    depleted regions to transmit signals poorly.

        S_e = (θ - θ_r) / (θ_s - θ_r)     (effective saturation)
        m   = 1 - 1/n
        K_r = S_e^0.5 · [1 - (1 - S_e^(1/m))^m]^2

    Returns values in [0, 1] that multiply the base diffusion D.
    """
    m = 1.0 - 1.0 / n_vg
    S_e = np.clip((theta - theta_r) / (theta_s - theta_r), 0.0, 1.0)

    # Avoid numerical issues at boundaries
    inner = np.clip(1.0 - np.power(S_e, 1.0 / m), 0.0, 1.0)
    K_r = np.sqrt(S_e) * np.power(1.0 - np.power(inner, m), 2)
    return K_s * K_r


def n_substeps(dt: float, d_max: float, degree_max: float,
               limit: float = 0.5) -> int:
    """Number of equal sub-steps that keeps the explicit Euler step stable.

    Diffusion on a graph is stable while dt · D · (largest neighbour count)
    stays below 1; above that, values overshoot their neighbours and start
    to oscillate. The step is split so that this product is at most `limit`.

    Parameters
    ----------
    dt : float
        Length of the full step (years).
    d_max : float
        Largest diffusion coefficient any Kreis can have in this step.
    degree_max : float
        Largest number of neighbours of any Kreis in the graph.
    """
    if dt <= 0 or d_max <= 0 or degree_max <= 0:
        return 1
    return max(1, int(np.ceil(dt * d_max * degree_max / limit)))


# ── Main Model Class ──────────────────────────────────────────────────

class BistableReactionDiffusion(SpatialModel):
    """Bistable reaction-diffusion model on the Kreis spatial graph.

    The primary forecasting engine of the CSRE Decision Support System.
    Solves  ∂θ/∂t = -D·K(θ)·L·θ + f(θ) + S(t)  via explicit Euler
    on the graph Laplacian.

    Forecasting capabilities:
        • Per-Kreis trajectory projection under sustained/transient stress
        • Traveling wave speed estimation (civic depletion front velocity)
        • Spreading-extinction threshold (minimum shock to trigger cascade)
        • Scenario comparison (how interventions change trajectories)
    """

    name = "bistable_rd"
    family = ModelFamily.REACTION_DIFFUSION
    layer = AquiferLayer.CROSS_CUTTING

    def __init__(self, graph: Optional[KreisGraph] = None):
        self.graph = graph
        self._params: Optional[ModelParameters] = None

    @property
    def scope(self) -> ModelScope:
        return ModelScope.SPATIAL

    # ── Default Parameters ─────────────────────────────────────────

    @staticmethod
    def default_params(n_kreise: int = 0) -> ModelParameters:
        """Sensible defaults for exploratory use before calibration."""
        return ModelParameters(
            model_name="bistable_rd",
            scope=ModelScope.SPATIAL,
            global_params={
                "D": 0.05,            # base diffusion coefficient
                "r": 1.0,             # reaction rate
                "theta_r": 0.05,      # civic bedrock
                "theta_s": 0.95,      # full capacity
                "theta_crit": 0.35,   # tipping point
                "K_s": 1.0,           # saturated conductivity
                "n_vg": 2.0,          # van Genuchten n
                "use_vg_diffusion": 1.0,  # 1=yes, 0=constant D
            },
        )

    # ── Calibration ────────────────────────────────────────────────

    def calibrate(
        self,
        historical_states: list[SystemState],
        **kwargs,
    ) -> ModelParameters:
        """Estimate D, θ_crit, and per-Kreis θ_r from historical trajectories.

        Strategy:
        1. For each Kreis, estimate θ_r as the observed minimum θ_c.
        2. Estimate θ_crit as the θ_c value where the year-over-year
           change switches sign (the unstable equilibrium).
        3. Estimate D by fitting spatial autocorrelation of Δθ_c.

        This is a simplified calibration; a full implementation would
        use scipy.optimize to fit the PDE trajectory.
        """
        params = self.default_params()

        if len(historical_states) < 3:
            self._params = params
            return params

        # Sort by year
        states = sorted(historical_states, key=lambda s: s.year)
        ags_codes = states[0].ags_index

        per_kreis = {}
        theta_crits = []

        for ags in ags_codes:
            trajectory = []
            for s in states:
                ks = s.kreise.get(ags)
                if ks and not np.isnan(ks.theta_c):
                    trajectory.append(ks.theta_c)

            if len(trajectory) < 3:
                continue

            arr = np.array(trajectory)
            theta_r_est = float(np.nanmin(arr))
            theta_s_est = float(np.nanmax(arr))

            # Estimate theta_crit: find where velocity changes sign
            velocity = np.diff(arr)
            sign_changes = np.where(np.diff(np.sign(velocity)))[0]
            if len(sign_changes) > 0:
                # Take the θ value at the first sign change
                tc = float(arr[sign_changes[0] + 1])
                theta_crits.append(tc)
            else:
                tc = float(np.nanmean(arr))  # fallback

            per_kreis[ags] = {
                "theta_r": max(theta_r_est, 0.01),
                "theta_s": min(theta_s_est, 0.99),
                "theta_crit_local": tc,
            }

        if theta_crits:
            params.global_params["theta_crit"] = float(np.nanmedian(theta_crits))

        # Estimate diffusion D from spatial lag correlation
        if self.graph is not None and len(states) >= 2:
            D_estimates = []
            for k in range(len(states) - 1):
                s0 = states[k]
                s1 = states[k + 1]
                theta_0 = s0.to_vector("theta_c")
                theta_1 = s1.to_vector("theta_c")

                # Spatial lag: W · θ
                W = self.graph.weights
                lag = W @ theta_0
                d_theta = theta_1 - theta_0

                # D ≈ cov(dθ, spatial_lag) / var(spatial_lag)
                valid = ~(np.isnan(d_theta) | np.isnan(lag))
                if valid.sum() > 10:
                    cov = np.cov(d_theta[valid], lag[valid])
                    if cov[1, 1] > 0:
                        D_estimates.append(float(cov[0, 1] / cov[1, 1]))

            if D_estimates:
                params.global_params["D"] = float(
                    np.clip(np.nanmedian(D_estimates), 0.001, 0.5)
                )

        params.per_kreis = per_kreis
        self._params = params
        return params

    # ── Time Stepping ──────────────────────────────────────────────

    def step(
        self,
        state: SystemState,
        dt: float,
        params: ModelParameters,
    ) -> SystemState:
        """Advance the full spatial system by one time step.

        Uses explicit Euler integration on the graph Laplacian, split into
        as many equal sub-steps as n_substeps() asks for:

            θ(t+dt) = θ(t) + dt · [-D·K(θ)·L·θ + f(θ) + S]

        where L is the graph Laplacian (degree minus adjacency) and K(θ) is
        the van Genuchten saturation-dependent conductivity. The minus sign
        makes the term a diffusion: (L·θ)_i is the sum of θ_i - θ_j over the
        neighbours j, so a Kreis above its neighbours moves down.
        """
        g = params.global_params
        D = g["D"]
        r = g["r"]
        theta_r = g["theta_r"]
        theta_s = g["theta_s"]
        theta_crit = g["theta_crit"]
        K_s = g["K_s"]
        n_vg = g["n_vg"]
        use_vg = g.get("use_vg_diffusion", 1.0) > 0.5

        # Extract θ vector
        theta = state.to_vector("theta_c")

        # Handle NaNs (set to mid-point)
        nan_mask = np.isnan(theta)
        theta[nan_mask] = (theta_r + theta_s) / 2

        # Per-Kreis theta_r overrides (if calibrated)
        theta_r_vec = np.full_like(theta, theta_r)
        for i, ags in enumerate(state.ags_index):
            if ags in params.per_kreis:
                theta_r_vec[i] = params.per_kreis[ags].get("theta_r", theta_r)

        # Laplacian, and the number of sub-steps that keeps the step stable
        if self.graph is not None:
            L = self.graph.laplacian()
            degree_max = float(self.graph.adjacency.sum(axis=1).max())
        else:
            L = None
            degree_max = 0.0
        d_max = D * K_s if use_vg else D
        n_sub = n_substeps(dt, d_max, degree_max)
        dt_sub = dt / n_sub

        # Scenario shocks are applied to the state before step() is called.
        theta_new = theta
        for _ in range(n_sub):
            # Reaction term: local dynamics
            reaction = cubic_bistable(theta_new, theta_crit, theta_r_vec, theta_s, r)

            # Diffusion term: spatial coupling
            if L is None:
                diffusion = np.zeros_like(theta_new)
            elif use_vg:
                # Saturation-dependent diffusion
                K_rel = van_genuchten_conductivity(
                    theta_new, K_s, theta_r, theta_s, n_vg
                )
                diffusion = -D * K_rel * (L @ theta_new)
            else:
                diffusion = -D * (L @ theta_new)

            # Euler sub-step, clamped to [0, 1]
            theta_new = np.clip(theta_new + dt_sub * (diffusion + reaction), 0.0, 1.0)

        # Build new state
        new_state = copy.deepcopy(state)
        new_state.year = state.year + int(dt)
        new_state.from_vector("theta_c", theta_new)

        return new_state

    # ── Forecasting ────────────────────────────────────────────────

    def forecast(
        self,
        initial_state: SystemState,
        scenario: Scenario,
        params: Optional[ModelParameters] = None,
    ) -> ForecastResult:
        """Run the bistable RD model forward under a scenario.

        Applies scenario interventions at each time step and collects
        the trajectory for analysis.
        """
        if params is None:
            params = self._params or self.default_params()

        # Apply scenario interventions to parameters
        params = self._apply_scenario(params, scenario)

        dt = scenario.dt
        n_steps = int((scenario.t_end - scenario.t_start) / dt)

        states = [initial_state]
        timesteps = [float(scenario.t_start)]

        current = initial_state
        for k in range(n_steps):
            t = scenario.t_start + (k + 1) * dt

            # Apply time-varying shocks from scenario
            current = self._apply_shocks(current, scenario, t)

            # Advance
            current = self.step(current, dt, params)
            states.append(current)
            timesteps.append(t)

        return ForecastResult(
            model_name=self.name,
            scenario=scenario,
            timesteps=timesteps,
            states=states,
            diagnostics=self._compute_forecast_diagnostics(states, params),
        )

    # ── Indicators ─────────────────────────────────────────────────

    def compute_indicators(
        self,
        state: SystemState,
        params: Optional[ModelParameters] = None,
    ) -> dict:
        """Compute model-specific indicators for the current state.

        Returns
        -------
        dict with keys:
            wave_speed         : estimated traveling wave speed
            fraction_depleted  : share of Kreise below θ_crit
            fraction_healthy   : share of Kreise above θ_crit
            mean_theta         : system-wide mean civic saturation
            spatial_autocorr   : Moran's I for θ_c
            vulnerability_zone : AGS codes of Kreise near θ_crit
        """
        if params is None:
            params = self._params or self.default_params()

        g = params.global_params
        theta = state.to_vector("theta_c")
        theta_crit = g["theta_crit"]
        theta_r = g["theta_r"]
        theta_s = g["theta_s"]
        D = g["D"]
        r = g["r"]

        valid = ~np.isnan(theta)
        theta_v = theta[valid]

        indicators = {}
        indicators["mean_theta"] = float(np.nanmean(theta_v))
        indicators["std_theta"] = float(np.nanstd(theta_v))
        indicators["fraction_depleted"] = float(
            np.mean(theta_v < theta_crit) if len(theta_v) > 0 else np.nan
        )
        indicators["fraction_healthy"] = float(
            np.mean(theta_v >= theta_crit) if len(theta_v) > 0 else np.nan
        )

        # Vulnerability zone: Kreise within ±0.1 of θ_crit
        margin = 0.1
        vulnerability_mask = (theta_v > theta_crit - margin) & \
                             (theta_v < theta_crit + margin)
        vulnerable_ags = [
            state.ags_index[i]
            for i, v in enumerate(valid)
            if v and vulnerability_mask[np.sum(valid[:i+1]) - 1]
        ] if valid.any() else []
        indicators["vulnerability_zone"] = vulnerable_ags
        indicators["n_vulnerable"] = len(vulnerable_ags)

        # Theoretical wave speed for the cubic bistable term, the same formula
        # as estimate_wave_speed():
        #   c = √(D·r/2) · (θ_s + θ_r - 2·θ_crit)
        # c > 0: the high state advances (recovery); c < 0: depletion; c = 0: front at rest
        delta = theta_s - theta_r
        if delta > 0 and D > 0 and r > 0:
            c = np.sqrt(D * r / 2) * (theta_s + theta_r - 2 * theta_crit)
            indicators["wave_speed"] = float(c)
            if c > 0:
                indicators["wave_direction"] = "recovery"
            elif c < 0:
                indicators["wave_direction"] = "depletion"
            else:
                indicators["wave_direction"] = "stationary"
        else:
            indicators["wave_speed"] = 0.0
            indicators["wave_direction"] = "stationary"

        # Spatial autocorrelation (Moran's I) if graph available
        if self.graph is not None and valid.sum() > 10:
            indicators["morans_i"] = self._morans_i(theta)

        return indicators

    # ── Wave Analysis ──────────────────────────────────────────────

    def estimate_wave_speed(self, params: Optional[ModelParameters] = None) -> float:
        """Theoretical wave speed for the bistable front.

        For the cubic bistable f(θ) = r·(θ-θ_r)(θ_s-θ)(θ-θ_crit),
        the unique traveling wave speed is:

            c = √(D·r/2) · (θ_s + θ_r - 2·θ_crit)

        Sign indicates direction:
            c > 0 → high-capacity state invades (recovery)
            c < 0 → low-capacity state invades (depletion)
            c = 0 → Maxwell point (front is stationary)

        The Maxwell point (c=0) occurs when θ_crit = (θ_s + θ_r)/2.
        """
        if params is None:
            params = self._params or self.default_params()
        g = params.global_params
        D, r = g["D"], g["r"]
        theta_r, theta_s, theta_crit = g["theta_r"], g["theta_s"], g["theta_crit"]
        return float(np.sqrt(D * r / 2) * (theta_s + theta_r - 2 * theta_crit))

    def spreading_extinction_threshold(
        self,
        params: Optional[ModelParameters] = None,
    ) -> float:
        """Estimate the minimum initial perturbation size that triggers spreading.

        For the bistable equation, a localized perturbation below θ_crit
        must affect a spatial extent larger than the critical nucleus
        to trigger a depletion wave.  Otherwise, diffusion absorbs it.

        The critical nucleus radius scales as:
            R_crit ~ √(D / r) / |θ_crit - θ_mid|

        Returns the approximate number of Kreise that must be
        simultaneously pushed below θ_crit to trigger a cascade.
        """
        if params is None:
            params = self._params or self.default_params()
        g = params.global_params
        D, r = g["D"], g["r"]
        theta_r, theta_s, theta_crit = g["theta_r"], g["theta_s"], g["theta_crit"]

        theta_mid = (theta_r + theta_s) / 2
        if abs(theta_crit - theta_mid) < 1e-6 or r < 1e-6:
            return float("inf")  # at Maxwell point, no natural direction

        R_crit = np.sqrt(D / r) / abs(theta_crit - theta_mid)
        # Convert to number of Kreise (approximate: average 4-6 neighbors)
        avg_degree = 5.0
        n_kreise_crit = max(1.0, np.pi * R_crit**2 * avg_degree)
        return float(n_kreise_crit)

    # ── Private Helpers ────────────────────────────────────────────

    def _apply_scenario(self, params: ModelParameters,
                        scenario: Scenario) -> ModelParameters:
        """Apply scenario's global parameter modifications."""
        params = copy.deepcopy(params)
        global_interventions = {
            k: v for k, v in scenario.interventions.items()
            if not isinstance(v, dict)
        }
        params.global_params.update(global_interventions)
        return params

    def _apply_shocks(self, state: SystemState, scenario: Scenario,
                      t: float) -> SystemState:
        """Apply per-Kreis shocks from the scenario."""
        state = copy.deepcopy(state)
        for ags, interventions in scenario.interventions.items():
            if isinstance(interventions, dict) and ags in state.kreise:
                shock = interventions.get("theta_shock", 0.0)
                if callable(shock):
                    shock = shock(t)
                state.kreise[ags].theta_c = np.clip(
                    state.kreise[ags].theta_c + shock, 0.0, 1.0
                )
        return state

    def _compute_forecast_diagnostics(
        self,
        states: list[SystemState],
        params: ModelParameters,
    ) -> dict:
        """Summary statistics over the forecast trajectory."""
        theta_crit = params.global_params["theta_crit"]
        trajectories = []
        for s in states:
            theta = s.to_vector("theta_c")
            valid = ~np.isnan(theta)
            trajectories.append({
                "year": s.year,
                "mean_theta": float(np.nanmean(theta[valid])) if valid.any() else np.nan,
                "frac_depleted": float(np.mean(theta[valid] < theta_crit)) if valid.any() else np.nan,
            })
        return {"trajectory_summary": trajectories}

    def _morans_i(self, theta: np.ndarray) -> float:
        """Compute Moran's I spatial autocorrelation."""
        valid = ~np.isnan(theta)
        if valid.sum() < 10:
            return np.nan
        x = theta.copy()
        x[~valid] = np.nanmean(theta)
        x_bar = np.mean(x)
        z = x - x_bar
        W = self.graph.adjacency
        n = len(x)
        S0 = W.sum()
        if S0 == 0 or np.sum(z**2) == 0:
            return 0.0
        return float(n / S0 * (z @ W @ z) / np.sum(z**2))


# ── Auto-register ──────────────────────────────────────────────────────

# Register with default (no graph — graph set at runtime)
registry.register(BistableReactionDiffusion())
