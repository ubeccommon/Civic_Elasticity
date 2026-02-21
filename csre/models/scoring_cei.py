"""
Civic Elasticity Index (CEI) scoring.

Reads normalized elasticity scores, takes the LATEST value per
indicator per region, groups by dimension via elasticity_dimension_map,
and computes the weighted composite.

CEI = w₁ × mean(assoc_regen) + w₂ × mean(bridging_capital) + w₃ × mean(norm_renego)

The observed_date stored is the MAX date across all contributing
indicators (i.e., the most recent data point feeding the composite).
"""
from collections import defaultdict
from utils.db import get_connection

DEFAULT_WEIGHTS = {
    "assoc_regen": 1 / 3,
    "bridging_capital": 1 / 3,
    "norm_renego": 1 / 3,
}


def compute_cei(weights: dict = None, normalization: str = "rank"):
    """Compute CEI for all Kreise with normalized elasticity data.

    Strategy: For each (region, indicator) take the latest normalized
    score, then group by dimension and compute weighted composite.
    One CEI row per region (not per date).

    Args:
        weights: dimension weight dict (default: equal ⅓ each)
        normalization: which normalization to read ('rank', 'minmax', 'zscore')
    """
    if weights is None:
        weights = DEFAULT_WEIGHTS

    print("\n" + "=" * 60)
    print("CSRE: Computing Civic Elasticity Index (CEI)")
    print(f"  Weights: {weights}")
    print(f"  Normalization: {normalization}")
    print("=" * 60)

    with get_connection() as conn:
        cur = conn.cursor()

        # Clean stale CEI rows from previous scoring runs
        cur.execute("DELETE FROM dri.civic_elasticity_index")
        old_count = cur.rowcount
        if old_count:
            print(f"  Cleared {old_count} stale CEI rows")
        conn.commit()

        # ── Step 1: Latest normalized score per (region, indicator) ──
        # DISTINCT ON takes the most recent observed_date per combo
        # Filter by normalization method to avoid double-counting
        cur.execute("""
            SELECT DISTINCT ON (o.region_id, i.indicator_key)
                o.region_id,
                i.indicator_key,
                edm.dimension,
                ns.score,
                o.observed_date
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            JOIN dri.normalized_scores ns ON ns.observation_id = o.id
            WHERE i.layer = 'elasticity'
              AND ns.normalization = %s
            ORDER BY o.region_id, i.indicator_key, o.observed_date DESC
        """, (normalization,))

        # ── Step 2: Group by region → dimension → indicator scores ───
        # region_data[region_id] = {
        #   "assoc_regen": [score1, score2, ...],
        #   "bridging_capital": [...],
        #   "norm_renego": [...],
        #   "max_date": date,
        # }
        region_data = defaultdict(lambda: {
            "assoc_regen": [],
            "bridging_capital": [],
            "norm_renego": [],
            "max_date": None,
        })

        n_rows = 0
        for region_id, ind_key, dimension, score, obs_date in cur.fetchall():
            rd = region_data[region_id]
            if dimension in rd:
                rd[dimension].append(score)
            if rd["max_date"] is None or obs_date > rd["max_date"]:
                rd["max_date"] = obs_date
            n_rows += 1

        print(f"  {n_rows} (region, indicator) scores across "
              f"{len(region_data)} regions")

        if not region_data:
            print("  ⚠ No normalized elasticity scores — run normalization first")
            cur.close()
            return 0

        # ── Step 3: Compute dimension means & CEI composite ──────────
        # Diagnostics
        dim_coverage = defaultdict(int)
        dim_indicator_counts = defaultdict(list)

        count = 0
        for region_id, rd in region_data.items():
            assoc_scores = rd["assoc_regen"]
            bridge_scores = rd["bridging_capital"]
            norm_scores = rd["norm_renego"]

            # Dimension means (only if ≥1 indicator present)
            assoc = sum(assoc_scores) / len(assoc_scores) if assoc_scores else None
            bridge = sum(bridge_scores) / len(bridge_scores) if bridge_scores else None
            norm_r = sum(norm_scores) / len(norm_scores) if norm_scores else None

            # Track coverage
            for dim, scores in [("assoc_regen", assoc_scores),
                                 ("bridging_capital", bridge_scores),
                                 ("norm_renego", norm_scores)]:
                if scores:
                    dim_coverage[dim] += 1
                    dim_indicator_counts[dim].append(len(scores))

            # Weighted composite — re-normalize if a dimension is missing
            parts = []
            total_weight = 0
            if assoc is not None:
                parts.append(weights["assoc_regen"] * assoc)
                total_weight += weights["assoc_regen"]
            if bridge is not None:
                parts.append(weights["bridging_capital"] * bridge)
                total_weight += weights["bridging_capital"]
            if norm_r is not None:
                parts.append(weights["norm_renego"] * norm_r)
                total_weight += weights["norm_renego"]

            if total_weight == 0:
                continue

            cei = sum(parts) / total_weight
            n_total = len(assoc_scores) + len(bridge_scores) + len(norm_scores)
            n_dims = sum(1 for s in [assoc, bridge, norm_r] if s is not None)
            obs_date = rd["max_date"]

            cur.execute("""
                INSERT INTO dri.civic_elasticity_index
                    (region_id, observed_date, cei_score,
                     assoc_regen_score, bridging_capital_score,
                     norm_renego_score, n_indicators)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (region_id, observed_date)
                DO UPDATE SET
                    cei_score = EXCLUDED.cei_score,
                    assoc_regen_score = EXCLUDED.assoc_regen_score,
                    bridging_capital_score = EXCLUDED.bridging_capital_score,
                    norm_renego_score = EXCLUDED.norm_renego_score,
                    n_indicators = EXCLUDED.n_indicators,
                    computed_at = NOW()
            """, (
                region_id, obs_date, round(cei, 6),
                round(assoc, 6) if assoc is not None else None,
                round(bridge, 6) if bridge is not None else None,
                round(norm_r, 6) if norm_r is not None else None,
                n_total,
            ))
            count += 1

            if count % 1000 == 0:
                conn.commit()
                print(f"\r    {count} CEI scores computed...", end="", flush=True)

        conn.commit()
        cur.close()

    # ── Summary ───────────────────────────────────────────────
    print(f"\r    ✓ {count} CEI scores computed and stored")
    print(f"  Dimension coverage:")
    for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
        n_reg = dim_coverage.get(dim, 0)
        counts = dim_indicator_counts.get(dim, [])
        avg_k = sum(counts) / len(counts) if counts else 0
        print(f"    {dim:<20} {n_reg:>4} regions, "
              f"avg {avg_k:.1f} indicators/region")

    return count


if __name__ == "__main__":
    compute_cei()
