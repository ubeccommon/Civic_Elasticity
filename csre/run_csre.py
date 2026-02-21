"""
CSRE Pipeline Orchestrator.

Usage:
    python -m csre.run_csre                     # Full pipeline
    python -m csre.run_csre --migrate           # Schema migration only
    python -m csre.run_csre --phase1            # Derive INKAR proxies
    python -m csre.run_csre --phase3            # Vereinsregister ingestion
    python -m csre.run_csre --phase4            # Enrichment sources (FWS, BB, media)
    python -m csre.run_csre --phase4a           # Freiwilligensurvey only
    python -m csre.run_csre --phase4b           # Bürgerbegehren only
    python -m csre.run_csre --phase4c           # Local media density only
    python -m csre.run_csre --score             # Normalize + compute CEI
    python -m csre.run_csre --weights 0.4 0.3 0.3  # Custom dimension weights
"""
import sys
import time
import argparse
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent.parent))


def run_migration():
    """Apply the 004_civic_elasticity.sql schema migration."""
    from utils.db import get_connection

    sql_path = Path(__file__).parent / "sql" / "004_civic_elasticity.sql"
    if not sql_path.exists():
        # Try project-level sql/ directory
        sql_path = Path(__file__).parent.parent / "sql" / "004_civic_elasticity.sql"
    if not sql_path.exists():
        print(f"  ✗ Migration file not found: {sql_path}")
        return False

    print(f"  Applying {sql_path.name} ...")
    sql = sql_path.read_text()

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(sql)
        conn.commit()
        cur.close()

    print(f"  ✓ Schema migration applied")
    return True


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


def run_csre_pipeline(phase1=True, phase2=False, phase3=False,
                      phase4=False, phase4a=False, phase4b=False, phase4c=False,
                      score=True, weights=None, migrate=True,
                      norm_method="rank"):
    """Run the full CSRE pipeline."""
    print("\n" + "=" * 60)
    print("CSRE — Civic Society Resilience & Elasticity Pipeline")
    print("=" * 60)
    t0 = time.time()

    # Step 1: Schema migration
    if migrate:
        print("\n── Step 1: Schema migration ──")
        run_migration()

    # Step 2: Phase 1 — derive elasticity proxies from INKAR
    if phase1:
        print("\n── Step 2: Phase 1 — INKAR proxy derivation ──")
        from csre.ingestion.phase1_proxies import derive_phase1_proxies
        derive_phase1_proxies()

    # Step 3: Phase 2 — Bundeswahlleiter turnout (optional)
    if phase2:
        print("\n── Step 3: Phase 2 — Bundeswahlleiter turnout ──")
        try:
            from csre.ingestion.bundeswahlleiter_kreis import ingest_turnout
            ingest_turnout()
        except ImportError:
            print("  ⚠ bundeswahlleiter_kreis module not available — skipping")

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

    # Step 3c: Phase 4 — Enrichment sources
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
                "assoc_regen": weights[0],
                "bridging_capital": weights[1],
                "norm_renego": weights[2],
            }
        compute_cei(w, normalization=norm_method)

    elapsed = time.time() - t0
    print(f"\n{'='*60}")
    print(f"CSRE pipeline completed in {elapsed:.1f}s")
    print(f"{'='*60}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CSRE Pipeline")
    parser.add_argument("--migrate", action="store_true",
                        help="Run schema migration only")
    parser.add_argument("--phase1", action="store_true",
                        help="Run Phase 1 (INKAR proxy derivation) only")
    parser.add_argument("--phase2", action="store_true",
                        help="Run Phase 2 (Bundeswahlleiter turnout) only")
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
    parser.add_argument("--weights", nargs=3, type=float, default=None,
                        metavar=("AR", "BC", "NR"),
                        help="CEI dimension weights (assoc_regen bridging_capital norm_renego)")
    parser.add_argument("--norm-method", choices=["rank", "minmax", "zscore"],
                        default="rank", dest="norm_method",
                        help="Normalization method (default: rank)")

    args = parser.parse_args()

    # If no specific flags, run everything
    run_all = not any([args.migrate, args.phase1, args.phase2,
                       args.phase3, args.phase4, args.phase4a,
                       args.phase4b, args.phase4c, args.score])

    if args.migrate and not run_all:
        run_migration()
    elif args.phase1 and not run_all:
        run_migration()
        from csre.ingestion.phase1_proxies import derive_phase1_proxies
        derive_phase1_proxies()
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
    elif args.score and not run_all:
        run_normalization(method=args.norm_method)
        from csre.models.scoring_cei import compute_cei
        w = None
        if args.weights:
            w = {"assoc_regen": args.weights[0],
                 "bridging_capital": args.weights[1],
                 "norm_renego": args.weights[2]}
        compute_cei(w, normalization=args.norm_method)
    else:
        run_csre_pipeline(
            phase1=True,
            phase2=args.phase2,
            phase3=args.phase3,
            phase4=args.phase4,
            phase4a=args.phase4a,
            phase4b=args.phase4b,
            phase4c=args.phase4c,
            score=True,
            weights=args.weights,
            norm_method=args.norm_method,
        )
