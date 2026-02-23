#!/usr/bin/env python3
"""
CSRE Decision Support System — Pipeline Runner
================================================

Calibrates models from historical data, runs standard scenarios,
and persists forecasts to the database.

Usage (existing — unchanged):
    python -m csre.dss.run_dss                    # Full pipeline
    python -m csre.dss.run_dss --calibrate-only   # Only calibrate
    python -m csre.dss.run_dss --forecast-only    # Only run forecasts (uses last params)
    python -m csre.dss.run_dss --demo             # Run synthetic demo (no DB needed)

Usage (proxemic path — Phase 5):
    python -m csre.dss.run_dss --proxemic         # Full pipeline with D_eff = D × κ(i)
    python -m csre.dss.run_dss --proxemic --calibrate-only
    python -m csre.dss.run_dss --proxemic --forecast-only
    python -m csre.dss.run_dss --kappa-only       # Compute/cache κ without running DSS
    python -m csre.dss.run_dss --kappa-recompute  # Force κ recomputation, then full pipeline
    python -m csre.dss.run_dss --proxemic --kappa-recompute  # Recompute κ + proxemic pipeline

When --proxemic is set, BistableReactionDiffusion is wrapped in ProxemicBistableRD,
which replaces the homogeneous scalar D with a per-Kreis effective diffusivity:

    D_eff(i) = D_base × κ(i)

where κ(i) is the proxemic conductivity modifier derived from Hall (1963) spatial
opportunity indicators (civic venue accessibility, public space per capita,
population density optimality, land-use mixing index) via OSM/Overpass.

Run Phase 5 ingestion before using --proxemic:
    python -m csre.ingestion.osm_proxemics         # populate dri.observations
    python csre/dss/models/proxemic_diffusion.py   # compute and cache κ
"""

import sys
import argparse
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np


# ─────────────────────────────────────────────────────────────────────
# DEMO
# ─────────────────────────────────────────────────────────────────────

def run_demo():
    """Run the synthetic demo (no database required)."""
    from csre.dss.demo import main as demo_main
    demo_main()


# ─────────────────────────────────────────────────────────────────────
# KAPPA — load or recompute proxemic diffusion modifier
# ─────────────────────────────────────────────────────────────────────

def run_kappa(recompute: bool = False) -> "ProxemicDiffusionModifier":
    """
    Load (or recompute) the proxemic conductivity modifier κ(i).

    Steps
    -----
    1. If recompute=True (or today's cache is absent), read raw proxemic
       indicators from dri.v_proxemic_indicators, compute all four κ
       components, and write results to dri.proxemic_diffusion_params.
    2. If recompute=False and a cache exists for today, load it directly.

    Returns
    -------
    ProxemicDiffusionModifier
        Ready to use with ProxemicBistableRD or as a standalone analyser.
        Falls back to a neutral modifier (κ = 1.0 for all Kreise) if the
        proxemic indicator views are empty — this is the Phase 5 pre-
        ingestion state and allows the pipeline to run without error.

    Prerequisites
    -------------
    - sql/006_proxemics_fix.sql applied
    - csre.ingestion.osm_proxemics executed (populates dri.observations)
    """
    from csre.dss.models.proxemic_diffusion import ProxemicDiffusionModifier

    print(f"\n{'─'*60}")
    print("DSS: Loading proxemic diffusion modifier κ(i)")
    print(f"{'─'*60}")

    modifier = ProxemicDiffusionModifier.from_database(
        use_cached=not recompute,
        model_version="proxemic_v1",
    )

    stats = modifier.summary()
    n = stats.get("n", 0)

    if n == 0:
        print("  ⚠  No proxemic indicator data found in database.")
        print("     κ = 1.0 (neutral) will be used for all Kreise.")
        print("     Run Phase 5 ingestion to enable spatial diffusion weighting:")
        print("       python -m csre.ingestion.osm_proxemics")
    else:
        print(f"  ✓  {n} Kreise with κ values")
        print(f"     mean = {stats['mean']:.4f}  "
              f"std = {stats['std']:.4f}  "
              f"[{stats['min']:.3f}, {stats['max']:.3f}]")
        print(f"     Enhanced  (κ > 1.1): {stats['n_enhanced']:>4d} Kreise "
              f"({stats['n_enhanced']/n:.0%})")
        print(f"     Suppressed(κ < 0.8): {stats['n_suppressed']:>4d} Kreise "
              f"({stats['n_suppressed']/n:.0%})")

        # Top 5 most suppressed — useful for policy targeting
        suppressed = modifier.bottom_n(5)
        if suppressed:
            print("\n     Most suppressed (lowest κ — limited civic signal propagation):")
            for rec in suppressed:
                print(f"       {rec.ags_code}  κ={rec.kappa:.3f}  "
                      f"access={rec.kappa_access:.2f}  "
                      f"space={rec.kappa_space:.2f}  "
                      f"density={rec.kappa_density:.2f}  "
                      f"mix={rec.kappa_mix:.2f}")

    return modifier


# ─────────────────────────────────────────────────────────────────────
# CALIBRATION
# ─────────────────────────────────────────────────────────────────────

def run_calibration(
    year_start: int = 2000,
    year_end: int = 2025,
    proxemic: bool = False,
    modifier=None,
):
    """
    Calibrate the bistable RD model from historical CSRE data.

    Parameters
    ----------
    year_start, year_end : int
        Calibration window.
    proxemic : bool
        If True, wrap the calibrated model in ProxemicBistableRD so that
        D_eff(i) = D_base × κ(i) is used during the calibration step.
        Note: the calibrated scalar D parameters are identical whether or
        not proxemic is set — the κ modifier is applied on top after
        calibration. This is intentional: D is calibrated against the
        observed system-level dynamics; κ then redistributes that coupling
        spatially.
    modifier : ProxemicDiffusionModifier, optional
        Pre-loaded modifier. If None and proxemic=True, loaded from DB.

    Returns
    -------
    tuple (model, params, params_id, states)
        model is ProxemicBistableRD if proxemic=True, else BistableReactionDiffusion.
    """
    from csre.dss.loader import load_historical_states, save_model_params
    from csre.dss.models.bistable_rd import BistableReactionDiffusion
    from csre.dss.spatial.graph import KreisGraph

    label = "PROXEMIC" if proxemic else "STANDARD"
    print(f"\n{'='*60}")
    print(f"DSS: Calibrating models [{label}] from {year_start}–{year_end}")
    print(f"{'='*60}\n")

    # ── Load historical states ──────────────────────────────────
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

    # ── Build spatial graph ─────────────────────────────────────
    latest = states[-1]
    graph = None
    if latest.adjacency is not None:
        n_edges = int(latest.adjacency.sum() / 2)
        if n_edges > 0:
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

    # ── Calibrate bistable RD (always with base model) ──────────
    # κ is a spatial modifier on top of calibrated D — we calibrate
    # against system-level dynamics using the standard model first.
    print("\n  Calibrating bistable reaction-diffusion model...")
    base_rd = BistableReactionDiffusion(graph=graph)
    params = base_rd.calibrate(states)

    g = params.global_params
    print(f"    D (diffusion):    {g['D']:.4f}")
    print(f"    θ_crit (tipping): {g['theta_crit']:.4f}")
    print(f"    θ_r (bedrock):    {g['theta_r']:.4f}")
    print(f"    θ_s (capacity):   {g['theta_s']:.4f}")
    print(f"    Per-Kreis params: {len(params.per_kreis)} Kreise")

    # ── Wave analysis (base model) ──────────────────────────────
    print(f"\n  Wave analysis (base model):")
    c_base = base_rd.estimate_wave_speed(params)
    n_crit = base_rd.spreading_extinction_threshold(params)
    print(f"    Speed: {c_base:.4f} ({'recovery' if c_base > 0 else 'depletion'})")
    print(f"    Critical nucleus: ~{n_crit:.0f} Kreise")

    # ── Optionally wrap in ProxemicBistableRD ───────────────────
    if proxemic:
        if modifier is None:
            modifier = run_kappa(recompute=False)
        from csre.dss.models.proxemic_diffusion import ProxemicBistableRD
        rd = ProxemicBistableRD(graph=graph, modifier=modifier)
        print(f"\n  Wrapped in ProxemicBistableRD")
        print(f"    κ range applied: "
              f"[{modifier.summary().get('min', 1.0):.3f}, "
              f"{modifier.summary().get('max', 1.0):.3f}]")
        print(f"    D_eff range: "
              f"[{g['D'] * modifier.summary().get('min', 1.0):.5f}, "
              f"{g['D'] * modifier.summary().get('max', 1.0):.5f}]")
    else:
        rd = base_rd

    # ── Save parameters ─────────────────────────────────────────
    from datetime import date as dt_date
    # Tag model_name to distinguish proxemic runs in the DB
    model_name = "proxemic_bistable_rd" if proxemic else "bistable_rd"
    try:
        params_id = save_model_params(
            params,
            calibrated_from=dt_date(year_start, 1, 1),
            calibrated_to=dt_date(year_end, 12, 31),
            model_name_override=model_name,
        )
        print(f"\n  ✓ Parameters saved (id={params_id}, model={model_name})")
    except TypeError:
        # save_model_params may not yet accept model_name_override —
        # fall back to the base signature without that kwarg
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
    except Exception as e:
        print(f"\n  ⚠ Could not save parameters: {e}")
        print("    (Run: python run_all.py --setup to create DSS tables)")
        params_id = None

    return rd, params, params_id, states


# ─────────────────────────────────────────────────────────────────────
# FORECASTING
# ─────────────────────────────────────────────────────────────────────

def run_forecasts(
    rd=None,
    params=None,
    params_id=None,
    states=None,
    proxemic: bool = False,
    modifier=None,
):
    """
    Run standard scenarios and persist forecasts to the database.

    Parameters
    ----------
    rd : model instance, optional
        Pre-calibrated model. If None, BistableReactionDiffusion (or
        ProxemicBistableRD if proxemic=True) is instantiated with
        default parameters.
    params, params_id, states : optional
        Forwarded from run_calibration().
    proxemic : bool
        If True and rd is None, wraps a fresh BistableReactionDiffusion
        in ProxemicBistableRD before running scenarios.
    modifier : ProxemicDiffusionModifier, optional
        Required when proxemic=True and rd is None. Loaded from DB if
        not supplied.
    """
    from csre.dss.base import Scenario
    from csre.dss.loader import (
        load_system_state, save_scenario, save_forecast,
    )
    from csre.dss.models.bistable_rd import BistableReactionDiffusion
    from csre.dss.scenarios.engine import ScenarioEngine

    label = "PROXEMIC" if proxemic else "STANDARD"
    print(f"\n{'='*60}")
    print(f"DSS: Running forecast scenarios [{label}]")
    print(f"{'='*60}\n")

    # ── Initial state ───────────────────────────────────────────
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

    # ── Set up model ────────────────────────────────────────────
    if rd is None:
        base_rd = BistableReactionDiffusion()
        if proxemic:
            if modifier is None:
                modifier = run_kappa(recompute=False)
            from csre.dss.models.proxemic_diffusion import ProxemicBistableRD
            rd = ProxemicBistableRD(graph=None, modifier=modifier)
            print(f"  Using ProxemicBistableRD (κ neutral={modifier.summary()['n']==0})")
        else:
            rd = base_rd
    if params is None:
        params = rd.default_params()

    # ── Log κ diagnostic when proxemic ─────────────────────────
    if proxemic and modifier is not None:
        kappa_vec = modifier.compute_kappa_vector(initial.ags_index)
        kappa_valid = kappa_vec[~np.isnan(kappa_vec)]
        if len(kappa_valid) > 0:
            D_base = params.global_params.get("D", 0.05)
            print(f"\n  Proxemic D_eff statistics:")
            print(f"    κ  — mean={kappa_valid.mean():.4f}  "
                  f"std={kappa_valid.std():.4f}  "
                  f"[{kappa_valid.min():.3f}, {kappa_valid.max():.3f}]")
            print(f"    D_eff — mean={D_base*kappa_valid.mean():.5f}  "
                  f"[{D_base*kappa_valid.min():.5f}, "
                  f"{D_base*kappa_valid.max():.5f}]")

    t_start = initial.year
    t_end = t_start + 11  # 11-year horizon

    # ── Define standard scenarios ───────────────────────────────
    # Scenario parameters are identical regardless of proxemic mode —
    # the κ modifier operates inside the step() function and is
    # transparent to the scenario definitions.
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

    # ── When proxemic, add a spatial_equity scenario ────────────
    # Simulates targeted investment in the most κ-suppressed Kreise —
    # raising their effective D to the system mean. This is only
    # meaningful with the proxemic model.
    if proxemic and modifier is not None:
        kappa_mean = modifier.summary().get("mean", 1.0)
        suppressed = modifier.bottom_n(n=50)
        if suppressed:
            # Override θ_crit downward for suppressed Kreise only,
            # simulating targeted spatial-opportunity investment.
            # Encode as a global θ_crit reduction (simplified) since
            # per-Kreis θ_crit is not yet in the scenario contract.
            scenarios.append(Scenario(
                name="spatial_equity",
                description=(
                    "Targeted investment in spatially isolated Kreise "
                    f"({len(suppressed)} most κ-suppressed districts). "
                    "Modelled as a system-wide θ_crit reduction of 0.05 "
                    "plus connectivity boost for suppressed Kreise."
                ),
                t_start=t_start, t_end=t_end, dt=1.0,
                interventions={
                    "theta_crit": max(params.global_params["theta_crit"] - 0.05, 0.10),
                    "D": params.global_params["D"] * 1.5,
                },
            ))
            print(f"\n  Added spatial_equity scenario "
                  f"({len(suppressed)} target Kreise, κ < {suppressed[-1].kappa:.2f})")

    # ── Save scenarios ──────────────────────────────────────────
    engine = ScenarioEngine()
    engine.add_model(rd, params)

    scenario_ids = {}
    for s in scenarios:
        try:
            sid = save_scenario(s)
            scenario_ids[s.name] = sid
        except Exception:
            scenario_ids[s.name] = None

    # ── Run ─────────────────────────────────────────────────────
    results = engine.run(initial, scenarios)

    # ── Report and persist ──────────────────────────────────────
    model_key = rd.name if hasattr(rd, "name") else "bistable_rd"

    for s in scenarios:
        forecast = results[model_key][s.name]
        final_theta = forecast.states[-1].to_vector("theta_c")
        valid = ~np.isnan(final_theta)

        theta_crit = params.global_params["theta_crit"]
        if "theta_crit" in s.interventions:
            theta_crit = s.interventions["theta_crit"]

        print(f"\n  📋 {s.name}:")
        print(f"     Final mean θ:          {np.nanmean(final_theta[valid]):.3f}")
        print(f"     Fraction below θ_crit: "
              f"{np.mean(final_theta[valid] < theta_crit):.1%}")

        # Per-Kreis κ impact (proxemic only)
        if proxemic and modifier is not None and len(final_theta[valid]) > 0:
            kappa_vec = modifier.compute_kappa_vector(
                [ags for ags in initial.ags_index
                 if not np.isnan(initial.kreise[ags].theta_c)]
            )
            if len(kappa_vec) == len(final_theta[valid]):
                high_k = final_theta[valid][kappa_vec > 1.1]
                low_k  = final_theta[valid][kappa_vec < 0.8]
                if len(high_k) > 0 and len(low_k) > 0:
                    print(f"     High-κ Kreise mean θ:  {high_k.mean():.3f} "
                          f"(n={len(high_k)})")
                    print(f"     Low-κ  Kreise mean θ:  {low_k.mean():.3f} "
                          f"(n={len(low_k)})")

        # Save to database
        sid = scenario_ids.get(s.name)
        if sid is not None:
            try:
                run_id = save_forecast(forecast, sid, params_id)
                print(f"     ✓ Saved (run_id={run_id})")
            except Exception as e:
                print(f"     ⚠ Could not save: {e}")

    # ── Comparison vs baseline ──────────────────────────────────
    print(f"\n  Scenario comparison (vs. baseline):")
    comparisons = engine.compare(results)
    comp = comparisons.get(model_key)
    if comp:
        for s_name, delta in comp.deltas.items():
            print(f"    Δ {s_name}: mean={delta['mean_delta']:+.4f}, "
                  f"improved={delta['n_improved']}, "
                  f"deteriorated={delta['n_deteriorated']}")


# ─────────────────────────────────────────────────────────────────────
# ENTRYPOINT
# ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="CSRE Decision Support System — Pipeline Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  Standard pipeline (unchanged):
    python -m csre.dss.run_dss
    python -m csre.dss.run_dss --calibrate-only
    python -m csre.dss.run_dss --forecast-only

  Proxemic pipeline (requires Phase 5 OSM ingestion):
    python -m csre.dss.run_dss --proxemic
    python -m csre.dss.run_dss --proxemic --calibrate-only
    python -m csre.dss.run_dss --proxemic --forecast-only

  κ management:
    python -m csre.dss.run_dss --kappa-only            # compute/cache κ only
    python -m csre.dss.run_dss --kappa-recompute        # recompute κ, then full pipeline
    python -m csre.dss.run_dss --proxemic --kappa-recompute
        """,
    )

    # ── Existing flags (unchanged) ──────────────────────────────
    parser.add_argument(
        "--calibrate-only", action="store_true",
        help="Only calibrate models, skip forecasts",
    )
    parser.add_argument(
        "--forecast-only", action="store_true",
        help="Only run forecasts using default params",
    )
    parser.add_argument(
        "--demo", action="store_true",
        help="Run synthetic demo (no database needed)",
    )
    parser.add_argument(
        "--year-start", type=int, default=2000,
        help="Calibration start year (default: 2000)",
    )
    parser.add_argument(
        "--year-end", type=int, default=2025,
        help="Calibration end year (default: 2025)",
    )

    # ── Proxemic flags ──────────────────────────────────────────
    parser.add_argument(
        "--proxemic", action="store_true",
        help=(
            "Enable proxemic diffusion modifier: D_eff(i) = D_base × κ(i). "
            "Requires Phase 5 OSM ingestion and sql/006_proxemics_fix.sql."
        ),
    )
    parser.add_argument(
        "--kappa-only", action="store_true",
        help="Compute/cache κ(i) for all Kreise without running the DSS pipeline.",
    )
    parser.add_argument(
        "--kappa-recompute", action="store_true",
        help=(
            "Force κ recomputation from raw OSM indicators "
            "(ignores today's cache in dri.proxemic_diffusion_params)."
        ),
    )

    args = parser.parse_args()

    print("╔══════════════════════════════════════════════════════════╗")
    print("║  CSRE Decision Support System                          ║")
    print("║  Bistable Reaction-Diffusion on Kreis Graph            ║")
    if args.proxemic or args.kappa_only or args.kappa_recompute:
        print("║  ⊕ Proxemic D_eff = D_base × κ(i)  [Hall 1963]        ║")
    print("╚══════════════════════════════════════════════════════════╝")

    # ── Short-circuit: demo ─────────────────────────────────────
    if args.demo:
        run_demo()
        return

    # ── Short-circuit: kappa-only ───────────────────────────────
    if args.kappa_only:
        run_kappa(recompute=True)
        print("\n  ✓ κ computation complete.")
        print("    Use --proxemic to run the full DSS pipeline with κ weighting.")
        return

    # ── Pre-load κ modifier when proxemic is requested ──────────
    # Load once here and pass to both calibration and forecasting so
    # the same modifier instance is used throughout — avoids a second
    # DB round-trip and ensures consistency.
    modifier = None
    if args.proxemic or args.kappa_recompute:
        modifier = run_kappa(recompute=args.kappa_recompute)

    # ── Main pipeline branches ──────────────────────────────────
    if args.forecast_only:
        run_forecasts(
            proxemic=args.proxemic,
            modifier=modifier,
        )

    elif args.calibrate_only:
        run_calibration(
            args.year_start,
            args.year_end,
            proxemic=args.proxemic,
            modifier=modifier,
        )

    else:
        # Full pipeline: calibrate → forecast
        result = run_calibration(
            args.year_start,
            args.year_end,
            proxemic=args.proxemic,
            modifier=modifier,
        )
        if result:
            rd, params, params_id, states = result
            run_forecasts(
                rd=rd,
                params=params,
                params_id=params_id,
                states=states,
                proxemic=args.proxemic,
                modifier=modifier,
            )
        else:
            print("\n  Calibration produced no results. "
                  "Running forecasts with default parameters...")
            run_forecasts(
                proxemic=args.proxemic,
                modifier=modifier,
            )

    print("\n╔══════════════════════════════════════════════════════════╗")
    print("║  DSS pipeline complete                                 ║")
    print("╚══════════════════════════════════════════════════════════╝")


if __name__ == "__main__":
    main()
