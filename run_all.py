#!/usr/bin/env python3
"""
Democratic Resilience Index — Main Ingestion Pipeline

Runs all data ingestion sources and scoring pipeline.

Usage:
    python run_all.py              # Run everything
    python run_all.py --source destatis   # Run single source
    python run_all.py --score-only        # Only recompute scores
    python run_all.py --setup             # Setup DB first, then ingest
"""
import sys
import argparse
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))


def main():
    parser = argparse.ArgumentParser(description="Democratic Resilience Index — Ingestion Pipeline")
    parser.add_argument("--source", choices=["destatis", "eurostat", "vdem", "acled",
                                              "elections", "geo",
                                              "geo_kreise", "elections_kreis", "regionalstatistik",
                                              "inkar", "dss",
                                              "all"],
                        default="all", help="Which data source to ingest")
    parser.add_argument("--score-only", action="store_true",
                        help="Skip ingestion, only run scoring pipeline")
    parser.add_argument("--setup", action="store_true",
                        help="Run database setup before ingestion")
    args = parser.parse_args()

    print("╔══════════════════════════════════════════════════════════╗")
    print("║  Democratic Resilience Index — Germany Prototype        ║")
    print("║  Aquifer Model: Surface → Percolation → Deep           ║")
    print("╚══════════════════════════════════════════════════════════╝")

    # ── Optional: Setup database ──────────────────────────────────────
    if args.setup:
        from setup_db import setup_database
        setup_database()

    # ── Ingestion ─────────────────────────────────────────────────────
    if not args.score_only:
        if args.source in ("destatis", "all"):
            try:
                from ingestion.destatis import ingest_destatis_indicators
                ingest_destatis_indicators()
            except Exception as e:
                print(f"\n⚠ Destatis ingestion failed: {e}")
                print("  Continuing with other sources...\n")

        if args.source in ("eurostat", "all"):
            try:
                from ingestion.eurostat import ingest_eurostat_indicators
                ingest_eurostat_indicators()
            except Exception as e:
                print(f"\n⚠ Eurostat ingestion failed: {e}")
                print("  Continuing with other sources...\n")

        if args.source in ("vdem", "all"):
            try:
                from ingestion.vdem import ingest_vdem
                ingest_vdem()
            except Exception as e:
                print(f"\n⚠ V-Dem ingestion failed: {e}")
                print("  Continuing with other sources...\n")

        if args.source in ("elections", "all"):
            try:
                from ingestion.elections import ingest_election_data
                ingest_election_data()
            except Exception as e:
                print(f"\n⚠ Election data ingestion failed: {e}")
                print("  Continuing with other sources...\n")

        if args.source in ("acled", "all"):
            try:
                from ingestion.acled import ingest_acled_protests
                ingest_acled_protests()
            except Exception as e:
                print(f"\n⚠ ACLED ingestion failed: {e}")
                print("  Continuing with other sources...\n")

        if args.source in ("geo", "all"):
            try:
                from geo.load_geometries import load_bundesland_geometries
                load_bundesland_geometries()
            except Exception as e:
                print(f"\n⚠ Geometry loading failed: {e}")
                print("  Continuing...\n")

        if args.source in ("geo_kreise", "all"):
            try:
                from geo.load_kreise import load_kreis_geometries
                load_kreis_geometries()
            except Exception as e:
                print(f"\n⚠ Kreis geometry loading failed: {e}")
                print("  Continuing...\n")

        if args.source in ("elections_kreis", "all"):
            try:
                from csre.ingestion.bundeswahlleiter_kreis import ingest_bundeswahlleiter_kreis
                ingest_bundeswahlleiter_kreis()
            except Exception as e:
                print(f"\n⚠ Election results per Kreis failed: {e}")
                print("  Continuing...\n")

        if args.source in ("regionalstatistik", "all"):
            try:
                from ingestion.regionalstatistik import ingest_regionalstatistik
                ingest_regionalstatistik()
            except Exception as e:
                print(f"\n⚠ Regionalstatistik ingestion failed: {e}")
                print("  Continuing...\n")

        if args.source in ("inkar", "all"):
            try:
                from ingestion.inkar import ingest_inkar
                ingest_inkar()
            except Exception as e:
                print(f"\n⚠ INKAR ingestion failed: {e}")
                print("  Continuing...\n")

        if args.source in ("dss", "all"):
            try:
                from csre.dss.run_dss import run_calibration, run_forecasts
                result = run_calibration()
                if result:
                    rd, params, params_id, states = result
                    run_forecasts(rd, params, params_id, states)
                else:
                    run_forecasts()
            except Exception as e:
                print(f"  ⚠ DSS pipeline failed: {e}")
                print(f"    Continuing with other sources...")

    # ── Scoring pipeline ──────────────────────────────────────────────
    try:
        from models.scoring import run_scoring_pipeline
        run_scoring_pipeline()
    except Exception as e:
        print(f"\n⚠ Scoring pipeline failed: {e}")
        print("  (This is expected if no observations were ingested yet)")

    # ── Create PostGIS views ─────────────────────────────────────────
    try:
        from utils.db import execute_sql_file
        from pathlib import Path
        for sql_file in ["002_postgis_views.sql", "003_kreis_views.sql"]:
            fpath = Path(__file__).parent / "sql" / sql_file
            if fpath.exists():
                execute_sql_file(str(fpath))
        print("  ✓ PostGIS views created/updated")
    except Exception as e:
        print(f"\n⚠ PostGIS views creation failed: {e}")

    print("\n╔══════════════════════════════════════════════════════════╗")
    print("║  Pipeline complete!                                     ║")
    print("╚══════════════════════════════════════════════════════════╝")

    # Show summary
    try:
        from utils.db import get_connection
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM dri.observations")
            obs = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM dri.indicators")
            ind = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM dri.normalized_scores")
            norms = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM dri.resilience_index")
            ri = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM dri.regions WHERE geom IS NOT NULL")
            geo = cur.fetchone()[0]
            cur.execute("""
                SELECT COUNT(DISTINCT region_id)
                FROM dri.observations o
                JOIN dri.regions r ON r.id = o.region_id
                WHERE r.level = 'land'
            """)
            states_with_data = cur.fetchone()[0]
            cur.execute("""
                SELECT COUNT(DISTINCT region_id)
                FROM dri.observations o
                JOIN dri.regions r ON r.id = o.region_id
                WHERE r.level = 'kreis'
            """)
            kreise_with_data = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM dri.regions WHERE level = 'kreis'")
            total_kreise = cur.fetchone()[0]
            cur.close()

        print(f"\n  Summary:")
        print(f"    Indicators:           {ind}")
        print(f"    Raw observations:     {obs}")
        print(f"    Normalized scores:    {norms}")
        print(f"    Resilience indices:   {ri}")
        print(f"    Regions with geom:    {geo}")
        print(f"    States with data:     {states_with_data}/16")
        print(f"    Kreise total:         {total_kreise}")
        print(f"    Kreise with data:     {kreise_with_data}")
    except Exception as e:
        print(f"\n  Could not query summary: {e}")


if __name__ == "__main__":
    main()
