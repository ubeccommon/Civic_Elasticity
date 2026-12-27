"""
CSRE Pipeline Orchestrator.

Usage:
    python -m csre.run_csre                     # Phases 1 and 2, score, yearly CEI, Kreis panel, turnout panel
    python -m csre.run_csre --migrate           # Schema migration only (004)
    python -m csre.run_csre --migrate-proxemics # Phase 5 schema migration (006)
    python -m csre.run_csre --phase1            # Derive INKAR proxies
    python -m csre.run_csre --phase2            # Bundestag elections per Kreis and Land
    python -m csre.run_csre --phase3            # Vereinsregister ingestion
    python -m csre.run_csre --phase4            # Enrichment sources (FWS, BB, media)
    python -m csre.run_csre --phase4a           # Freiwilligensurvey only
    python -m csre.run_csre --phase4b           # Bürgerbegehren only
    python -m csre.run_csre --phase4c           # Local media density only
    python -m csre.run_csre --phase5            # OSM proxemics ingestion (Phase 5)
    python -m csre.run_csre --phase5 --dry-run  # Smoke-test Phase 5 without DB writes
    python -m csre.run_csre --phase5 --ags 05315  # Single Kreis (Köln) smoke test
    python -m csre.run_csre --phase5 --kappa    # Ingest + compute κ diffusion modifier
    python -m csre.run_csre --kappa             # Compute/refresh κ from existing OSM data
    python -m csre.run_csre --score             # Normalize + compute CEI
    python -m csre.run_csre --yearly            # Yearly CEI 2017-2023 (INKAR indicators)
    python -m csre.run_csre --panel             # Kreis panel on fixed scales (needs sql/010)
    python -m csre.run_csre --turnout           # Turnout per Kreis and election (needs sql/011 and data/gerda/)
    python -m csre.run_csre --backtest          # Backtest with baselines (needs sql/012 and both panels; not in the full run)
    python -m csre.run_csre --shocks            # Economic shock response (needs sql/013 and both panels; not in the full run)
    python -m csre.run_csre --weights 0.4 0.3 0.3  # Custom dimension weights

Phase 5 ingests three OSM/Overpass-derived spatial opportunity indicators at
Kreis level, grounding the Bridging Capital dimension in Hall's (1963)
proxemics theory:
    prox_civic_accessibility     mean network walking distance to civic venue (km)
    prox_public_space_pc         public open space per 1,000 inhabitants (ha)
    prox_mixed_use_index         normalised Shannon entropy of land-use classes

These feed the proxemic conductivity modifier κ(i) used by the bistable
reaction-diffusion DSS model: D_eff(i) = D_base × κ(i).

Prerequisites for --phase5:
    pip install osmnx networkx geopandas shapely pyproj --break-system-packages
    psql -d democratic_resilience -f sql/006_proxemics_fix.sql
"""
import sys
import time
import argparse
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent.parent))


# ─────────────────────────────────────────────────────────────────────
# MIGRATION HELPERS
# ─────────────────────────────────────────────────────────────────────

def run_migration():
    """Apply the 004_civic_elasticity.sql schema migration."""
    from utils.db import get_connection

    sql_path = Path(__file__).parent / "sql" / "004_civic_elasticity.sql"
    if not sql_path.exists():
        sql_path = Path(__file__).parent.parent / "sql" / "004_civic_elasticity.sql"
    if not sql_path.exists():
        print(f"  ✗ Migration file not found: {sql_path}")
        return False

    print(f"  Applying {sql_path.name} ...")
    sql = sql_path.read_text()

    # Strip psql meta-commands (\echo, \d, etc.) — CLI-only, invalid in psycopg2
    clean_lines = [
        line for line in sql.splitlines()
        if not line.lstrip().startswith("\\")
    ]
    sql = "\n".join(clean_lines)

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(sql)
        conn.commit()
        cur.close()

    print("  ✓ Schema migration applied")
    return True


def run_migration_proxemics():
    """Apply the 006_proxemics_fix.sql schema migration (Phase 5)."""
    from utils.db import get_connection

    # Search order: csre/sql/, project-level sql/
    candidates = [
        Path(__file__).parent / "sql" / "006_proxemics_fix.sql",
        Path(__file__).parent.parent / "sql" / "006_proxemics_fix.sql",
        Path(__file__).parent / "sql" / "006_proxemics.sql",
        Path(__file__).parent.parent / "sql" / "006_proxemics.sql",
    ]
    sql_path = next((p for p in candidates if p.exists()), None)

    if sql_path is None:
        print("  ✗ Proxemics migration file not found.")
        print("    Expected: sql/006_proxemics_fix.sql")
        print("    Generate it from the CSRE Proxemics Implementation Plan.")
        return False

    print(f"  Applying {sql_path.name} ...")
    sql = sql_path.read_text()

    # Strip psql meta-commands (\echo, \d, \dt, etc.) — these are CLI-only
    # and raise a SyntaxError when executed through psycopg2.
    clean_lines = [
        line for line in sql.splitlines()
        if not line.lstrip().startswith("\\")
    ]
    sql = "\n".join(clean_lines)

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(sql)
        conn.commit()
        cur.close()

    print("  ✓ Proxemics schema migration applied")
    return True


# ─────────────────────────────────────────────────────────────────────
# SCORING HELPERS
# ─────────────────────────────────────────────────────────────────────

def run_normalization(method="rank"):
    """Run the existing scoring pipeline to normalize elasticity indicators."""
    try:
        from models.scoring import normalize_all_indicators
        print(f"\n  Running normalization for elasticity indicators (method={method}) ...")
        normalize_all_indicators(method=method)
        print("  ✓ Normalization complete")
        return True
    except ImportError:
        print("  ⚠ models.scoring not found — normalize manually")
        return False
    except Exception as e:
        print(f"  ⚠ Normalization error: {e}")
        return False


# ─────────────────────────────────────────────────────────────────────
# PHASE 5 — OSM PROXEMICS
# ─────────────────────────────────────────────────────────────────────

def run_phase5(
    dry_run: bool = False,
    ags_filter: str = None,
    overpass_url: str = "https://overpass-api.de/api/",
    obs_year: int = 2024,
    pause: float = 10.0,
) -> bool:
    """
    Phase 5 — OSM proxemics ingestion.

    Fetches three spatial opportunity indicators for every Kreis via the
    Overpass API and writes them to dri.observations:
        prox_civic_accessibility   (negative direction — lower = better)
        prox_public_space_pc       (positive direction)
        prox_mixed_use_index       (positive direction)

    Parameters
    ----------
    dry_run : bool
        If True, compute indicators but do not write to the database.
        Useful for verifying OSM coverage and value ranges.
    ags_filter : str, optional
        Restrict to a single Kreis AGS code (smoke-test mode).
    overpass_url : str
        Overpass API endpoint. Override with a local mirror for bulk runs
        to avoid rate-limiting (~4.5 h for all 400 Kreise via public API).
    obs_year : int
        Year to stamp on observations (OSM data is effectively current).
    pause : float
        Seconds to sleep between Kreis Overpass requests.

    Returns
    -------
    bool  True on success, False if the module could not be imported.
    """
    try:
        from csre.ingestion.osm_proxemics import ingest_osm_proxemics
    except ImportError as e:
        print(f"  ✗ osm_proxemics module not available: {e}")
        print("    Install dependencies:")
        print("      pip install osmnx networkx geopandas shapely pyproj "
              "--break-system-packages")
        return False

    ingest_osm_proxemics(
        ags_filter=ags_filter,
        dry_run=dry_run,
        overpass_url=overpass_url,
        obs_year=obs_year,
        pause_between=pause,
    )
    return True


def run_kappa(recompute: bool = False) -> bool:
    """
    Compute (or refresh) the proxemic conductivity modifier κ(i).

    Reads from dri.v_proxemic_indicators (populated by Phase 5), computes
    the four-component weighted geometric mean per Kreis, and caches results
    in dri.proxemic_diffusion_params.

    Safe to call before Phase 5 has run — will print a warning and return
    True (neutral κ = 1.0 for all Kreise is the graceful fallback).

    Parameters
    ----------
    recompute : bool
        If True, ignore today's cache and recompute from raw indicators.

    Returns
    -------
    bool  True on success, False if the module is not available.
    """
    try:
        from csre.dss.models.proxemic_diffusion import ProxemicDiffusionModifier
    except ImportError as e:
        print(f"  ✗ proxemic_diffusion module not available: {e}")
        return False

    print(f"\n  Computing proxemic κ(i) "
          f"({'recomputing' if recompute else 'loading cached'}) ...")

    modifier = ProxemicDiffusionModifier.from_database(
        use_cached=not recompute,
        model_version="proxemic_v1",
    )

    stats = modifier.summary()
    n = stats.get("n", 0)

    if n == 0:
        print("  ⚠  No proxemic indicator data — κ = 1.0 (neutral) for all Kreise.")
        print("     Run --phase5 first to populate OSM indicators.")
    else:
        print(f"  ✓  κ computed for {n} Kreise")
        print(f"     mean={stats['mean']:.4f}  std={stats['std']:.4f}  "
              f"[{stats['min']:.3f}, {stats['max']:.3f}]")
        print(f"     Enhanced  (κ > 1.1): {stats['n_enhanced']:>4d}  "
              f"Suppressed (κ < 0.8): {stats['n_suppressed']:>4d}")

    return True


# ─────────────────────────────────────────────────────────────────────
# FULL PIPELINE
# ─────────────────────────────────────────────────────────────────────

def run_csre_pipeline(
    phase1=True,
    phase2=True,
    phase3=False,
    phase4=False,
    phase4a=False,
    phase4b=False,
    phase4c=False,
    phase5=False,
    score=True,
    weights=None,
    migrate=True,
    migrate_proxemics=False,
    norm_method="rank",
    # Phase 5 options
    phase5_dry_run=False,
    phase5_ags=None,
    phase5_overpass_url="https://overpass-api.de/api/",
    phase5_obs_year=2024,
    phase5_pause=10.0,
    kappa=False,
    kappa_recompute=False,
    yearly=True,
    panel=True,
    turnout=True,
):
    """Run the full CSRE pipeline."""
    print("\n" + "=" * 60)
    print("CSRE — Civic Society Resilience & Elasticity Pipeline")
    print("=" * 60)
    t0 = time.time()

    # Step 1: Schema migration (004)
    if migrate:
        print("\n── Step 1: Schema migration (004) ──")
        run_migration()

    # Step 1b: Schema migration (006 proxemics) — only if explicitly requested
    # or phase5 is active (needs the views/table before ingestion)
    if migrate_proxemics or phase5:
        print("\n── Step 1b: Schema migration (006 proxemics) ──")
        run_migration_proxemics()

    # Step 2: Phase 1 — derive elasticity proxies from INKAR
    if phase1:
        print("\n── Step 2: Phase 1 — INKAR proxy derivation ──")
        from csre.ingestion.phase1_proxies import ingest_phase1
        ingest_phase1()

    # Step 3: Phase 2 — Bundestag elections per Kreis and Land
    if phase2:
        print("\n── Step 3: Phase 2 — Bundestag elections ──")
        from csre.ingestion.bundeswahlleiter_kreis import ingest_bundeswahlleiter_kreis
        ingest_bundeswahlleiter_kreis()

    # Step 3b: Phase 3 — Vereinsregister
    if phase3:
        print("\n── Step 3b: Phase 3 — Vereinsregister ──")
        try:
            from csre.ingestion.vereinsregister import main as run_vereinsregister
            run_vereinsregister()
        except ImportError as e:
            print(f"  ⚠ vereinsregister module not available: {e}")
        except Exception as e:
            print(f"  ⚠ Phase 3 error: {e}")

    # Step 3c–e: Phase 4 — enrichment sources
    if phase4 or phase4a:
        print("\n── Step 3c: Phase 4a — Freiwilligensurvey ──")
        try:
            from csre.ingestion.freiwilligensurvey import ingest_freiwilligensurvey
            ingest_freiwilligensurvey()
        except ImportError as e:
            print(f"  ⚠ freiwilligensurvey module not available: {e}")
        except Exception as e:
            print(f"  ⚠ Phase 4a error: {e}")

    if phase4 or phase4b:
        print("\n── Step 3d: Phase 4b — Bürgerbegehren ──")
        try:
            from csre.ingestion.buergerbegehren import ingest_buergerbegehren
            ingest_buergerbegehren()
        except ImportError as e:
            print(f"  ⚠ buergerbegehren module not available: {e}")
        except Exception as e:
            print(f"  ⚠ Phase 4b error: {e}")

    if phase4 or phase4c:
        print("\n── Step 3e: Phase 4c — Local Media Density ──")
        try:
            from csre.ingestion.local_media import ingest_local_media
            ingest_local_media()
        except ImportError as e:
            print(f"  ⚠ local_media module not available: {e}")
        except Exception as e:
            print(f"  ⚠ Phase 4c error: {e}")

    # Step 3f: Phase 5 — OSM proxemics
    if phase5:
        label = " (DRY RUN)" if phase5_dry_run else ""
        ags_label = f" — Kreis {phase5_ags}" if phase5_ags else ""
        print(f"\n── Step 3f: Phase 5 — OSM Proxemics{label}{ags_label} ──")
        run_phase5(
            dry_run=phase5_dry_run,
            ags_filter=phase5_ags,
            overpass_url=phase5_overpass_url,
            obs_year=phase5_obs_year,
            pause=phase5_pause,
        )

    # Step 3g: κ computation (after Phase 5, or standalone refresh)
    if kappa or (phase5 and not phase5_dry_run):
        print("\n── Step 3g: Proxemic κ diffusion modifier ──")
        run_kappa(recompute=kappa_recompute or phase5)

    # Step 4: Normalize elasticity indicators
    if score:
        print("\n── Step 4: Normalization ──")
        run_normalization(method=norm_method)

    # Step 5: Compute CEI
    if score:
        print("\n── Step 5: CEI computation ──")
        from csre.models.scoring_cei import compute_cei
        w = None
        if weights:
            w = {
                "assoc_regen":      weights[0],
                "bridging_capital": weights[1],
                "norm_renego":      weights[2],
            }
        compute_cei(w, normalization=norm_method)

    # Step 6: Yearly CEI
    if yearly:
        print("\n── Step 6: Yearly CEI ──")
        from csre.models.cei_yearly import compute_cei_yearly
        compute_cei_yearly()

    # Step 7: Kreis panel on fixed scales
    if panel:
        print("\n── Step 7: Kreis panel ──")
        from csre.models.panel import compute_panel
        compute_panel()

    # Step 8: Turnout per Kreis and election. The files are downloaded by hand
    if turnout:
        print("\n── Step 8: Turnout panel ──")
        from csre.ingestion.turnout_panel import gerda_dir, load_turnout
        if gerda_dir().is_dir():
            load_turnout()
        else:
            print(f"  – skipped, no folder {gerda_dir()} (see csre/ingestion/turnout_panel.py)")

    elapsed = time.time() - t0
    print(f"\n{'='*60}")
    print(f"CSRE pipeline completed in {elapsed:.1f}s")
    print(f"{'='*60}")


# ─────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="CSRE Pipeline Orchestrator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  Full pipeline (phases 1 + score):
    python -m csre.run_csre

  Phase 5 smoke test (single Kreis, no DB writes):
    python -m csre.run_csre --phase5 --ags 05315 --dry-run

  Phase 5 full ingest via local Overpass mirror:
    python -m csre.run_csre --phase5 --overpass-url http://overpass.local/api/ --pause 5

  Phase 5 + κ computation in one step:
    python -m csre.run_csre --phase5 --kappa

  Refresh κ from existing OSM data (no re-ingestion):
    python -m csre.run_csre --kappa

  Re-score CEI with proxemic indicators now included:
    python -m csre.run_csre --score
        """,
    )

    # ── Existing flags (unchanged) ──────────────────────────────
    parser.add_argument("--migrate", action="store_true",
                        help="Run schema migration (004) only")
    parser.add_argument("--phase1", action="store_true",
                        help="Run Phase 1 (INKAR proxy derivation) only")
    parser.add_argument("--phase2", action="store_true",
                        help="Run Phase 2 (Bundestag elections per Kreis and Land) only")
    parser.add_argument("--phase3", action="store_true",
                        help="Run Phase 3 (Vereinsregister) only")
    parser.add_argument("--phase4", action="store_true",
                        help="Run Phase 4 (all enrichment sources)")
    parser.add_argument("--phase4a", action="store_true",
                        help="Run Phase 4a (Freiwilligensurvey) only")
    parser.add_argument("--phase4b", action="store_true",
                        help="Run Phase 4b (Bürgerbegehren) only")
    parser.add_argument("--phase4c", action="store_true",
                        help="Run Phase 4c (Local media density) only")
    parser.add_argument("--score", action="store_true",
                        help="Run normalization + CEI scoring only")
    parser.add_argument("--yearly", action="store_true",
                        help="Compute the yearly CEI (dri.cei_kreis_yearly) only")
    parser.add_argument("--panel", action="store_true",
                        help="Rebuild the Kreis panel on fixed scales (dri.kreis_panel) only")
    parser.add_argument("--turnout", action="store_true",
                        help="Rebuild turnout per Kreis and election (dri.turnout_panel) only")
    parser.add_argument("--backtest", action="store_true",
                        help="Backtest of forecasts per Kreis with baselines (dri.backtest_*) only")
    parser.add_argument("--shocks", action="store_true",
                        help="Economic shock response of 2009 and COVID-19 (dri.shock_*) only")
    parser.add_argument("--weights", nargs=3, type=float, default=None,
                        metavar=("AR", "BC", "NR"),
                        help="CEI dimension weights "
                             "(assoc_regen bridging_capital norm_renego)")
    parser.add_argument("--norm-method", choices=["rank", "minmax", "zscore"],
                        default="rank", dest="norm_method",
                        help="Normalization method (default: rank)")

    # ── Phase 5 flags ───────────────────────────────────────────
    parser.add_argument("--phase5", action="store_true",
                        help="Run Phase 5 (OSM proxemics ingestion)")
    parser.add_argument("--migrate-proxemics", action="store_true",
                        dest="migrate_proxemics",
                        help="Apply 006_proxemics_fix.sql migration only")
    parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="Phase 5: compute indicators without DB writes "
                             "(requires --phase5)")
    parser.add_argument("--ags", type=str, default=None,
                        help="Phase 5: restrict to a single Kreis AGS code "
                             "(e.g. 05315 for Köln). Requires --phase5.")
    parser.add_argument("--overpass-url", type=str,
                        default="https://overpass-api.de/api/",
                        dest="overpass_url",
                        help="Overpass API endpoint for Phase 5 "
                             "(default: public API; use local mirror for bulk runs)")
    parser.add_argument("--obs-year", type=int, default=2024, dest="obs_year",
                        help="Phase 5: observation year stamp (default: 2024)")
    parser.add_argument("--pause", type=float, default=10.0,
                        help="Phase 5: seconds to sleep between Kreis requests "
                             "(default: 10)")
    parser.add_argument("--kappa", action="store_true",
                        help="Compute / refresh proxemic κ(i) diffusion modifier "
                             "(from existing Phase 5 data; can combine with --phase5)")
    parser.add_argument("--kappa-recompute", action="store_true",
                        dest="kappa_recompute",
                        help="Force κ recomputation, ignoring today's cache")

    args = parser.parse_args()

    # Determine which flags were explicitly set
    explicit_flags = [
        args.migrate, args.migrate_proxemics,
        args.phase1, args.phase2,
        args.phase3,
        args.phase4, args.phase4a, args.phase4b, args.phase4c,
        args.phase5,
        args.kappa,
        args.score,
        args.yearly,
        args.panel,
        args.turnout,
        args.backtest,
        args.shocks,
    ]
    run_all = not any(explicit_flags)

    # ── Single-phase dispatch ───────────────────────────────────
    if args.migrate and not run_all:
        run_migration()

    elif args.migrate_proxemics and not run_all:
        run_migration_proxemics()

    elif args.phase1 and not run_all:
        run_migration()
        from csre.ingestion.phase1_proxies import ingest_phase1
        ingest_phase1()

    elif args.phase2 and not run_all:
        from csre.ingestion.bundeswahlleiter_kreis import ingest_bundeswahlleiter_kreis
        ingest_bundeswahlleiter_kreis()

    elif args.phase3 and not run_all:
        from csre.ingestion.vereinsregister import main as run_vereinsregister
        run_vereinsregister()

    elif (args.phase4 or args.phase4a or args.phase4b or args.phase4c) and not run_all:
        if args.phase4 or args.phase4a:
            from csre.ingestion.freiwilligensurvey import ingest_freiwilligensurvey
            ingest_freiwilligensurvey()
        if args.phase4 or args.phase4b:
            from csre.ingestion.buergerbegehren import ingest_buergerbegehren
            ingest_buergerbegehren()
        if args.phase4 or args.phase4c:
            from csre.ingestion.local_media import ingest_local_media
            ingest_local_media()

    elif args.phase5 and not run_all:
        # Apply schema migration first (idempotent) then ingest
        run_migration_proxemics()
        ok = run_phase5(
            dry_run=args.dry_run,
            ags_filter=args.ags,
            overpass_url=args.overpass_url,
            obs_year=args.obs_year,
            pause=args.pause,
        )
        # Automatically compute κ after a successful full ingest
        # (not on dry-run or single-Kreis runs — incomplete data)
        if ok and not args.dry_run and args.ags is None:
            run_kappa(recompute=True)
        elif args.kappa and ok:
            run_kappa(recompute=args.kappa_recompute)

    elif args.kappa and not run_all:
        run_kappa(recompute=args.kappa_recompute)

    elif args.yearly and not run_all:
        from csre.models.cei_yearly import compute_cei_yearly
        compute_cei_yearly()

    elif args.panel and not run_all:
        from csre.models.panel import compute_panel
        compute_panel()

    elif args.turnout and not run_all:
        from csre.ingestion.turnout_panel import load_turnout
        load_turnout()

    elif args.backtest and not run_all:
        from csre.models.backtest import run_backtest
        run_backtest()

    elif args.shocks and not run_all:
        from csre.models.shock import run_shocks
        run_shocks()

    elif args.score and not run_all:
        run_normalization(method=args.norm_method)
        from csre.models.scoring_cei import compute_cei
        w = None
        if args.weights:
            w = {
                "assoc_regen":      args.weights[0],
                "bridging_capital": args.weights[1],
                "norm_renego":      args.weights[2],
            }
        compute_cei(w, normalization=args.norm_method)

    else:
        # Full pipeline — phase5/kappa are opt-in even in run_all mode
        # because a full Overpass ingest takes hours and requires setup.
        run_csre_pipeline(
            phase1=True,
            phase2=True,
            phase3=args.phase3,
            phase4=args.phase4,
            phase4a=args.phase4a,
            phase4b=args.phase4b,
            phase4c=args.phase4c,
            phase5=args.phase5,
            score=True,
            weights=args.weights,
            norm_method=args.norm_method,
            migrate_proxemics=args.migrate_proxemics,
            phase5_dry_run=args.dry_run,
            phase5_ags=args.ags,
            phase5_overpass_url=args.overpass_url,
            phase5_obs_year=args.obs_year,
            phase5_pause=args.pause,
            kappa=args.kappa,
            kappa_recompute=args.kappa_recompute,
        )
