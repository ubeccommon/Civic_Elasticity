"""
Yearly CEI per Kreis, 2017-2023, for the Elasticity Trends page.

Uses the eight INKAR indicators of the CEI. Turnout is left out, because it exists only for
election years. It differs from the CEI on the map in two ways: each indicator is ranked over
all Kreis-years 2014-2023 together, so that years can be compared, and a year uses the latest
value within four years. CEI = mean of the three dimension means, all three required.
Values listed in dri.cei_exclusions keep their place in the ranking but do not count.

Usage:
    python -m csre.models.cei_yearly
"""
from utils.db import get_connection

METHOD = "pooled_rank_8inkar_asof4"

SELECT_SQL = """
WITH obs AS (
  SELECT o.region_id, i.indicator_key AS k, edm.dimension AS dim,
         coalesce(i.direction, 'positive') AS dir,
         EXTRACT(YEAR FROM o.observed_date)::int AS y, avg(o.value) AS v
    FROM dri.observations o
    JOIN dri.indicators i ON i.id = o.indicator_id
    JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
    JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
   WHERE i.indicator_key IN ('ce_gdp_capacity', 'ce_pop_density', 'ce_unemployment_inv', 'ce_child_poverty_inv', 'ce_net_migration', 'ce_sgb2_inv', 'ce_broadband', 'ce_physician_density')
     AND o.value IS NOT NULL
     AND EXTRACT(YEAR FROM o.observed_date) BETWEEN 2014 AND 2023
   GROUP BY 1, 2, 3, 4, 5),
scored AS (      -- ranked over all Kreis-years of the indicator together
  SELECT obs.*, CASE WHEN dir = 'negative' THEN 1.0 - PERCENT_RANK() OVER (PARTITION BY k ORDER BY v)
                     ELSE PERCENT_RANK() OVER (PARTITION BY k ORDER BY v) END AS s
    FROM obs),
yrs AS (SELECT generate_series(2017, 2023) AS y),
pick AS (        -- latest value of each indicator within the window
  SELECT DISTINCT ON (sc.region_id, yrs.y, sc.k) sc.region_id, yrs.y, sc.k, sc.dim, sc.s
    FROM yrs JOIN scored sc ON sc.y BETWEEN yrs.y - 3 AND yrs.y
    JOIN dri.regions r ON r.id = sc.region_id
   WHERE NOT EXISTS (SELECT 1 FROM dri.cei_exclusions x WHERE x.indicator_key = sc.k AND x.ags_code = r.ags_code)
   ORDER BY sc.region_id, yrs.y, sc.k, sc.y DESC),
dims AS (SELECT region_id, y, dim, avg(s) AS ds, count(*) AS n FROM pick GROUP BY 1, 2, 3),
cei AS (
  SELECT region_id, y, avg(ds) AS cei,
         max(ds) FILTER (WHERE dim = 'assoc_regen') AS assoc,
         max(ds) FILTER (WHERE dim = 'bridging_capital') AS bridge,
         max(ds) FILTER (WHERE dim = 'norm_renego') AS norm_r,
         sum(n)::int AS n_ind, count(*) AS n_dim
    FROM dims GROUP BY 1, 2)
SELECT region_id, y AS year, cei AS cei_score, assoc AS assoc_regen_score, bridge AS bridging_capital_score,
       norm_r AS norm_renego_score, n_ind AS n_indicators
  FROM cei WHERE n_dim = 3
"""


def compute_cei_yearly():
    """Rebuild dri.cei_kreis_yearly in one transaction. Returns the number of rows."""
    print("\nCSRE: yearly CEI per Kreis")
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM dri.cei_kreis_yearly")
        cur.execute(f"""
            INSERT INTO dri.cei_kreis_yearly
                (region_id, year, cei_score, assoc_regen_score, bridging_capital_score,
                 norm_renego_score, n_indicators, method)
            SELECT region_id, year, cei_score, assoc_regen_score, bridging_capital_score,
                   norm_renego_score, n_indicators, '{METHOD}'
              FROM ({SELECT_SQL}) x
        """)
        count = cur.rowcount
        cur.execute("SELECT year, count(*), avg(cei_score) FROM dri.cei_kreis_yearly GROUP BY year ORDER BY year")
        for year, n, mean in cur.fetchall():
            print(f"  ✓ {year}: {n} Kreise, mean {mean:.3f}")
        conn.commit()
        cur.close()
    return count


if __name__ == "__main__":
    compute_cei_yearly()
