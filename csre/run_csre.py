#!/usr/bin/env python3
"""
CSRE — Civic Society Resilience and Elasticity Pipeline

Extends the existing DRI pipeline with civic elasticity dimensions.
Can be run standalone or integrated into run_all.py.

Usage:
    python run_csre.py                       # Full pipeline
    python run_csre.py --migrate             # Schema migration only
    python run_csre.py --phase1              # Derive proxies from INKAR
    python run_csre.py --phase2              # Bundeswahlleiter turnout
    python run_csre.py --score               # Normalize + compute CEI
    python run_csre.py --phase1 --score      # Phase 1 then score
    python run_csre.py --phase2 --elections btw2021 btw2025
    python run_csre.py --score --weights 0.4 0.3 0.3

Integration with run_all.py:
    Add to the end of run_all.py main(), before the summary:

        if args.source in ("csre", "all"):
            try:
                from csre.run_csre import run_csre_pipeline
                run_csre_pipeline()
            except Exception as e:
                print(f"\\n⚠ CSRE pipeline failed: {e}")
"""
import sys
import time
import argparse
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path.cwd()))  # ensure project root is on path


def run_migrate():
    """Apply the civic elasticity schema migration."""
    from utils.db import execute_sql_file

    sql_path = Path(__file__).parent / "sql" / "004_civic_elasticity.sql"
    if not sql_path.exists():
        print(f"  ✗ Migration file not found: {sql_path}")
        return False

    execute_sql_file(str(sql_path))
    return True


def run_phase1():
    """Phase 1: derive proxy indicators from existing INKAR data."""
    from csre.ingestion.phase1_proxies import ingest_phase1
    return ingest_phase1()


def run_phase2(elections=None):
    """Phase 2: Bundeswahlleiter Kreis-level voter turnout."""
    from csre.ingestion.bundeswahlleiter_kreis import ingest_bundeswahlleiter_kreis
    return ingest_bundeswahlleiter_kreis(elections)


def run_normalize():
    """Run the existing normalization pipeline (handles all layers incl. elasticity)."""
    try:
        from models.scoring import normalize_all_indicators
    except ModuleNotFoundError:
        from scoring import normalize_all_indicators
    normalize_all_indicators(method="minmax")


def run_score_cei(weights=None):
    """Compute CEI scores from normalized elasticity indicators."""
    from csre.models.scoring_cei import compute_cei
    return compute_cei(weights)


def run_views():
    """Create/refresh the elasticity PostGIS views."""
    from utils.db import execute_sql_file

    sql_path = Path(__file__).parent / "sql" / "004_civic_elasticity.sql"
    if sql_path.exists():
        # The migration SQL is idempotent (IF NOT EXISTS / ON CONFLICT)
        execute_sql_file(str(sql_path))


def run_csre_pipeline(elections=None, weights=None):
    """Run the full CSRE pipeline (for integration into run_all.py)."""
    print(f"\n{'='*60}")
    print(f"CSRE — Civic Society Resilience & Elasticity")
    print(f"{'='*60}\n")

    # Migrate
    run_migrate()

    # Phase 1
    try:
        run_phase1()
    except Exception as e:
        print(f"  ⚠ Phase 1 failed: {e}")

    # Phase 2
    try:
        run_phase2(elections)
    except Exception as e:
        print(f"  ⚠ Phase 2 failed: {e}")

    # Normalize (handles all layers including elasticity)
    try:
        run_normalize()
    except Exception as e:
        print(f"  ⚠ Normalization failed: {e}")

    # Score CEI
    try:
        run_score_cei(weights)
    except Exception as e:
        print(f"  ⚠ CEI scoring failed: {e}")

    print(f"\n  ✓ CSRE pipeline complete")


def main():
    parser = argparse.ArgumentParser(
        description="CSRE — Civic Society Resilience and Elasticity Pipeline"
    )
    parser.add_argument("--migrate", action="store_true",
                        help="Run schema migration only")
    parser.add_argument("--phase1", action="store_true",
                        help="Phase 1: derive proxies from existing INKAR data")
    parser.add_argument("--phase2", action="store_true",
                        help="Phase 2: ingest Bundeswahlleiter Kreis turnout")
    parser.add_argument("--score", action="store_true",
                        help="Normalize indicators + compute CEI scores")
    parser.add_argument("--elections", nargs="*",
                        help="Phase 2: specific elections (e.g., btw2021 btw2025)")
    parser.add_argument("--weights", nargs=3, type=float,
                        metavar=("AR", "BC", "NR"),
                        help="CEI weights: assoc_regen bridging_capital norm_renego")

    args = parser.parse_args()

    # If no flags → run everything
    run_all = not any([args.migrate, args.phase1, args.phase2, args.score])

    t0 = time.time()

    print("╔══════════════════════════════════════════════════════════╗")
    print("║  CSRE — Civic Society Resilience & Elasticity           ║")
    print("╚══════════════════════════════════════════════════════════╝")

    weights = None
    if args.weights:
        weights = {
            "assoc_regen":      args.weights[0],
            "bridging_capital": args.weights[1],
            "norm_renego":      args.weights[2],
        }

    if run_all:
        run_csre_pipeline(args.elections, weights)
    else:
        if args.migrate:
            print("\n── Schema migration ──")
            run_migrate()

        if args.phase1:
            print("\n── Phase 1: proxy indicators ──")
            try:
                run_phase1()
            except Exception as e:
                print(f"  ✗ Phase 1 failed: {e}")

        if args.phase2:
            print("\n── Phase 2: voter turnout ──")
            try:
                run_phase2(args.elections)
            except Exception as e:
                print(f"  ✗ Phase 2 failed: {e}")

        if args.score:
            print("\n── Normalize + CEI scoring ──")
            try:
                run_normalize()
            except Exception as e:
                print(f"  ⚠ Normalization failed: {e}")
            try:
                run_score_cei(weights)
            except Exception as e:
                print(f"  ✗ CEI scoring failed: {e}")

    elapsed = time.time() - t0
    print(f"\n  Pipeline completed in {elapsed:.1f}s")


if __name__ == "__main__":
    main()
