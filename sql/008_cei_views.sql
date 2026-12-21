-- ============================================================================
-- 008_cei_views.sql
-- Tables and views used by the dashboard, the static site and the public WMS.
-- Needs 001 and 004. Safe to run again: nothing is dropped and no existing rows change.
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
  'latest value within 4 years; without the values in dri.cei_exclusions; CEI = mean of the three dimension means.';

-- ── Values that do not count in the CEI ─────────────────────────────────────
-- Net migration in Kreise with a reception centre for refugees: people are registered there and then move on
-- to other Kreise, which the statistics count as moves within Germany. Listed are the Kreise that have such a
-- centre and lost more than 20 per 1,000 inhabitants in 2023. The rank scores of all Kreise stay as they are;
-- in these 22, Bridging Capital is the mean of the other two indicators.
CREATE TABLE IF NOT EXISTS dri.cei_exclusions (
    indicator_key text NOT NULL,
    ags_code      text NOT NULL,
    place         text NOT NULL,
    source        text NOT NULL,
    PRIMARY KEY (indicator_key, ags_code)
);
COMMENT ON TABLE dri.cei_exclusions IS
  'Values that do not count in the CEI. ce_net_migration: Kreise with a reception centre for refugees (place) and '
  'net migration below -20 per 1,000 inhabitants in 2023; source: who names the centre (BAMF list of locations, Land).';
INSERT INTO dri.cei_exclusions (indicator_key, ags_code, place, source) VALUES
  ('ce_net_migration', '01004', 'Neumünster', 'Land Schleswig-Holstein'),
  ('ce_net_migration', '03159', 'Friedland', 'Land Niedersachsen'),
  ('ce_net_migration', '03358', 'Bad Fallingbostel', 'Land Niedersachsen'),
  ('ce_net_migration', '03459', 'Bramsche', 'BAMF'),
  ('ce_net_migration', '05116', 'Mönchengladbach', 'BAMF'),
  ('ce_net_migration', '05314', 'Bonn', 'BAMF'),
  ('ce_net_migration', '05711', 'Bielefeld', 'BAMF'),
  ('ce_net_migration', '06531', 'Gießen', 'BAMF'),
  ('ce_net_migration', '07211', 'Trier', 'BAMF'),
  ('ce_net_migration', '07318', 'Speyer', 'Land Rheinland-Pfalz'),
  ('ce_net_migration', '08221', 'Heidelberg', 'BAMF'),
  ('ce_net_migration', '08311', 'Freiburg', 'Land Baden-Württemberg'),
  ('ce_net_migration', '08437', 'Sigmaringen', 'Land Baden-Württemberg'),
  ('ce_net_migration', '09271', 'Deggendorf', 'BAMF'),
  ('ce_net_migration', '09362', 'Regensburg', 'BAMF'),
  ('ce_net_migration', '09461', 'Bamberg', 'BAMF'),
  ('ce_net_migration', '09573', 'Zirndorf', 'BAMF'),
  ('ce_net_migration', '09678', 'Geldersheim/Niederwerrn', 'BAMF'),
  ('ce_net_migration', '12067', 'Eisenhüttenstadt', 'Land Brandenburg'),
  ('ce_net_migration', '13004', 'Schwerin', 'BAMF'),
  ('ce_net_migration', '15085', 'Halberstadt', 'BAMF'),
  ('ce_net_migration', '16054', 'Suhl', 'BAMF')
ON CONFLICT DO NOTHING;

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
     AND NOT EXISTS (SELECT 1 FROM dri.cei_exclusions x WHERE x.indicator_key = i.indicator_key AND x.ags_code = r.ags_code)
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
  'CEI per Kreis, version 1, from Kreis-level indicators only: 8 INKAR indicators and Bundestag turnout, '
  'without the values in dri.cei_exclusions. Same formula as compute_cei.';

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
     AND NOT EXISTS (SELECT 1 FROM dri.cei_exclusions x WHERE x.indicator_key = i.indicator_key AND x.ags_code = r.ags_code)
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
  'CEI per Kreis incl. Land-level indicators, without the association register and the values in dri.cei_exclusions. '
  'Same formula as compute_cei.';

-- ── Land boundaries for the map ─────────────────────────────────────────────
CREATE OR REPLACE VIEW dri.v_land_3035 AS
SELECT ags_code, name, ST_Transform(geom, 3035)::geometry(MultiPolygon, 3035) AS geom
  FROM dri.regions WHERE level = 'land' AND geom IS NOT NULL;
