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


# apply_civic2: own values - Germany's index uses each indicator's own value on a 0-1 scale, not its
# rank: ranks turn small changes into large score changes (Gini 30.9 -> 28.2: rank 0.05 -> 0.89).
# Indicators without a rule here keep their rank score. V-Dem has its own 0-1 value (see below).
OWN_VALUE_SQL = """CASE i.indicator_key
                       WHEN 'voter_turnout'    THEN o.value / 100.0
                       WHEN 'gini_coefficient' THEN 1.0 - o.value / 100.0
                       ELSE ns.score END"""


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
                    # apply_civic_pages: rank per level - Länder are ranked among Länder
                    # and Kreise among Kreise within each date; Germany (AGS 00) is ranked
                    # against its own values over time. Before, Germany was ranked as one
                    # more region among the Länder, and on dates with no Land value it was
                    # alone in its partition (PERCENT_RANK 0 -> degenerate 0/1 scores).
                    partition_clause = ("PARTITION BY o.indicator_id, r.level, "
                                        "CASE WHEN r.ags_code = '00' THEN NULL ELSE o.observed_date END")
                    rank_label = "cross-sectional per level, Germany temporal"

                # apply_civic_pages: vdem index - V-Dem ranked against Germany's own values
                # since 1990 only (the series starts in 1789; the election series in 1990)
                vdem_since = ("AND o.observed_date >= DATE '1990-01-01'"
                              if ind_key.startswith("vdem_") else "")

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
                    JOIN dri.regions r ON r.id = o.region_id
                    WHERE o.indicator_id = %s
                      {vdem_since}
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
            # apply_civic_pages: neutral out - indicators without a direction
            # ("neutral") do not push the index either way; rows rebuilt per layer
            cur.execute("DELETE FROM dri.layer_indices WHERE layer = %s AND method = %s",
                        (layer, method))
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
                  AND coalesce(i.direction, 'positive') <> 'neutral'
                  -- apply_civic_pages: vdem out - V-Dem is shown on its own page, not in the index
                  AND left(i.indicator_key, 5) <> 'vdem_'
                GROUP BY i.layer, ns.region_id, ns.observed_date
                ON CONFLICT (layer, region_id, observed_date, period_type, method)
                DO UPDATE SET
                    composite_score = EXCLUDED.composite_score,
                    num_indicators = EXCLUDED.num_indicators,
                    computed_at = NOW()
            """, (method, layer, normalization))

            rows = cur.rowcount
            print(f"  ✓ {layer}: {rows} composite scores")

        # apply_civic2: own values - Germany's deep layer from the indicators' own values
        cur.execute("""
            DELETE FROM dri.layer_indices
             WHERE layer = 'deep' AND method = %s
               AND region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
        """, (method,))
        cur.execute(f"""
            INSERT INTO dri.layer_indices
                (layer, region_id, observed_date, period_type, composite_score, num_indicators, method)
            SELECT 'deep', o.region_id, o.observed_date, 'annual', AVG({OWN_VALUE_SQL}),
                   COUNT(DISTINCT o.indicator_id), %s
              FROM dri.normalized_scores ns
              JOIN dri.observations o ON o.id = ns.observation_id
              JOIN dri.indicators i ON i.id = ns.indicator_id
             WHERE o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
               AND i.layer = 'deep' AND ns.normalization = %s
               AND coalesce(i.direction, 'positive') <> 'neutral'
             GROUP BY o.region_id, o.observed_date
        """, (method, normalization))
        print(f"  ✓ deep, Germany: {cur.rowcount} scores from own values (1 - Gini/100)")

        # apply_civic_pages: vdem index - Germany's percolation layer per year from each
        # indicator's latest score within 4 years. Elections (election day) and V-Dem
        # (31 December) are on different dates, so the same-date mean above would let
        # election-only and V-Dem-only rows alternate. V-Dem enters with one index only.
        vdem_in_index = ["vdem_liberal_democracy"]
        cur.execute("""
            DELETE FROM dri.layer_indices
             WHERE layer = 'percolation' AND method = %s
               AND region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
        """, (method,))
        cur.execute("""
            WITH s AS (
                -- elections: turnout as its own share  (apply_civic2: own values)
                SELECT ns.indicator_id, """ + OWN_VALUE_SQL + """ AS score, ns.observed_date,
                       EXTRACT(YEAR FROM ns.observed_date)::int AS y
                  FROM dri.normalized_scores ns
                  JOIN dri.observations o ON o.id = ns.observation_id
                  JOIN dri.indicators i ON i.id = ns.indicator_id
                 WHERE ns.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
                   AND i.layer = 'percolation' AND ns.normalization = %(norm)s
                   AND coalesce(i.direction, 'positive') <> 'neutral'
                   AND left(i.indicator_key, 5) <> 'vdem_'
                   AND ns.score IS NOT NULL
                UNION ALL
                -- V-Dem: its own 0-1 value since 1990  (apply_civic_pages: vdem scoring)
                SELECT o.indicator_id, o.value, o.observed_date,
                       EXTRACT(YEAR FROM o.observed_date)::int
                  FROM dri.observations o
                  JOIN dri.indicators i ON i.id = o.indicator_id
                 WHERE o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
                   AND i.indicator_key = ANY(%(vdem)s)
                   AND o.observed_date >= DATE '1990-01-01' AND o.value IS NOT NULL),
            yrs AS (SELECT generate_series(min(y), max(y)) AS y FROM s),
            pick AS (
                SELECT DISTINCT ON (yrs.y, s.indicator_id) yrs.y, s.indicator_id, s.score
                  FROM yrs JOIN s ON s.y BETWEEN yrs.y - 3 AND yrs.y
                 ORDER BY yrs.y, s.indicator_id, s.observed_date DESC)
            INSERT INTO dri.layer_indices
                (layer, region_id, observed_date, period_type, composite_score, num_indicators, method)
            SELECT 'percolation', (SELECT id FROM dri.regions WHERE ags_code = '00'),
                   make_date(y, 12, 31), 'annual', AVG(score), COUNT(*), %(method)s
              FROM pick GROUP BY y
        """, {"norm": normalization, "vdem": vdem_in_index, "method": method})
        print(f"  ✓ percolation, Germany: {cur.rowcount} yearly scores (latest value per indicator "
              f"within 4 years: turnout share and {', '.join(vdem_in_index)}, own values)")

        conn.commit()
        cur.close()


def compute_overall_resilience(weights: dict = None, window_years: int = 4):
    """
    Compute the overall Democratic Resilience Index by combining layer indices.

    One row per region and year (observed_date = 1 January of that year). Each
    layer contributes its most recent composite score from the last
    `window_years` years (the year itself included); the weights are shared over
    the layers that have a value. Layers are measured on different dates
    (elections on election day, annual series on 1 January), so a same-date
    join would never combine them.  (apply_civic_pages: resilience as-of)
    """
    if weights is None:
        weights = DEFAULT_LAYER_WEIGHTS

    print(f"\n{'='*60}")
    print(f"Computing overall resilience index")
    print(f"  Weights: {weights}; window: {window_years} years (latest value per layer)")
    print(f"{'='*60}\n")

    params = {"ws": weights.get("surface", 0), "wp": weights.get("percolation", 0),
              "wd": weights.get("deep", 0), "w": int(window_years)}
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM dri.resilience_index WHERE method = 'weighted_mean'")
        cur.execute("""
            WITH li AS (
                SELECT region_id, layer, composite_score, observed_date,
                       EXTRACT(YEAR FROM observed_date)::int AS y
                  FROM dri.layer_indices
                 WHERE method = 'equal_weight_mean' AND composite_score IS NOT NULL
            ),
            yrs AS (
                SELECT region_id, generate_series(min(y), max(y)) AS y
                  FROM li GROUP BY region_id
            ),
            pick AS (
                SELECT DISTINCT ON (yrs.region_id, yrs.y, li.layer)
                       yrs.region_id, yrs.y, li.layer, li.composite_score, li.y AS src_y
                  FROM yrs
                  JOIN li ON li.region_id IS NOT DISTINCT FROM yrs.region_id
                         AND li.y BETWEEN yrs.y - (%(w)s - 1) AND yrs.y
                 ORDER BY yrs.region_id, yrs.y, li.layer, li.observed_date DESC
            ),
            agg AS (
                SELECT region_id, y,
                       max(composite_score) FILTER (WHERE layer = 'surface')     AS s,
                       max(composite_score) FILTER (WHERE layer = 'percolation') AS p,
                       max(composite_score) FILTER (WHERE layer = 'deep')        AS d,
                       max(src_y) FILTER (WHERE layer = 'surface')     AS sy,
                       max(src_y) FILTER (WHERE layer = 'percolation') AS py,
                       max(src_y) FILTER (WHERE layer = 'deep')        AS dy
                  FROM pick GROUP BY region_id, y
            )
            INSERT INTO dri.resilience_index
                (region_id, observed_date, period_type, overall_score,
                 surface_score, percolation_score, deep_score, layer_weights, method)
            SELECT region_id, make_date(y, 1, 1), 'annual',
                   (coalesce(s * %(ws)s, 0) + coalesce(p * %(wp)s, 0) + coalesce(d * %(wd)s, 0))
                   / ((CASE WHEN s IS NULL THEN 0 ELSE %(ws)s END)
                    + (CASE WHEN p IS NULL THEN 0 ELSE %(wp)s END)
                    + (CASE WHEN d IS NULL THEN 0 ELSE %(wd)s END)),
                   s, p, d,
                   jsonb_build_object(
                       'surface', %(ws)s, 'percolation', %(wp)s, 'deep', %(wd)s,
                       'window_years', %(w)s,
                       'source_year', jsonb_strip_nulls(jsonb_build_object(
                           'surface', sy, 'percolation', py, 'deep', dy))),
                   'weighted_mean'
              FROM agg
             WHERE (CASE WHEN s IS NULL THEN 0 ELSE %(ws)s END)
                 + (CASE WHEN p IS NULL THEN 0 ELSE %(wp)s END)
                 + (CASE WHEN d IS NULL THEN 0 ELSE %(wd)s END) > 0
        """, params)
        inserted = cur.rowcount
        # apply_civic_pages: vdem scoring - Germany computed both ways, for comparison
        # (apply_civic2: own values): *_value with each indicator's own value, as used above;
        # *_rank with all indicators ranked against Germany's own values
        compared = 0
        cur.execute("SELECT to_regclass('dri.resilience_vdem_compare')")
        if cur.fetchone()[0]:
            cur.execute("DELETE FROM dri.resilience_vdem_compare")
            cur.execute("""
                INSERT INTO dri.resilience_vdem_compare
                    (year, lib_value, lib_rank_score, percolation_value, percolation_rank,
                     overall_value, overall_rank)
                SELECT year, lib_value, lib_rank, p_value, p_rank, o_value, o_rank FROM (
WITH nat AS (SELECT id FROM dri.regions WHERE ags_code = '00'),
el AS (
  SELECT ns.indicator_id, ns.score, """ + OWN_VALUE_SQL + """ AS own, ns.observed_date,
         EXTRACT(YEAR FROM ns.observed_date)::int AS y
    FROM dri.normalized_scores ns JOIN dri.indicators i ON i.id = ns.indicator_id
    JOIN dri.observations o ON o.id = ns.observation_id
   WHERE ns.region_id = (SELECT id FROM nat) AND i.layer = 'percolation' AND ns.normalization = 'rank'
     AND coalesce(i.direction, 'positive') <> 'neutral' AND left(i.indicator_key, 5) <> 'vdem_'
     AND ns.score IS NOT NULL),
deep_rank AS (
  SELECT ns.observed_date, EXTRACT(YEAR FROM ns.observed_date)::int AS y, avg(ns.score) AS score
    FROM dri.normalized_scores ns JOIN dri.indicators i ON i.id = ns.indicator_id
   WHERE ns.region_id = (SELECT id FROM nat) AND i.layer = 'deep' AND ns.normalization = 'rank'
     AND coalesce(i.direction, 'positive') <> 'neutral'
   GROUP BY ns.observed_date),
lib AS (
  SELECT o.value, ns.score AS rank_score, o.observed_date, EXTRACT(YEAR FROM o.observed_date)::int AS y
    FROM dri.observations o JOIN dri.indicators i ON i.id = o.indicator_id
    LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id AND ns.normalization = 'rank'
   WHERE o.region_id = (SELECT id FROM nat) AND i.indicator_key = 'vdem_liberal_democracy'
     AND o.observed_date >= DATE '1990-01-01' AND o.value IS NOT NULL),
yrs AS (SELECT generate_series(GREATEST((SELECT min(y) FROM el), 1990),
                               (SELECT max(y) FROM (SELECT y FROM el UNION ALL SELECT y FROM lib) u)) AS y),
deep_pick AS (SELECT DISTINCT ON (yrs.y) yrs.y, deep_rank.score AS deep_score
                FROM yrs JOIN deep_rank ON deep_rank.y BETWEEN yrs.y - (%(w)s - 1) AND yrs.y
               ORDER BY yrs.y, deep_rank.observed_date DESC),
el_pick AS (SELECT DISTINCT ON (yrs.y, el.indicator_id) yrs.y, el.score, el.own
              FROM yrs JOIN el ON el.y BETWEEN yrs.y - (%(w)s - 1) AND yrs.y
             ORDER BY yrs.y, el.indicator_id, el.observed_date DESC),
lib_pick AS (SELECT DISTINCT ON (yrs.y) yrs.y, lib.value, lib.rank_score
               FROM yrs JOIN lib ON lib.y BETWEEN yrs.y - (%(w)s - 1) AND yrs.y
              ORDER BY yrs.y, lib.observed_date DESC),
el_agg AS (SELECT y, sum(score) AS s, sum(own) AS so, count(*) AS n FROM el_pick GROUP BY y),
p AS (SELECT yrs.y, l.value AS lib_value, l.rank_score AS lib_rank,
             (coalesce(e.so, 0) + l.value) / (coalesce(e.n, 0) + 1) AS p_value,
             (coalesce(e.s, 0) + l.rank_score) / (coalesce(e.n, 0) + 1) AS p_rank
        FROM yrs LEFT JOIN el_agg e USING (y) LEFT JOIN lib_pick l USING (y)),
ri AS (SELECT EXTRACT(YEAR FROM observed_date)::int AS y, deep_score, surface_score
         FROM dri.resilience_index WHERE region_id = (SELECT id FROM nat) AND method = 'weighted_mean')
SELECT p.y AS year, p.lib_value, p.lib_rank, p.p_value, p.p_rank,
       (coalesce(ri.surface_score * %(ws)s, 0) + p.p_value * %(wp)s + coalesce(ri.deep_score * %(wd)s, 0))
         / (CASE WHEN ri.surface_score IS NULL THEN 0 ELSE %(ws)s END + %(wp)s
            + CASE WHEN ri.deep_score IS NULL THEN 0 ELSE %(wd)s END) AS o_value,
       (coalesce(ri.surface_score * %(ws)s, 0) + p.p_rank * %(wp)s + coalesce(dp.deep_score * %(wd)s, 0))
         / (CASE WHEN ri.surface_score IS NULL THEN 0 ELSE %(ws)s END + %(wp)s
            + CASE WHEN dp.deep_score IS NULL THEN 0 ELSE %(wd)s END) AS o_rank
  FROM p LEFT JOIN ri USING (y) LEFT JOIN deep_pick dp USING (y) WHERE p.lib_value IS NOT NULL
) x
            """, params)
            compared = cur.rowcount
        conn.commit()
        cur.close()

    print(f"  ✓ {inserted} overall resilience scores computed"
          + (f"; {compared} years in dri.resilience_vdem_compare" if compared else ""))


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
