#!/usr/bin/env python3
"""
CSRE Decision Support System — Pipeline Runner
================================================

Calibrates models from historical data, runs standard scenarios,
and persists forecasts to the database.

Usage:
    python -m csre.dss.run_dss                    # Full pipeline
    python -m csre.dss.run_dss --calibrate-only   # Only calibrate
    python -m csre.dss.run_dss --forecast-only    # Only run forecasts (uses last params)
    python -m csre.dss.run_dss --demo             # Run synthetic demo (no DB needed)
"""

import sys
import argparse
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np


def run_demo():
    """Run the synthetic demo (no database required)."""
    from csre.dss.demo import main as demo_main
    demo_main()


def run_calibration(year_start: int = 2000, year_end: int = 2025):
    """Calibrate the bistable RD model from historical CSRE data."""
    from csre.dss.loader import load_historical_states, save_model_params
    from csre.dss.models.bistable_rd import BistableReactionDiffusion
    from csre.dss.spatial.graph import KreisGraph

    print(f"\n{'='*60}")
    print(f"DSS: Calibrating models from {year_start}–{year_end}")
    print(f"{'='*60}\n")

    # Load historical data
    print("  Loading historical system states...")
    states = load_historical_states(year_start, year_end)
    print(f"  ✓ {len(states)} years loaded")

    if not states:
        print("  ⚠ No historical data available for calibration.")
        print("    Run DRI + CSRE ingestion pipelines first.")
        return None

    for s in states:
        theta = s.to_vector("theta_c")
        valid = ~np.isnan(theta)
        print(f"    {s.year}: {s.n_kreise} Kreise, "
              f"mean θ={np.nanmean(theta[valid]):.3f}" if valid.any() else
              f"    {s.year}: {s.n_kreise} Kreise, no valid θ")

    # Build graph from state adjacency
    latest = states[-1]
    graph = None
    if latest.adjacency is not None:
        n_edges = int(latest.adjacency.sum() / 2)
        if n_edges > 0:
            from csre.dss.spatial.graph import KreisGraph
            degrees = latest.adjacency.sum(axis=1, keepdims=True)
            degrees[degrees == 0] = 1
            weights = latest.adjacency / degrees
            graph = KreisGraph(
                ags_codes=latest.ags_index,
                adjacency=latest.adjacency,
                weights=weights,
            )
            print(f"\n  Spatial graph: {graph.n} nodes, {n_edges} edges, "
                  f"avg degree {latest.adjacency.sum(axis=1).mean():.1f}")

    # Calibrate bistable RD
    print("\n  Calibrating bistable reaction-diffusion model...")
    rd = BistableReactionDiffusion(graph=graph)
    params = rd.calibrate(states)

    g = params.global_params
    print(f"    D (diffusion):    {g['D']:.4f}")
    print(f"    θ_crit (tipping): {g['theta_crit']:.4f}")
    print(f"    θ_r (bedrock):    {g['theta_r']:.4f}")
    print(f"    θ_s (capacity):   {g['theta_s']:.4f}")
    print(f"    Per-Kreis params: {len(params.per_kreis)} Kreise")

    # Save to database
    from datetime import date as dt_date
    try:
        params_id = save_model_params(
            params,
            calibrated_from=dt_date(year_start, 1, 1),
            calibrated_to=dt_date(year_end, 12, 31),
        )
        print(f"\n  ✓ Parameters saved (id={params_id})")
    except Exception as e:
        print(f"\n  ⚠ Could not save parameters: {e}")
        print("    (Run: python run_all.py --setup to create DSS tables)")
        params_id = None

    # Wave analysis
    print(f"\n  Wave analysis:")
    c = rd.estimate_wave_speed(params)
    print(f"    Speed: {c:.4f} ({'recovery' if c > 0 else 'depletion'})")
    n_crit = rd.spreading_extinction_threshold(params)
    print(f"    Critical nucleus: ~{n_crit:.0f} Kreise")

    return rd, params, params_id, states


def run_forecasts(rd=None, params=None, params_id=None, states=None):
    """Run standard scenarios and persist forecasts."""
    from csre.dss.base import Scenario
    from csre.dss.loader import (
        load_system_state, save_scenario, save_forecast,
    )
    from csre.dss.models.bistable_rd import BistableReactionDiffusion
    from csre.dss.scenarios.engine import ScenarioEngine

    print(f"\n{'='*60}")
    print(f"DSS: Running forecast scenarios")
    print(f"{'='*60}\n")

    # Load latest state as initial condition
    if states:
        initial = states[-1]
    else:
        print("  Loading latest system state...")
        initial = load_system_state()

    if initial.n_kreise == 0:
        print("  ⚠ No Kreis data available. Cannot run forecasts.")
        return

    theta = initial.to_vector("theta_c")
    valid = ~np.isnan(theta)
    print(f"  Initial state: {initial.year}, {initial.n_kreise} Kreise, "
          f"mean θ={np.nanmean(theta[valid]):.3f}" if valid.any() else
          f"  Initial state: {initial.year}, {initial.n_kreise} Kreise")

    # Set up model
    if rd is None:
        rd = BistableReactionDiffusion()
    if params is None:
        params = rd.default_params()

    t_start = initial.year
    t_end = t_start + 11  # 11-year horizon

    # Define standard scenarios
    scenarios = [
        Scenario(
            name="baseline",
            description="No intervention — natural dynamics only",
            t_start=t_start, t_end=t_end, dt=1.0,
        ),
        Scenario(
            name="civic_investment",
            description="Targeted civic infrastructure investment "
                        "(lowers θ_crit by 0.10, increases D by 20%)",
            t_start=t_start, t_end=t_end, dt=1.0,
            interventions={
                "theta_crit": max(params.global_params["theta_crit"] - 0.10, 0.10),
                "D": params.global_params["D"] * 1.2,
            },
        ),
        Scenario(
            name="austerity",
            description="Civic funding cuts raise tipping point "
                        "and reduce inter-Kreis connectivity",
            t_start=t_start, t_end=t_end, dt=1.0,
            interventions={
                "theta_crit": min(params.global_params["theta_crit"] + 0.10, 0.60),
                "D": params.global_params["D"] * 0.6,
            },
        ),
        Scenario(
            name="connectivity_boost",
            description="Increase inter-Kreis connectivity only "
                        "(transport, digital, institutional links)",
            t_start=t_start, t_end=t_end, dt=1.0,
            interventions={
                "D": params.global_params["D"] * 2.0,
            },
        ),
    ]

    # Save scenarios and run
    engine = ScenarioEngine()
    engine.add_model(rd, params)

    scenario_ids = {}
    for s in scenarios:
        try:
            sid = save_scenario(s)
            scenario_ids[s.name] = sid
        except Exception:
            scenario_ids[s.name] = None

    results = engine.run(initial, scenarios)

    # Report and persist
    for s in scenarios:
        forecast = results["bistable_rd"][s.name]
        final_theta = forecast.states[-1].to_vector("theta_c")
        valid = ~np.isnan(final_theta)

        theta_crit = params.global_params["theta_crit"]
        if "theta_crit" in s.interventions:
            theta_crit = s.interventions["theta_crit"]

        print(f"\n  📋 {s.name}:")
        print(f"     Final mean θ:    {np.nanmean(final_theta[valid]):.3f}")
        print(f"     Fraction below θ_crit: "
              f"{np.mean(final_theta[valid] < theta_crit):.1%}")

        # Save to database
        sid = scenario_ids.get(s.name)
        if sid is not None:
            try:
                run_id = save_forecast(forecast, sid, params_id)
                print(f"     ✓ Saved (run_id={run_id})")
            except Exception as e:
                print(f"     ⚠ Could not save: {e}")

    # Comparison
    print(f"\n  Scenario comparison (vs. baseline):")
    comparisons = engine.compare(results)
    comp = comparisons.get("bistable_rd")
    if comp:
        for s_name, delta in comp.deltas.items():
            print(f"    Δ {s_name}: mean={delta['mean_delta']:+.4f}, "
                  f"improved={delta['n_improved']}, "
                  f"deteriorated={delta['n_deteriorated']}")


def main():
    parser = argparse.ArgumentParser(
        description="CSRE Decision Support System — Pipeline Runner"
    )
    parser.add_argument("--calibrate-only", action="store_true",
                        help="Only calibrate models, skip forecasts")
    parser.add_argument("--forecast-only", action="store_true",
                        help="Only run forecasts using default params")
    parser.add_argument("--demo", action="store_true",
                        help="Run synthetic demo (no database needed)")
    parser.add_argument("--year-start", type=int, default=2000,
                        help="Calibration start year (default: 2000)")
    parser.add_argument("--year-end", type=int, default=2025,
                        help="Calibration end year (default: 2025)")
    args = parser.parse_args()

    print("╔══════════════════════════════════════════════════════════╗")
    print("║  CSRE Decision Support System                          ║")
    print("║  Bistable Reaction-Diffusion on Kreis Graph            ║")
    print("╚══════════════════════════════════════════════════════════╝")

    if args.demo:
        run_demo()
        return

    if args.forecast_only:
        run_forecasts()
    elif args.calibrate_only:
        run_calibration(args.year_start, args.year_end)
    else:
        result = run_calibration(args.year_start, args.year_end)
        if result:
            rd, params, params_id, states = result
            run_forecasts(rd, params, params_id, states)
        else:
            print("\n  Calibration produced no results. "
                  "Running forecasts with default parameters...")
            run_forecasts()

    print("\n╔══════════════════════════════════════════════════════════╗")
    print("║  DSS pipeline complete                                 ║")
    print("╚══════════════════════════════════════════════════════════╝")


if __name__ == "__main__":
    main()
