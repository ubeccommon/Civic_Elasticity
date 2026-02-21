#!/usr/bin/env python3
"""
CSRE Decision Support System — Demo
=====================================

Demonstrates the full DSS pipeline on synthetic data:
  1. Build a synthetic Kreis graph
  2. Create an initial state with heterogeneous civic capacity
  3. Define baseline and intervention scenarios
  4. Run the bistable reaction-diffusion model
  5. Compare outcomes

Run:  python -m csre.dss.demo
"""

import numpy as np
from csre.dss import registry, ScenarioEngine
from csre.dss.base import Scenario, SystemState, KreisState
from csre.dss.spatial.graph import build_synthetic_graph
from csre.dss.models.bistable_rd import BistableReactionDiffusion


def create_initial_state(graph, seed=42):
    """Create a heterogeneous initial state.

    Western Kreise (x > 0.5) start with high civic capacity.
    Eastern Kreise (x < 0.5) start with lower, more variable capacity.
    A cluster in the southeast is critically depleted.
    """
    rng = np.random.RandomState(seed)
    kreise = {}
    ags_index = graph.ags_codes

    for ags in ags_index:
        x, y = graph.coords[ags]

        # Base capacity: gradient from east (low) to west (high)
        base = 0.3 + 0.5 * x + rng.normal(0, 0.05)

        # Southeast depletion cluster
        if x < 0.3 and y < 0.3:
            base = 0.15 + rng.normal(0, 0.03)

        theta = float(np.clip(base, 0.02, 0.98))

        kreise[ags] = KreisState(
            ags_code=ags,
            year=2024,
            theta_c=theta,
            stress=1.0 - theta,  # inverse relationship
            engagement=theta,
        )

    return SystemState(
        year=2024,
        kreise=kreise,
        adjacency=graph.adjacency,
        ags_index=ags_index,
    )


def main():
    print("=" * 70)
    print("  CSRE Decision Support System — Demo")
    print("=" * 70)

    # ── 1. Registry ────────────────────────────────────────────────
    print(f"\n📦 Registered models: {registry.names}")
    for info in registry.list_models():
        status = "✅ ACTIVE" if info["name"] == "bistable_rd" else "⏳ STUB"
        print(f"   {status}  {info['name']:25s}  [{info['family']}]  "
              f"scope={info['scope']}  layer={info['layer']}")

    # ── 2. Build graph ─────────────────────────────────────────────
    print("\n🗺️  Building synthetic Kreis graph (50 nodes)...")
    graph = build_synthetic_graph(n=50, seed=42)
    print(f"   Nodes: {graph.n}")
    print(f"   Edges: {int(graph.adjacency.sum() / 2)}")
    print(f"   Avg degree: {graph.adjacency.sum(axis=1).mean():.1f}")

    # ── 3. Initial state ───────────────────────────────────────────
    print("\n📊 Creating initial state...")
    state = create_initial_state(graph)
    theta_init = state.to_vector("theta_c")
    print(f"   Mean θ_c: {np.mean(theta_init):.3f}")
    print(f"   Min  θ_c: {np.min(theta_init):.3f}")
    print(f"   Max  θ_c: {np.max(theta_init):.3f}")
    print(f"   Below θ_crit (0.35): {np.mean(theta_init < 0.35):.1%}")

    # ── 4. Configure model ─────────────────────────────────────────
    print("\n⚙️  Configuring bistable reaction-diffusion model...")
    rd = BistableReactionDiffusion(graph=graph)
    params = rd.default_params()
    print(f"   D (diffusion):    {params.global_params['D']}")
    print(f"   θ_crit (tipping): {params.global_params['theta_crit']}")
    print(f"   θ_r (bedrock):    {params.global_params['theta_r']}")
    print(f"   θ_s (capacity):   {params.global_params['theta_s']}")

    # ── 5. Indicators for initial state ────────────────────────────
    print("\n📈 Initial state indicators:")
    indicators = rd.compute_indicators(state, params)
    for k, v in indicators.items():
        if k == "vulnerability_zone":
            print(f"   {k}: {len(v)} Kreise")
        else:
            if isinstance(v, float):
                print(f"   {k}: {v:.4f}")
            else:
                print(f"   {k}: {v}")

    # ── 6. Wave analysis ───────────────────────────────────────────
    print("\n🌊 Wave analysis:")
    c = rd.estimate_wave_speed(params)
    print(f"   Theoretical wave speed: {c:.4f}")
    print(f"   Direction: {'recovery (→θ_s)' if c > 0 else 'depletion (→θ_r)'}")

    n_crit = rd.spreading_extinction_threshold(params)
    print(f"   Critical nucleus: ~{n_crit:.0f} Kreise must be simultaneously "
          f"depleted to trigger cascade")

    # ── 7. Scenarios ───────────────────────────────────────────────
    print("\n🔬 Defining scenarios...")

    baseline = Scenario(
        name="baseline",
        description="No intervention — natural dynamics only",
        t_start=2024, t_end=2035, dt=1.0,
    )

    civic_investment = Scenario(
        name="civic_investment",
        description="Targeted civic infrastructure investment lowers tipping point",
        t_start=2024, t_end=2035, dt=1.0,
        interventions={"theta_crit": 0.25},  # easier to stay in high-capacity state
    )

    austerity = Scenario(
        name="austerity",
        description="Civic funding cuts raise tipping point and reduce connectivity",
        t_start=2024, t_end=2035, dt=1.0,
        interventions={"theta_crit": 0.45, "D": 0.03},
    )

    # ── 8. Run scenarios ───────────────────────────────────────────
    print("\n🚀 Running scenarios...")
    engine = ScenarioEngine()
    engine.add_model(rd, params)

    results = engine.run(state, [baseline, civic_investment, austerity])

    for s_name, forecast in results["bistable_rd"].items():
        final_theta = forecast.states[-1].to_vector("theta_c")
        print(f"\n   📋 {s_name}:")
        print(f"      Final mean θ_c:    {np.mean(final_theta):.3f}")
        print(f"      Final min θ_c:     {np.min(final_theta):.3f}")
        print(f"      Fraction depleted: {np.mean(final_theta < 0.35):.1%}")

    # ── 9. Compare scenarios ───────────────────────────────────────
    print("\n📊 Scenario comparison (vs. baseline):")
    comparisons = engine.compare(results)
    comp = comparisons["bistable_rd"]

    for s_name, delta in comp.deltas.items():
        print(f"\n   Δ {s_name} vs baseline:")
        print(f"      Mean Δθ_c:          {delta['mean_delta']:+.4f}")
        print(f"      Best improvement:   {delta['max_improvement']:+.4f}")
        print(f"      Worst deterioration:{delta['max_deterioration']:+.4f}")
        print(f"      Kreise improved:    {delta['n_improved']}")
        print(f"      Kreise deteriorated:{delta['n_deteriorated']}")

    # ── 10. Sensitivity analysis ───────────────────────────────────
    print("\n🔧 Sensitivity analysis: varying θ_crit...")
    sens_results = engine.sensitivity_analysis(
        state, "bistable_rd", "theta_crit",
        values=[0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50],
    )

    print(f"   {'θ_crit':>8s}  {'Final mean θ':>14s}  {'Frac depleted':>14s}")
    print(f"   {'─'*8}  {'─'*14}  {'─'*14}")
    for fr in sens_results:
        theta_crit = float(fr.scenario.name.split("=")[1])
        final_theta = fr.states[-1].to_vector("theta_c")
        print(f"   {theta_crit:8.3f}  {np.mean(final_theta):14.4f}  "
              f"{np.mean(final_theta < 0.35):14.1%}")

    print("\n" + "=" * 70)
    print("  Demo complete. The DSS is ready for real CSRE data.")
    print("=" * 70)


if __name__ == "__main__":
    main()
