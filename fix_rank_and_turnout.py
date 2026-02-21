#!/usr/bin/env python3
"""
CSRE Fix #1: Rank normalization degeneracy for single-region partitions
CSRE Fix #2: ce_voter_turnout_btw stored at Land level instead of Kreis level

Run from ~/CSRE:
    python3 fix_rank_and_turnout.py --diagnose    # show problems without changing anything
    python3 fix_rank_and_turnout.py --fix          # apply both fixes
    python3 fix_rank_and_turnout.py --fix --rescore # fix + recompute CEI

Requires: psycopg2, config.settings.DB_CONFIG
"""
import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from utils.db import get_connection


# ═══════════════════════════════════════════════════════════════════════
#  DIAGNOSTIC — show both issues without changing anything
# ═══════════════════════════════════════════════════════════════════════

def diagnose():
    """Show the two issues clearly."""
    print("\n" + "=" * 70)
    print("  CSRE DIAGNOSTIC: Rank Normalization & Turnout Level")
    print("=" * 70)

    with get_connection() as conn:
        cur = conn.cursor()

        # ── Issue 1: Rank degeneracy ──
        print("\n── Issue 1: Rank normalization degeneracy ──────────────────")
        print("  Indicators where PERCENT_RANK() returns constant 0 or 1")
        print("  because the partition (indicator_id, observed_date) has only")
        print("  1 row (single-region indicators like bund-level V-Dem).\n")

        cur.execute("""
            SELECT i.indicator_key, i.layer, i.direction,
                   COUNT(DISTINCT o.region_id) AS n_regions,
                   COUNT(DISTINCT o.observed_date) AS n_dates,
                   COUNT(*) AS n_obs,
                   ROUND(AVG(ns.score)::numeric, 4) AS avg_rank,
                   ROUND(STDDEV(ns.score)::numeric, 4) AS std_rank,
                   ROUND(MIN(ns.score)::numeric, 4) AS min_rank,
                   ROUND(MAX(ns.score)::numeric, 4) AS max_rank
            FROM dri.indicators i
            JOIN dri.observations o ON o.indicator_id = i.id
            LEFT JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            GROUP BY i.id, i.indicator_key, i.layer, i.direction
            HAVING COUNT(DISTINCT o.region_id) = 1
            ORDER BY i.layer, i.indicator_key
        """)
        rows = cur.fetchall()
        if rows:
            print(f"  {'Indicator':<35s} {'Layer':<13s} {'Dir':<6s} "
                  f"{'#Reg':>4s} {'#Date':>5s} {'Avg':>7s} {'Std':>7s}")
            print(f"  {'─'*35} {'─'*13} {'─'*6} {'─'*4} {'─'*5} {'─'*7} {'─'*7}")
            for r in rows:
                std_str = str(r[7]) if r[7] is not None else "N/A"
                avg_str = str(r[6]) if r[6] is not None else "N/A"
                print(f"  {r[0]:<35s} {r[1]:<13s} {r[2]:<6s} "
                      f"{r[3]:>4d} {r[4]:>5d} {avg_str:>7s} {std_str:>7s}")
            print(f"\n  → {len(rows)} indicators affected (all bund-level, n_regions=1)")
            print("  → PERCENT_RANK() always returns 0 in a 1-row partition")
            print("  → Direction=negative → 1.0-0=1.0 (constant)")
            print("  → Direction=positive → 0.0 (constant)")
            print("  FIX: Use temporal ranking (across dates) when n_regions=1")
        else:
            print("  ✓ No single-region indicators found (already fixed?)")

        # ── Issue 2: Turnout level ──
        print("\n── Issue 2: ce_voter_turnout_btw at Land level ─────────────")

        cur.execute("""
            SELECT r.level, COUNT(*) AS n_obs, COUNT(DISTINCT r.id) AS n_regions,
                   MIN(o.observed_date) AS earliest, MAX(o.observed_date) AS latest
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            WHERE i.indicator_key = 'ce_voter_turnout_btw'
            GROUP BY r.level
        """)
        rows = cur.fetchall()
        if rows:
            for r in rows:
                print(f"  Level: {r[0]}, {r[1]} observations, "
                      f"{r[2]} regions, dates: {r[3]} – {r[4]}")
        else:
            print("  (no ce_voter_turnout_btw observations found)")

        # Check what's available in public.election_results at Kreis level
        cur.execute("""
            SELECT geo_level, COUNT(*) AS n,
                   COUNT(DISTINCT geo_id) AS n_kreise,
                   COUNT(DISTINCT election_date) AS n_elections
            FROM public.election_results
            WHERE election_type = 'bundestag'
            GROUP BY geo_level ORDER BY geo_level
        """)
        rows = cur.fetchall()
        print(f"\n  Available in public.election_results (bundestag):")
        for r in rows:
            print(f"    {r[0]}: {r[1]} rows, {r[2]} geo_ids, {r[3]} elections")

        # Check how many kreise in election_results can map to dri.regions
        cur.execute("""
            SELECT COUNT(DISTINCT er.geo_id) AS mappable
            FROM public.election_results er
            JOIN dri.regions r ON r.ags_code = er.geo_id AND r.level = 'kreis'
            WHERE er.election_type = 'bundestag' AND er.geo_level = 'kreis'
        """)
        mappable = cur.fetchone()[0]
        print(f"    Mappable to dri.regions (kreis): {mappable}")

        # If no kreis data, check if wahlkreis concordance has overlap data
        if mappable == 0:
            cur.execute("""
                SELECT COUNT(*) FROM public.wk_kreis_concordance
            """)
            wk_count = cur.fetchone()[0]
            print(f"    wk_kreis_concordance rows: {wk_count}")

            # Check if election_results has wahlkreis-level data
            cur.execute("""
                SELECT geo_level, COUNT(*), COUNT(DISTINCT geo_id)
                FROM public.election_results
                WHERE election_type = 'bundestag'
                GROUP BY geo_level
            """)
            for r in cur.fetchall():
                print(f"    {r[0]}: {r[1]} rows, {r[2]} distinct geo_ids")

        cur.close()

    print()


# ═══════════════════════════════════════════════════════════════════════
#  FIX 1: Patch scoring.py rank normalization
# ═══════════════════════════════════════════════════════════════════════

SCORING_PY = Path("models/scoring.py")


def fix_rank_normalization():
    """
    Patch normalize_all_indicators() to detect single-region indicators
    and use temporal ranking (PARTITION BY indicator_id only) instead of
    cross-sectional ranking (PARTITION BY indicator_id, observed_date).

    This replaces the rank branch in-place with a smarter version.
    """
    print("\n── Fix 1: Rank normalization for single-region indicators ──")

    if not SCORING_PY.exists():
        print(f"  ✗ {SCORING_PY} not found")
        return False

    src = SCORING_PY.read_text()

    # ── Check if already patched ──
    if "n_regions_per_date" in src or "temporal ranking" in src.lower():
        print("  ✓ Already patched (found n_regions_per_date)")
        return True

    # ── Locate the rank branch ──
    # We need to replace the section from "if method == \"rank\":" through
    # the rank SQL execution with our smarter version.

    old_block = '''            if method == "rank":
                # ── Rank-based normalization ──────────────────────
                # PERCENT_RANK produces uniform [0, 1] regardless of
                # raw distribution shape. Partition by indicator_id
                # (redundant here since we filter, but future-proof)
                # and by observed_date so ranks are computed within
                # each time slice (cross-sectional ranking).
                #
                # For indicators with only one date (snapshots), the
                # ranking is simply across all Kreise.

                if direction == "negative":
                    # Higher raw value = worse → flip rank
                    rank_expr = (
                        "1.0 - PERCENT_RANK() OVER ("
                        "  PARTITION BY o.indicator_id, o.observed_date"
                        "  ORDER BY o.value ASC"
                        ")"
                    )
                else:
                    rank_expr = (
                        "PERCENT_RANK() OVER ("
                        "  PARTITION BY o.indicator_id, o.observed_date"
                        "  ORDER BY o.value ASC"
                        ")"
                    )

                # PERCENT_RANK uses a CTE because window functions
                # can't be directly used in INSERT ... ON CONFLICT
                cur.execute(f"""
                    INSERT INTO dri.normalized_scores
                        (observation_id, indicator_id, region_id,
                         observed_date, score, z_score, normalization)
                    SELECT
                        o.id,
                        o.indicator_id,
                        o.region_id,
                        o.observed_date,
                        {rank_expr},
                        {z_expr},
                        %s
                    FROM dri.observations o
                    WHERE o.indicator_id = %s
                    ON CONFLICT (observation_id, normalization)
                    DO UPDATE SET
                        score = EXCLUDED.score,
                        z_score = EXCLUDED.z_score,
                        computed_at = NOW()
                """, (method, ind_id))'''

    new_block = '''            if method == "rank":
                # ── Rank-based normalization ──────────────────────
                # PERCENT_RANK produces uniform [0, 1] regardless of
                # raw distribution shape.
                #
                # PARTITION STRATEGY:
                #   - Multi-region indicators (Kreis/Land-level): rank
                #     cross-sectionally within each time slice
                #     → PARTITION BY indicator_id, observed_date
                #   - Single-region indicators (bund-level V-Dem, Destatis):
                #     rank temporally across all dates to preserve trajectory
                #     → PARTITION BY indicator_id
                #
                # Without this distinction, PERCENT_RANK() returns 0 for
                # every row in a 1-row partition, producing degenerate
                # scores of 0.0 (positive) or 1.0 (negative).

                # Detect partition size
                cur.execute("""
                    SELECT COUNT(DISTINCT region_id)
                    FROM dri.observations WHERE indicator_id = %s
                """, (ind_id,))
                n_regions_per_date = cur.fetchone()[0]

                if n_regions_per_date <= 1:
                    # Temporal ranking — rank across dates, not regions
                    partition_clause = "PARTITION BY o.indicator_id"
                    rank_label = "temporal"
                else:
                    # Cross-sectional ranking — standard, within each date
                    partition_clause = "PARTITION BY o.indicator_id, o.observed_date"
                    rank_label = "cross-sectional"

                if direction == "negative":
                    rank_expr = (
                        f"1.0 - PERCENT_RANK() OVER ("
                        f"  {partition_clause}"
                        f"  ORDER BY o.value ASC"
                        f")"
                    )
                else:
                    rank_expr = (
                        f"PERCENT_RANK() OVER ("
                        f"  {partition_clause}"
                        f"  ORDER BY o.value ASC"
                        f")"
                    )

                cur.execute(f"""
                    INSERT INTO dri.normalized_scores
                        (observation_id, indicator_id, region_id,
                         observed_date, score, z_score, normalization)
                    SELECT
                        o.id,
                        o.indicator_id,
                        o.region_id,
                        o.observed_date,
                        {rank_expr},
                        {z_expr},
                        %s
                    FROM dri.observations o
                    WHERE o.indicator_id = %s
                    ON CONFLICT (observation_id, normalization)
                    DO UPDATE SET
                        score = EXCLUDED.score,
                        z_score = EXCLUDED.z_score,
                        computed_at = NOW()
                """, (method, ind_id))'''

    if old_block not in src:
        print("  ⚠ Could not find exact rank block to patch.")
        print("    The rank branch may have been modified already.")
        print("    Falling back to direct DB fix (re-normalize only).")
        return fix_rank_normalization_db_only()

    new_src = src.replace(old_block, new_block)

    # Also patch the logging line to show rank_label
    old_log = '''            dir_label = f"dir={direction}" if direction != "positive" else ""
            print(f"  ✓ {ind_key}: {rows} scores "
                  f"({method}, range={val_min:.2f}–{val_max:.2f}"
                  f"{', ' + dir_label if dir_label else ''})")'''

    new_log = '''            dir_label = f"dir={direction}" if direction != "positive" else ""
            rank_info = f", {rank_label}" if method == "rank" else ""
            print(f"  ✓ {ind_key}: {rows} scores "
                  f"({method}{rank_info}, range={val_min:.2f}–{val_max:.2f}"
                  f"{', ' + dir_label if dir_label else ''})")'''

    if old_log in new_src:
        new_src = new_src.replace(old_log, new_log)

    SCORING_PY.write_text(new_src)
    print(f"  ✓ Patched {SCORING_PY}")
    print(f"    - Single-region indicators now use temporal ranking")
    print(f"    - Multi-region indicators unchanged (cross-sectional)")
    return True


def fix_rank_normalization_db_only():
    """
    If we can't patch the source file, fix directly in the database
    by re-running rank normalization for single-region indicators
    with temporal partitioning.
    """
    print("  Applying DB-only fix for degenerate rank scores...")

    with get_connection() as conn:
        cur = conn.cursor()

        # Find single-region indicators with degenerate rank scores
        cur.execute("""
            SELECT i.id, i.indicator_key, i.direction,
                   COUNT(DISTINCT o.region_id) AS n_regions,
                   AVG(o.value) AS val_mean,
                   STDDEV(o.value) AS val_std
            FROM dri.indicators i
            JOIN dri.observations o ON o.indicator_id = i.id
            GROUP BY i.id, i.indicator_key, i.direction
            HAVING COUNT(DISTINCT o.region_id) = 1
        """)
        single_region = cur.fetchall()

        if not single_region:
            print("  ✓ No single-region indicators (nothing to fix)")
            return True

        fixed = 0
        for ind_id, ind_key, direction, _, val_mean, val_std in single_region:
            z_expr = f"(o.value - {val_mean}) / NULLIF({val_std}, 0)"

            if direction == "negative":
                rank_expr = (
                    "1.0 - PERCENT_RANK() OVER ("
                    "  PARTITION BY o.indicator_id"
                    "  ORDER BY o.value ASC"
                    ")"
                )
            else:
                rank_expr = (
                    "PERCENT_RANK() OVER ("
                    "  PARTITION BY o.indicator_id"
                    "  ORDER BY o.value ASC"
                    ")"
                )

            cur.execute(f"""
                INSERT INTO dri.normalized_scores
                    (observation_id, indicator_id, region_id,
                     observed_date, score, z_score, normalization)
                SELECT
                    o.id,
                    o.indicator_id,
                    o.region_id,
                    o.observed_date,
                    {rank_expr},
                    {z_expr},
                    'rank'
                FROM dri.observations o
                WHERE o.indicator_id = %s
                ON CONFLICT (observation_id, normalization)
                DO UPDATE SET
                    score = EXCLUDED.score,
                    z_score = EXCLUDED.z_score,
                    computed_at = NOW()
            """, (ind_id,))
            rows = cur.rowcount
            fixed += rows
            print(f"    ✓ {ind_key}: {rows} scores (temporal ranking)")

        conn.commit()
        cur.close()

    print(f"  ✓ {fixed} degenerate rank scores fixed via temporal ranking")
    return True


# ═══════════════════════════════════════════════════════════════════════
#  FIX 2: Ingest Kreis-level voter turnout from public.election_results
# ═══════════════════════════════════════════════════════════════════════

def fix_voter_turnout():
    """
    Replace Land-level ce_voter_turnout_btw observations with Kreis-level
    data from public.election_results.

    Mapping strategy:
    1. Direct AGS match: public.election_results.geo_id → dri.regions.ags_code
       (works if elections.py stored turnout with 5-digit Kreis AGS)
    2. If geo_level='land' only: derive Kreis-level from individual election
       result rows (eligible_voters / total_votes per Kreis)
    3. If geo_level='wahlkreis': use wk_kreis_concordance for mapping
    """
    print("\n── Fix 2: Promote ce_voter_turnout_btw to Kreis level ───────")

    with get_connection() as conn:
        cur = conn.cursor()

        # ── Assess what geo_levels exist in election_results ──
        cur.execute("""
            SELECT geo_level, COUNT(*), COUNT(DISTINCT geo_id),
                   COUNT(DISTINCT election_date),
                   array_agg(DISTINCT election_date ORDER BY election_date)
            FROM public.election_results
            WHERE election_type = 'bundestag'
            GROUP BY geo_level ORDER BY geo_level
        """)
        levels = cur.fetchall()
        geo_levels = {}
        for level, n, n_geo, n_elec, dates in levels:
            geo_levels[level] = {"n": n, "n_geo": n_geo, "dates": dates}
            print(f"  election_results: {level} — {n} rows, "
                  f"{n_geo} geo_ids, {n_elec} elections")

        kreis_data = None

        # ── Strategy A: Direct Kreis-level data exists ──
        if "kreis" in geo_levels:
            print("\n  Strategy A: Direct Kreis-level turnout available")
            cur.execute("""
                SELECT r.id AS region_id, er.geo_id AS ags,
                       er.election_date, er.turnout_pct
                FROM public.election_results er
                JOIN dri.regions r ON r.ags_code = er.geo_id AND r.level = 'kreis'
                WHERE er.election_type = 'bundestag'
                  AND er.geo_level = 'kreis'
                  AND er.turnout_pct IS NOT NULL
                ORDER BY er.election_date, er.geo_id
            """)
            kreis_data = cur.fetchall()
            print(f"  → {len(kreis_data)} Kreis × election observations mapped")

        # ── Strategy B: Wahlkreis-level + concordance ──
        if not kreis_data and "wahlkreis" in geo_levels:
            print("\n  Strategy B: Wahlkreis → Kreis via concordance")
            cur.execute("SELECT COUNT(*) FROM public.wk_kreis_concordance")
            wk_count = cur.fetchone()[0]
            if wk_count > 0:
                # Map wahlkreis turnout to kreise via concordance overlap
                cur.execute("""
                    SELECT r.id AS region_id,
                           wkc.ags,
                           er.election_date,
                           -- Weighted average turnout by overlap %
                           SUM(er.turnout_pct * COALESCE(wkc.overlap_pct, 1.0))
                             / SUM(COALESCE(wkc.overlap_pct, 1.0)) AS turnout_pct
                    FROM public.election_results er
                    JOIN public.wk_kreis_concordance wkc
                        ON wkc.wk_nr = er.geo_id::int
                        AND wkc.election_year = EXTRACT(YEAR FROM er.election_date)::int
                    JOIN dri.regions r ON r.ags_code = wkc.ags AND r.level = 'kreis'
                    WHERE er.election_type = 'bundestag'
                      AND er.geo_level = 'wahlkreis'
                      AND er.turnout_pct IS NOT NULL
                    GROUP BY r.id, wkc.ags, er.election_date
                    ORDER BY er.election_date, wkc.ags
                """)
                kreis_data = cur.fetchall()
                print(f"  → {len(kreis_data)} Kreis × election obs via concordance")
            else:
                print(f"  ⚠ wk_kreis_concordance is empty — cannot map")

        # ── Strategy C: Land-level only — distribute to Kreise ──
        if not kreis_data and "land" in geo_levels:
            print("\n  Strategy C: Land-level turnout → distribute to Kreise")
            cur.execute("""
                SELECT r.id AS region_id,
                       r.ags_code,
                       er.election_date,
                       er.turnout_pct
                FROM public.election_results er
                JOIN dri.regions r ON LEFT(r.ags_code, 2) = er.geo_id
                    AND r.level = 'kreis'
                WHERE er.election_type = 'bundestag'
                  AND er.geo_level = 'land'
                  AND er.turnout_pct IS NOT NULL
                ORDER BY er.election_date, r.ags_code
            """)
            kreis_data = cur.fetchall()
            print(f"  → {len(kreis_data)} Kreis × election obs (Land proxy)")
            print("    ⚠ Within-Land variation lost (all Kreise get Land average)")

        # ── Strategy D: Bund-level only — nothing useful at Kreis level ──
        if not kreis_data:
            print("\n  ✗ No usable turnout data for Kreis-level mapping.")
            print("    Only bund-level data exists in election_results.")
            print("    Need to ingest Kreis kerg CSVs via bundeswahlleiter_kreis.py")
            cur.close()
            return False

        # ── Get or register indicator ──
        cur.execute("""
            SELECT id FROM dri.indicators
            WHERE indicator_key = 'ce_voter_turnout_btw'
        """)
        row = cur.fetchone()
        if not row:
            print("  ✗ ce_voter_turnout_btw indicator not registered")
            cur.close()
            return False
        indicator_id = row[0]

        # ── Delete old Land-level observations ──
        cur.execute("""
            DELETE FROM dri.normalized_scores
            WHERE observation_id IN (
                SELECT o.id FROM dri.observations o
                JOIN dri.regions r ON r.id = o.region_id
                WHERE o.indicator_id = %s AND r.level = 'land'
            )
        """, (indicator_id,))
        ns_deleted = cur.rowcount

        cur.execute("""
            DELETE FROM dri.observations o
            USING dri.regions r
            WHERE o.region_id = r.id
              AND o.indicator_id = %s
              AND r.level = 'land'
        """, (indicator_id,))
        obs_deleted = cur.rowcount
        if obs_deleted:
            print(f"\n  Deleted {obs_deleted} Land-level observations "
                  f"({ns_deleted} normalized scores)")

        # ── Insert Kreis-level observations ──
        inserted = 0
        for row in kreis_data:
            region_id = row[0]
            election_date = row[2] if len(row) > 2 else row[1]
            turnout = row[3] if len(row) > 3 else row[2]

            if turnout is None or region_id is None:
                continue

            cur.execute("""
                INSERT INTO dri.observations
                    (indicator_id, region_id, observed_date, period_type, value)
                VALUES (%s, %s, %s, 'annual', %s)
                ON CONFLICT (indicator_id, region_id, observed_date, period_type)
                DO UPDATE SET value = EXCLUDED.value, ingested_at = NOW()
            """, (indicator_id, region_id, election_date, float(turnout)))
            inserted += 1

        conn.commit()

        # ── Verify ──
        cur.execute("""
            SELECT r.level, COUNT(*) AS n,
                   COUNT(DISTINCT r.id) AS n_regions,
                   MIN(o.observed_date) AS earliest,
                   MAX(o.observed_date) AS latest
            FROM dri.observations o
            JOIN dri.regions r ON r.id = o.region_id
            WHERE o.indicator_id = %s
            GROUP BY r.level
        """, (indicator_id,))
        post = cur.fetchall()

        print(f"\n  ✓ Inserted {inserted} Kreis-level turnout observations")
        print(f"  Post-fix state:")
        for r in post:
            print(f"    {r[0]}: {r[1]} obs, {r[2]} regions, "
                  f"dates: {r[3]} – {r[4]}")

        cur.close()

    return True


# ═══════════════════════════════════════════════════════════════════════
#  RE-NORMALIZE + RE-SCORE after fixes
# ═══════════════════════════════════════════════════════════════════════

def rescore():
    """Re-run normalization and CEI scoring after fixes."""
    print("\n── Re-scoring pipeline ─────────────────────────────────────")

    # Normalize only changed indicators (or all for safety)
    from models.scoring import normalize_all_indicators
    print("  Running rank normalization (all indicators)...")
    normalize_all_indicators(method="rank")

    # Re-compute CEI
    from csre.models.scoring_cei import compute_cei
    compute_cei(normalization="rank")

    # Quick verification
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT COUNT(*), ROUND(AVG(cei_score)::numeric, 4),
                   ROUND(STDDEV(cei_score)::numeric, 4)
            FROM dri.civic_elasticity_index
            JOIN dri.regions r ON r.id = region_id
            WHERE r.level = 'kreis'
        """)
        n, avg, std = cur.fetchone()
        print(f"\n  ✓ CEI: {n} Kreis scores, avg={avg}, std={std}")

        # Check voter turnout contributes now
        cur.execute("""
            SELECT COUNT(DISTINCT o.region_id) AS n_regions
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            JOIN dri.regions r ON r.id = o.region_id
            WHERE i.indicator_key = 'ce_voter_turnout_btw'
              AND r.level = 'kreis'
        """)
        turnout_kreise = cur.fetchone()[0]
        print(f"  ✓ ce_voter_turnout_btw now contributes to "
              f"{turnout_kreise} Kreis scores")

        cur.close()


# ═══════════════════════════════════════════════════════════════════════
#  VERIFY — post-fix diagnostic
# ═══════════════════════════════════════════════════════════════════════

def verify():
    """Post-fix verification of both issues."""
    print("\n── Post-fix verification ───────────────────────────────────")

    with get_connection() as conn:
        cur = conn.cursor()

        # Check 1: No more degenerate rank scores
        cur.execute("""
            SELECT i.indicator_key,
                   ROUND(AVG(ns.score)::numeric, 4) AS avg_score,
                   ROUND(STDDEV(ns.score)::numeric, 4) AS std_score
            FROM dri.indicators i
            JOIN dri.observations o ON o.indicator_id = i.id
            JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            GROUP BY i.indicator_key
            HAVING COUNT(DISTINCT o.region_id) = 1
               AND (STDDEV(ns.score) IS NULL OR STDDEV(ns.score) < 0.001)
            ORDER BY i.indicator_key
        """)
        still_degenerate = cur.fetchall()
        if still_degenerate:
            print(f"  ⚠ Still degenerate: {[r[0] for r in still_degenerate]}")
        else:
            print("  ✓ No degenerate rank scores (all single-region indicators "
                  "now use temporal ranking)")

        # Check 2: Turnout at Kreis level
        cur.execute("""
            SELECT r.level, COUNT(*)
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            WHERE i.indicator_key = 'ce_voter_turnout_btw'
            GROUP BY r.level
        """)
        turnout_levels = dict(cur.fetchall())
        if "kreis" in turnout_levels:
            print(f"  ✓ ce_voter_turnout_btw: {turnout_levels['kreis']} "
                  f"Kreis-level observations")
        if "land" in turnout_levels:
            print(f"  ⚠ ce_voter_turnout_btw: still {turnout_levels['land']} "
                  f"Land-level observations (should be 0)")
        if not turnout_levels:
            print("  ⚠ ce_voter_turnout_btw: no observations found")

        # Check 3: NR dimension indicator count changed?
        cur.execute("""
            SELECT ROUND(AVG(norm_renego_score)::numeric, 4) AS avg_nr,
                   COUNT(norm_renego_score) AS n_nr
            FROM dri.civic_elasticity_index
            JOIN dri.regions r ON r.id = region_id
            WHERE r.level = 'kreis'
        """)
        nr = cur.fetchone()
        if nr and nr[0]:
            print(f"  ✓ NR dimension: avg={nr[0]}, coverage={nr[1]} Kreise")

        cur.close()


# ═══════════════════════════════════════════════════════════════════════
#  CLI
# ═══════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Fix rank normalization degeneracy and voter turnout level")
    parser.add_argument("--diagnose", action="store_true",
                        help="Show both issues without changing anything")
    parser.add_argument("--fix", action="store_true",
                        help="Apply both fixes")
    parser.add_argument("--rescore", action="store_true",
                        help="Re-run normalization + CEI after fixes")
    parser.add_argument("--verify", action="store_true",
                        help="Post-fix verification")
    parser.add_argument("--fix1-only", action="store_true",
                        help="Fix rank normalization only (no turnout)")
    parser.add_argument("--fix2-only", action="store_true",
                        help="Fix turnout level only (no rank)")
    args = parser.parse_args()

    if not any([args.diagnose, args.fix, args.rescore, args.verify,
                args.fix1_only, args.fix2_only]):
        parser.print_help()
        print("\nRun --diagnose first to see the issues.")
        sys.exit(0)

    if args.diagnose:
        diagnose()

    if args.fix or args.fix1_only:
        ok = fix_rank_normalization()
        if not ok:
            print("  ⚠ Rank fix failed — check models/scoring.py manually")

    if args.fix or args.fix2_only:
        ok = fix_voter_turnout()
        if not ok:
            print("  ⚠ Turnout fix incomplete — may need manual intervention")

    if args.rescore:
        rescore()

    if args.verify or args.fix or args.rescore:
        verify()

    print("\nDone.")
