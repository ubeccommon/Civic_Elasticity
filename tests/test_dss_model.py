"""
Tests for the bistable reaction-diffusion model of the decision support system.

No database is needed. Run from the repository root:

    python -m pytest tests/

Needs numpy, scipy and pytest.
"""
import numpy as np
import pytest

from csre.dss.base import KreisState, SystemState
from csre.dss.models.bistable_rd import BistableReactionDiffusion
from csre.dss.models.proxemic_diffusion import (
    ProxemicBistableRD,
    ProxemicDiffusionModifier,
)
from csre.dss.spatial.graph import KreisGraph


def line_graph(n: int) -> KreisGraph:
    """n Kreise in a row; each one borders the next."""
    adjacency = np.zeros((n, n))
    for i in range(n - 1):
        adjacency[i, i + 1] = adjacency[i + 1, i] = 1
    weights = adjacency / adjacency.sum(axis=1, keepdims=True)
    return KreisGraph(
        ags_codes=[f"{i:05d}" for i in range(n)],
        adjacency=adjacency,
        weights=weights,
    )


def state_of(theta: np.ndarray, graph: KreisGraph, year: int = 2024) -> SystemState:
    return SystemState(
        year=year,
        kreise={
            ags: KreisState(ags_code=ags, year=year, theta_c=float(value))
            for ags, value in zip(graph.ags_codes, theta, strict=True)
        },
        ags_index=list(graph.ags_codes),
    )


def one_kreis_above_its_neighbours(n: int = 20) -> np.ndarray:
    theta = np.full(n, 0.5)
    theta[n // 2] = 0.6
    return theta


def diffusion_only(model: BistableReactionDiffusion, conductivity: bool):
    """Parameters with the reaction term switched off (r = 0)."""
    params = model.default_params()
    params.global_params["r"] = 0.0
    params.global_params["use_vg_diffusion"] = 1.0 if conductivity else 0.0
    return params


# ── Diffusion ─────────────────────────────────────────────────────────

def test_diffusion_moves_a_kreis_toward_its_neighbours():
    graph = line_graph(20)
    model = BistableReactionDiffusion(graph=graph)
    params = diffusion_only(model, conductivity=False)
    before = one_kreis_above_its_neighbours()

    after = model.step(state_of(before, graph), 1.0, params).to_vector("theta_c")

    mid = len(before) // 2
    assert after[mid] < before[mid]              # the high Kreis comes down
    assert after[mid - 1] > before[mid - 1]      # its neighbours go up
    assert after[mid + 1] > before[mid + 1]
    assert after.var() < before.var()
    assert after.sum() == pytest.approx(before.sum())   # nothing is created or lost


def test_differences_shrink_over_many_steps():
    graph = line_graph(20)
    model = BistableReactionDiffusion(graph=graph)
    params = diffusion_only(model, conductivity=False)
    state = state_of(one_kreis_above_its_neighbours(), graph)

    for _ in range(30):
        state = model.step(state, 1.0, params)

    theta = state.to_vector("theta_c")
    assert theta.max() - theta.min() < 0.05      # 0.1 at the start


def test_diffusion_with_saturation_dependent_conductivity():
    graph = line_graph(20)
    model = BistableReactionDiffusion(graph=graph)
    params = diffusion_only(model, conductivity=True)
    before = one_kreis_above_its_neighbours()

    after = model.step(state_of(before, graph), 1.0, params).to_vector("theta_c")

    assert after.max() - after.min() < before.max() - before.min()


def test_proxemic_step_diffuses_in_the_same_direction():
    graph = line_graph(20)
    modifier = ProxemicDiffusionModifier([])     # no records: kappa = 1 everywhere
    model = ProxemicBistableRD(graph, modifier)
    params = model.default_params()
    params.global_params["r"] = 0.0
    before = one_kreis_above_its_neighbours()

    after = model.step(state_of(before, graph), 1.0, params).to_vector("theta_c")

    mid = len(before) // 2
    assert after[mid] < before[mid]
    assert after.max() - after.min() < before.max() - before.min()


# ── Wave speed ────────────────────────────────────────────────────────

def params_with_theta_crit(model: BistableReactionDiffusion, theta_crit: float):
    params = model.default_params()
    params.global_params["theta_crit"] = theta_crit
    return params


def test_wave_speed_is_zero_at_the_midpoint():
    model = BistableReactionDiffusion()
    g = model.default_params().global_params
    midpoint = (g["theta_r"] + g["theta_s"]) / 2

    assert model.estimate_wave_speed(params_with_theta_crit(model, midpoint)) == pytest.approx(0.0)


def test_wave_speed_sign():
    model = BistableReactionDiffusion()

    assert model.estimate_wave_speed(params_with_theta_crit(model, 0.35)) > 0   # high state advances
    assert model.estimate_wave_speed(params_with_theta_crit(model, 0.65)) < 0   # low state advances


@pytest.mark.parametrize(
    "theta_crit, direction",
    [(0.35, "recovery"), (0.65, "depletion")],
)
def test_indicators_report_the_same_wave_speed(theta_crit, direction):
    graph = line_graph(20)
    model = BistableReactionDiffusion(graph=graph)
    params = params_with_theta_crit(model, theta_crit)
    state = state_of(one_kreis_above_its_neighbours(), graph)

    indicators = model.compute_indicators(state, params)

    assert indicators["wave_speed"] == pytest.approx(model.estimate_wave_speed(params))
    assert indicators["wave_direction"] == direction


# ── Sub-steps ─────────────────────────────────────────────────────────

def star_graph(n_leaves: int) -> KreisGraph:
    """One Kreis in the middle that borders all the others."""
    n = n_leaves + 1
    adjacency = np.zeros((n, n))
    adjacency[0, 1:] = adjacency[1:, 0] = 1
    weights = adjacency / adjacency.sum(axis=1, keepdims=True)
    return KreisGraph(
        ags_codes=[f"{i:05d}" for i in range(n)],
        adjacency=adjacency,
        weights=weights,
    )


def test_n_substeps():
    from csre.dss.models.bistable_rd import n_substeps

    assert n_substeps(1.0, 0.05, 4) == 1        # 0.2: one step is enough
    assert n_substeps(1.0, 0.05, 12) == 2       # 0.6: split in two
    assert n_substeps(1.0, 0.5, 12) == 12       # the largest D the calibration allows
    assert n_substeps(1.0, 0.0, 12) == 1        # no diffusion
    assert n_substeps(1.0, 0.05, 0) == 1        # no neighbours


@pytest.mark.parametrize("conductivity", [False, True])
def test_large_diffusion_does_not_overshoot(conductivity):
    # D = 0.5 and 8 neighbours: a single yearly Euler step would throw the middle
    # Kreis far below its neighbours. With sub-steps it only moves toward them.
    graph = star_graph(8)
    model = BistableReactionDiffusion(graph=graph)
    params = diffusion_only(model, conductivity=conductivity)
    params.global_params["D"] = 0.5
    before = np.full(9, 0.4)
    before[0] = 0.8

    after = model.step(state_of(before, graph), 1.0, params).to_vector("theta_c")

    assert after[0] < before[0]
    assert after[0] >= after[1:].max()           # still not below its neighbours
    assert after.min() >= before.min() - 1e-12   # nothing leaves the starting range
    assert after.max() <= before.max() + 1e-12


def test_proxemic_step_with_large_diffusion_does_not_overshoot():
    graph = star_graph(8)
    model = ProxemicBistableRD(graph, ProxemicDiffusionModifier([]))
    params = model.default_params()
    params.global_params["r"] = 0.0
    params.global_params["D"] = 0.5
    before = np.full(9, 0.4)
    before[0] = 0.8

    after = model.step(state_of(before, graph), 1.0, params).to_vector("theta_c")

    assert after[0] < before[0]
    assert after[0] >= after[1:].max()
    assert after.min() >= before.min() - 1e-12
