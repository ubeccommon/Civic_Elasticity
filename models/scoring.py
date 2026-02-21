"""
Normalization and composite index computation.

Transforms raw observations into 0–1 resilience scores
and aggregates them into layer-level and overall indices.

Methods:
    minmax:  (value - min) / (max - min)           — original, simple
    rank:    PERCENT_RANK across Kreise per year    — robust to skew (OECD/JRC standard)
    zscore:  0.5 + 0.5 × (value - μ) / σ           — preserves distance information

All methods are direction-adjusted: for 'negative' indicators the score
is inverted so that higher always means 'better for resilience/elasticity'.
"""
from datetime import date
from utils.db import get_connection

# Default layer weights for overall resilience index
DEFAULT_LAYER_WEIGHTS = {
    "surface": 0.20,      # fast-moving signals
    "percolation": 0.40,  # medium-term dynamics
    "deep": 0.40,         # structural foundations
}


def normalize_all_indicators(method: str = "minmax"):
    """
    Compute normalized 0–1 scores for all observations.
    Direction-adjusted: for 'negative' indicators, score is inverted
    so that higher always means 'better for resilience'.

    Methods:
        minmax: (value - min) / (max - min)
        rank:   PERCENT_RANK() — uniform [0,1], robust to skew
        zscore: (value - mean) / std
    """
    print(f"\n{'='*60}")
    print(f"Normalizing indicators (method: {method})")
    print(f"{'='*60}\n")

    with get_connection() as conn:
        cur = conn.cursor()

        # Get all indicators
        cur.execute("""
            SELECT id, indicator_key, direction, min_expected, max_expected
            FROM dri.indicators
        """)
        indicators = cur.fetchall()

        total = 0
        for ind_id, ind_key, direction, min_exp, max_exp in indicators:
            # Get stats for this indicator (needed for z-score column + logging)
            cur.execute("""
                SELECT MIN(value), MAX(value), AVG(value), STDDEV(value), COUNT(*)
                FROM dri.observations
                WHERE indicator_id = %s
            """, (ind_id,))
            stats = cur.fetchone()
            val_min, val_max, val_mean, val_std, count = stats

            if count == 0 or val_min is None:
                continue

            z_expr = f"(o.value - {val_mean}) / NULLIF({val_std}, 0)"

            if method == "rank":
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
                """, (method, ind_id))

            elif method == "minmax":
                # ── Min-max normalization (original) ──────────────
                norm_min = min_exp if min_exp is not None else val_min
                norm_max = max_exp if max_exp is not None else val_max
                range_val = norm_max - norm_min

                if range_val == 0:
                    continue

                if direction == "negative":
                    score_expr = f"1.0 - LEAST(1.0, GREATEST(0.0, (o.value - {norm_min}) / {range_val}))"
                else:
                    score_expr = f"LEAST(1.0, GREATEST(0.0, (o.value - {norm_min}) / {range_val}))"

                cur.execute(f"""
                    INSERT INTO dri.normalized_scores
                        (observation_id, indicator_id, region_id,
                         observed_date, score, z_score, normalization)
                    SELECT
                        o.id,
                        o.indicator_id,
                        o.region_id,
                        o.observed_date,
                        {score_expr},
                        {z_expr},
                        %s
                    FROM dri.observations o
                    WHERE o.indicator_id = %s
                    ON CONFLICT (observation_id, normalization)
                    DO UPDATE SET
                        score = EXCLUDED.score,
                        z_score = EXCLUDED.z_score,
                        computed_at = NOW()
                """, (method, ind_id))

            elif method == "zscore":
                # ── Z-score normalization ─────────────────────────
                if val_std is None or val_std == 0:
                    continue
                score_expr = f"LEAST(1.0, GREATEST(0.0, 0.5 + 0.5 * (o.value - {val_mean}) / {val_std}))"
                if direction == "negative":
                    score_expr = f"1.0 - ({score_expr})"

                cur.execute(f"""
                    INSERT INTO dri.normalized_scores
                        (observation_id, indicator_id, region_id,
                         observed_date, score, z_score, normalization)
                    SELECT
                        o.id,
                        o.indicator_id,
                        o.region_id,
                        o.observed_date,
                        {score_expr},
                        {z_expr},
                        %s
                    FROM dri.observations o
                    WHERE o.indicator_id = %s
                    ON CONFLICT (observation_id, normalization)
                    DO UPDATE SET
                        score = EXCLUDED.score,
                        z_score = EXCLUDED.z_score,
                        computed_at = NOW()
                """, (method, ind_id))

            else:
                print(f"  ⚠ Unknown method: {method}")
                continue

            rows = cur.rowcount
            total += rows
            dir_label = f"dir={direction}" if direction != "positive" else ""
            rank_info = f", {rank_label}" if method == "rank" else ""
            print(f"  ✓ {ind_key}: {rows} scores "
                  f"({method}{rank_info}, range={val_min:.2f}–{val_max:.2f}"
                  f"{', ' + dir_label if dir_label else ''})")

        conn.commit()
        cur.close()

    print(f"\n  Total: {total} normalized scores computed")


def compute_layer_indices(method: str = "equal_weight_mean",
                          normalization: str = "minmax"):
    """
    Aggregate normalized indicator scores into layer-level composite indices.
    One score per layer per region per time period.

    Args:
        method: aggregation method name stored in the table
        normalization: which normalization to read from ('minmax', 'rank', 'zscore')
    """
    print(f"\n{'='*60}")
    print(f"Computing layer indices (method: {method}, norm: {normalization})")
    print(f"{'='*60}\n")

    with get_connection() as conn:
        cur = conn.cursor()

        for layer in ["surface", "percolation", "deep"]:
            cur.execute("""
                INSERT INTO dri.layer_indices
                    (layer, region_id, observed_date, period_type,
                     composite_score, num_indicators, method)
                SELECT
                    i.layer,
                    ns.region_id,
                    ns.observed_date,
                    'annual',
                    AVG(ns.score),
                    COUNT(DISTINCT ns.indicator_id),
                    %s
                FROM dri.normalized_scores ns
                JOIN dri.indicators i ON i.id = ns.indicator_id
                WHERE i.layer = %s
                  AND ns.normalization = %s
                GROUP BY i.layer, ns.region_id, ns.observed_date
                ON CONFLICT (layer, region_id, observed_date, period_type, method)
                DO UPDATE SET
                    composite_score = EXCLUDED.composite_score,
                    num_indicators = EXCLUDED.num_indicators,
                    computed_at = NOW()
            """, (method, layer, normalization))

            rows = cur.rowcount
            print(f"  ✓ {layer}: {rows} composite scores")

        conn.commit()
        cur.close()


def compute_overall_resilience(weights: dict = None):
    """
    Compute the overall Democratic Resilience Index by combining layer indices.
    """
    if weights is None:
        weights = DEFAULT_LAYER_WEIGHTS

    print(f"\n{'='*60}")
    print(f"Computing overall resilience index")
    print(f"  Weights: {weights}")
    print(f"{'='*60}\n")

    with get_connection() as conn:
        cur = conn.cursor()

        # Get all unique (region, date) combinations from layer indices
        cur.execute("""
            SELECT DISTINCT region_id, observed_date
            FROM dri.layer_indices
            ORDER BY observed_date
        """)
        combos = cur.fetchall()

        inserted = 0
        for region_id, obs_date in combos:
            # Get layer scores
            cur.execute("""
                SELECT layer, composite_score
                FROM dri.layer_indices
                WHERE region_id IS NOT DISTINCT FROM %s
                  AND observed_date = %s
                  AND method = 'equal_weight_mean'
            """, (region_id, obs_date))
            layer_scores = dict(cur.fetchall())

            if not layer_scores:
                continue

            # Weighted average (only for layers with data)
            total_weight = 0
            weighted_sum = 0
            for layer, weight in weights.items():
                if layer in layer_scores:
                    weighted_sum += layer_scores[layer] * weight
                    total_weight += weight

            if total_weight == 0:
                continue

            overall = weighted_sum / total_weight

            cur.execute("""
                INSERT INTO dri.resilience_index
                    (region_id, observed_date, period_type, overall_score,
                     surface_score, percolation_score, deep_score,
                     layer_weights, method)
                VALUES (%s, %s, 'annual', %s, %s, %s, %s, %s, 'weighted_mean')
                ON CONFLICT (region_id, observed_date, period_type, method)
                DO UPDATE SET
                    overall_score = EXCLUDED.overall_score,
                    surface_score = EXCLUDED.surface_score,
                    percolation_score = EXCLUDED.percolation_score,
                    deep_score = EXCLUDED.deep_score,
                    computed_at = NOW()
            """, (
                region_id, obs_date, overall,
                layer_scores.get("surface"),
                layer_scores.get("percolation"),
                layer_scores.get("deep"),
                str(weights).replace("'", '"'),
            ))
            inserted += 1

        conn.commit()
        cur.close()

    print(f"  ✓ {inserted} overall resilience scores computed")


def run_scoring_pipeline(normalization: str = "rank"):
    """Run the full normalization and scoring pipeline.

    Args:
        normalization: 'rank' (default, OECD/JRC standard) or 'minmax' (original)
    """
    normalize_all_indicators(method=normalization)
    compute_layer_indices(normalization=normalization)
    compute_overall_resilience()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="DRI/CEI scoring pipeline")
    parser.add_argument("--method", choices=["rank", "minmax", "zscore"],
                        default="rank",
                        help="Normalization method (default: rank)")
    args = parser.parse_args()
    run_scoring_pipeline(normalization=args.method)
