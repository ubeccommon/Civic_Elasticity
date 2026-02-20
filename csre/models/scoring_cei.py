"""
CEI Scoring — Civic Elasticity Index computation.

Uses the existing normalization pipeline (models/scoring.py) to normalize
elasticity-layer indicators, then aggregates them per dimension and
computes the composite CEI.

Flow:
    1. normalize_all_indicators() already handles elasticity-layer indicators
       (since they're registered with layer='elasticity' in dri.indicators)
    2. This module reads the normalized scores, groups by dimension
       (via dri.elasticity_dimension_map), and computes per-Kreis CEI scores
    3. Results are stored in dri.civic_elasticity_index

Usage:
    python models/scoring_cei.py
    python models/scoring_cei.py --weights 0.4 0.3 0.3
"""
from utils.db import get_connection

# Default weights: equal across dimensions
DEFAULT_CEI_WEIGHTS = {
    "assoc_regen":      1 / 3,
    "bridging_capital": 1 / 3,
    "norm_renego":      1 / 3,
}


def compute_cei(weights: dict = None):
    """
    Compute the Civic Elasticity Index per Kreis per year.

    Steps:
        1. Fetch normalized scores for all elasticity-layer indicators
        2. Map each indicator to its dimension via elasticity_dimension_map
        3. Average within each dimension per (region, year)
        4. Compute weighted composite CEI
        5. Upsert into dri.civic_elasticity_index
    """
    w = weights or DEFAULT_CEI_WEIGHTS
    # Ensure weights sum to 1
    total = sum(w.values())
    w = {k: v / total for k, v in w.items()}

    print(f"\n{'='*60}")
    print(f"Computing Civic Elasticity Index (CEI)")
    print(f"  Weights: {w}")
    print(f"{'='*60}\n")

    with get_connection() as conn:
        cur = conn.cursor()

        # Step 1+2: Get normalized scores joined with dimension mapping
        cur.execute("""
            SELECT
                ns.region_id,
                ns.observed_date,
                edm.dimension,
                ns.score
            FROM dri.normalized_scores ns
            JOIN dri.indicators i ON i.id = ns.indicator_id
            JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
            WHERE i.layer = 'elasticity'
              AND ns.normalization = 'minmax'
              AND ns.score IS NOT NULL
              AND ns.region_id IS NOT NULL
            ORDER BY ns.region_id, ns.observed_date
        """)
        rows = cur.fetchall()

        if not rows:
            print("  ⚠ No normalized elasticity scores found.")
            print("  Run the scoring pipeline first: python models/scoring.py")
            cur.close()
            return 0

        print(f"  Loaded {len(rows)} normalized scores")

        # Step 3: Group by (region_id, observed_date, dimension) → average
        from collections import defaultdict

        # {(region_id, observed_date): {dimension: [scores]}}
        grouped = defaultdict(lambda: defaultdict(list))
        for region_id, obs_date, dimension, score in rows:
            grouped[(region_id, obs_date)][dimension].append(score)

        # Step 4: Compute dimension averages and weighted CEI
        import json
        inserted = 0
        weights_json = json.dumps(w)

        for (region_id, obs_date), dims in grouped.items():
            dim_scores = {}
            for dim_key in ["assoc_regen", "bridging_capital", "norm_renego"]:
                vals = dims.get(dim_key, [])
                dim_scores[dim_key] = sum(vals) / len(vals) if vals else None

            # Need at least one dimension
            available = {k: v for k, v in dim_scores.items() if v is not None}
            if not available:
                continue

            # Weighted average, re-normalizing over available dimensions
            w_sum = sum(w.get(k, 0) for k in available)
            if w_sum == 0:
                continue

            cei = sum(v * w.get(k, 0) / w_sum for k, v in available.items())

            cur.execute("""
                INSERT INTO dri.civic_elasticity_index
                    (region_id, observed_date, period_type,
                     cei_score, assoc_regen_score, bridging_capital_score,
                     norm_renego_score, dimension_weights, method)
                VALUES (%s, %s, 'annual', %s, %s, %s, %s, %s, 'weighted_mean')
                ON CONFLICT (region_id, observed_date, period_type, method)
                DO UPDATE SET
                    cei_score = EXCLUDED.cei_score,
                    assoc_regen_score = EXCLUDED.assoc_regen_score,
                    bridging_capital_score = EXCLUDED.bridging_capital_score,
                    norm_renego_score = EXCLUDED.norm_renego_score,
                    dimension_weights = EXCLUDED.dimension_weights,
                    computed_at = NOW()
            """, (
                region_id,
                obs_date,
                round(cei, 6),
                dim_scores.get("assoc_regen"),
                dim_scores.get("bridging_capital"),
                dim_scores.get("norm_renego"),
                weights_json,
            ))
            inserted += 1

        conn.commit()

        # Summary stats
        cur.execute("""
            SELECT COUNT(DISTINCT region_id), COUNT(DISTINCT observed_date)
            FROM dri.civic_elasticity_index
        """)
        n_regions, n_dates = cur.fetchone()

        cur.execute("""
            SELECT
                ROUND(AVG(cei_score)::numeric, 4),
                ROUND(MIN(cei_score)::numeric, 4),
                ROUND(MAX(cei_score)::numeric, 4)
            FROM dri.civic_elasticity_index
        """)
        avg_cei, min_cei, max_cei = cur.fetchone()

        cur.close()

    print(f"  ✓ {inserted} CEI scores computed")
    print(f"    Kreise: {n_regions}, Time periods: {n_dates}")
    print(f"    CEI range: {min_cei} – {max_cei} (mean: {avg_cei})")

    return inserted


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Compute Civic Elasticity Index")
    parser.add_argument("--weights", nargs=3, type=float,
                        metavar=("AR", "BC", "NR"),
                        help="Dimension weights (assoc_regen bridging_capital norm_renego)")
    args = parser.parse_args()

    weights = None
    if args.weights:
        weights = {
            "assoc_regen":      args.weights[0],
            "bridging_capital": args.weights[1],
            "norm_renego":      args.weights[2],
        }

    compute_cei(weights)
