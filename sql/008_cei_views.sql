-- ============================================================================
-- 008_cei_views.sql
-- Tables and views used by the dashboard, the static site and the public WMS.
-- Needs 001 and 004. Safe to run again: nothing is dropped and no rows change.
-- ============================================================================

-- ── Yearly CEI per Kreis (Elasticity Trends page) ───────────────────────────
CREATE TABLE IF NOT EXISTS dri.cei_kreis_yearly (
    region_id              integer NOT NULL REFERENCES dri.regions(id),
    year                   integer NOT NULL,
    cei_score              double precision,
    assoc_regen_score      double precision,
    bridging_capital_score double precision,
    norm_renego_score      double precision,
    n_indicators           integer,
    method                 text NOT NULL,
    computed_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (region_id, year)
);
COMMENT ON TABLE dri.cei_kreis_yearly IS
  'Yearly CEI per Kreis 2017-2023 from the 8 INKAR indicators (ce_gdp_capacity, ce_pop_density, ce_unemployment_inv, ce_child_poverty_inv, ce_net_migration, ce_sgb2_inv, ce_broadband, ce_physician_density); '
  'each indicator ranked over all Kreis-years 2014-2023 (PERCENT_RANK, 1 - score for negative), '
  'latest value within 4 years; CEI = mean of the three dimension means.';

-- ── Germany's resilience index and its rank-based comparison ────────────────
CREATE TABLE IF NOT EXISTS dri.resilience_vdem_compare (
    year              integer PRIMARY KEY,
    lib_value         double precision,
    lib_rank_score    double precision,
    percolation_value double precision,
    percolation_rank  double precision,
    overall_value     double precision,
    overall_rank      double precision,
    computed_at       timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE dri.resilience_vdem_compare IS
  'Germany per year, scored two ways: *_value = each indicator with its own value (the resilience index), '
  '*_rank = all indicators ranked against Germany''s own values (comparison). Rebuilt by models/scoring.py.';

-- ── CEI per Kreis, Kreis-level indicators only (public WMS, site default) ───
-- Left out: four indicators with one value per Land, copied to its Kreise, and
-- the two association-register indicators (placement under revision).
CREATE OR REPLACE VIEW dri.v_cei_kreis_only_3035 AS
WITH latest AS (
  SELECT DISTINCT ON (o.region_id, i.indicator_key)
         o.region_id, i.indicator_key, edm.dimension, ns.score, o.observed_date
    FROM dri.observations o
    JOIN dri.indicators i ON i.id = o.indicator_id
    JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
    JOIN dri.normalized_scores ns ON ns.observation_id = o.id AND ns.normalization = 'rank'
    JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
   WHERE i.layer = 'elasticity'
     AND i.indicator_key <> ALL (ARRAY['ce_volunteer_rate', 'ce_citizen_initiatives', 'ce_initiative_success_rate', 'ce_local_media_density', 'ce_verein_density', 'ce_verein_diversity']::text[])
   ORDER BY o.region_id, i.indicator_key, o.observed_date DESC),
dims AS (
  SELECT region_id, dimension, avg(score) AS s, count(*) AS n, max(observed_date) AS d
    FROM latest GROUP BY region_id, dimension),
cei AS (
  SELECT region_id, avg(s) AS cei,
         max(s) FILTER (WHERE dimension = 'assoc_regen')      AS assoc,
         max(s) FILTER (WHERE dimension = 'bridging_capital') AS bridge,
         max(s) FILTER (WHERE dimension = 'norm_renego')      AS norm_r,
         sum(n) AS n_ind, max(d) AS d
    FROM dims GROUP BY region_id)
SELECT r.ags_code, r.name AS kreis_name, l.name AS bundesland, c.d AS observed_date,
       round(c.cei::numeric, 3)    AS cei_score,
       round(c.assoc::numeric, 3)  AS assoc_regen_score,
       round(c.bridge::numeric, 3) AS bridging_capital_score,
       round(c.norm_r::numeric, 3) AS norm_renego_score,
       c.n_ind::int AS n_indicators,
       ST_Transform(r.geom, 3035)::geometry(MultiPolygon, 3035) AS geom
  FROM cei c
  JOIN dri.regions r ON r.id = c.region_id
  LEFT JOIN dri.regions l ON l.ags_code = r.parent_ags AND l.level = 'land';
COMMENT ON VIEW dri.v_cei_kreis_only_3035 IS
  'CEI per Kreis from Kreis-level indicators only: 8 INKAR indicators and Bundestag turnout. '
  'Same formula as compute_cei.';

-- ── CEI per Kreis, including the four Land-level indicators ─────────────────
CREATE OR REPLACE VIEW dri.v_cei_kreis_3035 AS
WITH latest AS (
  SELECT DISTINCT ON (o.region_id, i.indicator_key)
         o.region_id, i.indicator_key, edm.dimension, ns.score, o.observed_date
    FROM dri.observations o
    JOIN dri.indicators i ON i.id = o.indicator_id
    JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
    JOIN dri.normalized_scores ns ON ns.observation_id = o.id AND ns.normalization = 'rank'
    JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
   WHERE i.layer = 'elasticity'
     AND i.indicator_key <> ALL (ARRAY['ce_verein_density', 'ce_verein_diversity']::text[])
   ORDER BY o.region_id, i.indicator_key, o.observed_date DESC),
dims AS (
  SELECT region_id, dimension, avg(score) AS s, count(*) AS n, max(observed_date) AS d
    FROM latest GROUP BY region_id, dimension),
cei AS (
  SELECT region_id, avg(s) AS cei,
         max(s) FILTER (WHERE dimension = 'assoc_regen')      AS assoc,
         max(s) FILTER (WHERE dimension = 'bridging_capital') AS bridge,
         max(s) FILTER (WHERE dimension = 'norm_renego')      AS norm_r,
         sum(n) AS n_ind, max(d) AS d
    FROM dims GROUP BY region_id)
SELECT r.ags_code, r.name AS kreis_name, l.name AS bundesland, c.d AS observed_date,
       round(c.cei::numeric, 3)    AS cei_score,
       round(c.assoc::numeric, 3)  AS assoc_regen_score,
       round(c.bridge::numeric, 3) AS bridging_capital_score,
       round(c.norm_r::numeric, 3) AS norm_renego_score,
       c.n_ind::int AS n_indicators,
       ST_Transform(r.geom, 3035)::geometry(MultiPolygon, 3035) AS geom
  FROM cei c
  JOIN dri.regions r ON r.id = c.region_id
  LEFT JOIN dri.regions l ON l.ags_code = r.parent_ags AND l.level = 'land';
COMMENT ON VIEW dri.v_cei_kreis_3035 IS
  'CEI per Kreis incl. Land-level indicators, without the association register. Same formula as compute_cei.';

-- ── Land boundaries for the map ─────────────────────────────────────────────
CREATE OR REPLACE VIEW dri.v_land_3035 AS
SELECT ags_code, name, ST_Transform(geom, 3035)::geometry(MultiPolygon, 3035) AS geom
  FROM dri.regions WHERE level = 'land' AND geom IS NOT NULL;
