-- ============================================================================
-- Democratic Resilience Index — PostGIS Views
-- For use with QGIS, MapServer, GeoServer, or any OGC-compatible client.
--
-- These views join geometry with indicator data so GIS tools can display
-- choropleth maps, spatial queries, and time-series analysis directly.
--
-- Usage in QGIS:
--   Layer → Add Layer → Add PostGIS Layers → connect to DB → select view
-- ============================================================================

-- ─── View: Bundesland geometries with latest resilience index ────────────────
CREATE OR REPLACE VIEW dri.v_bundesland_resilience AS
SELECT
    r.id AS region_id,
    r.ags_code,
    r.name,
    r.area_km2,
    r.population,
    ri.observed_date,
    ri.overall_score,
    ri.surface_score,
    ri.percolation_score,
    ri.deep_score,
    r.geom
FROM dri.regions r
LEFT JOIN LATERAL (
    SELECT *
    FROM dri.resilience_index ri2
    WHERE ri2.region_id = r.id
    ORDER BY ri2.observed_date DESC
    LIMIT 1
) ri ON true
WHERE r.level IN ('bund', 'land')
  AND r.geom IS NOT NULL;

COMMENT ON VIEW dri.v_bundesland_resilience IS
    'Latest resilience index per Bundesland with geometry for choropleth rendering';


-- ─── View: Bundesland resilience time series (all years) ─────────────────────
CREATE OR REPLACE VIEW dri.v_bundesland_resilience_ts AS
SELECT
    r.id AS region_id,
    r.ags_code,
    r.name,
    r.area_km2,
    r.population,
    ri.observed_date,
    EXTRACT(YEAR FROM ri.observed_date)::int AS year,
    ri.overall_score,
    ri.surface_score,
    ri.percolation_score,
    ri.deep_score,
    r.geom
FROM dri.regions r
JOIN dri.resilience_index ri ON ri.region_id = r.id
WHERE r.level IN ('bund', 'land')
  AND r.geom IS NOT NULL
ORDER BY r.ags_code, ri.observed_date;

COMMENT ON VIEW dri.v_bundesland_resilience_ts IS
    'Full resilience index time series per Bundesland with geometry';


-- ─── View: Latest indicator scores per Bundesland ────────────────────────────
CREATE OR REPLACE VIEW dri.v_bundesland_indicators AS
SELECT
    r.ags_code,
    r.name AS region_name,
    i.indicator_key,
    i.layer,
    i.name AS indicator_name,
    i.direction,
    o.observed_date,
    o.value AS raw_value,
    ns.score AS normalized_score,
    r.geom
FROM dri.regions r
JOIN dri.observations o ON o.region_id = r.id
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE r.level = 'land'
  AND r.geom IS NOT NULL
ORDER BY r.ags_code, i.indicator_key, o.observed_date;

COMMENT ON VIEW dri.v_bundesland_indicators IS
    'All indicator observations per Bundesland with geometry for thematic mapping';


-- ─── View: Layer composite scores per Bundesland ─────────────────────────────
CREATE OR REPLACE VIEW dri.v_bundesland_layers AS
SELECT
    r.ags_code,
    r.name,
    li.layer,
    li.observed_date,
    EXTRACT(YEAR FROM li.observed_date)::int AS year,
    li.composite_score,
    li.num_indicators,
    r.geom
FROM dri.regions r
JOIN dri.layer_indices li ON li.region_id = r.id
WHERE r.level = 'land'
  AND r.geom IS NOT NULL
ORDER BY r.ags_code, li.layer, li.observed_date;

COMMENT ON VIEW dri.v_bundesland_layers IS
    'Layer-level composite scores per Bundesland for layered choropleth maps';


-- ─── View: Election results per Bundesland (latest) ─────────────────────────
CREATE OR REPLACE VIEW dri.v_bundesland_elections AS
SELECT DISTINCT ON (r.ags_code, i.indicator_key)
    r.ags_code,
    r.name AS region_name,
    i.indicator_key,
    o.observed_date AS election_date,
    EXTRACT(YEAR FROM o.observed_date)::int AS election_year,
    o.value,
    ns.score AS resilience_score,
    r.geom
FROM dri.regions r
JOIN dri.observations o ON o.region_id = r.id
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE r.level = 'land'
  AND i.source_id = (SELECT id FROM dri.data_sources WHERE source_key = 'bundeswahlleiter')
  AND r.geom IS NOT NULL
ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC;

COMMENT ON VIEW dri.v_bundesland_elections IS
    'Latest election indicators per Bundesland — turnout, ENPP, extremist share';


-- ─── View: Events with point geometry (for ACLED when available) ─────────────
CREATE OR REPLACE VIEW dri.v_events_map AS
SELECT
    e.id,
    e.event_date,
    e.event_type,
    e.sub_type,
    e.description,
    e.location_name,
    e.fatalities,
    e.source_ref,
    e.geom
FROM dri.events e
WHERE e.geom IS NOT NULL
ORDER BY e.event_date DESC;

COMMENT ON VIEW dri.v_events_map IS
    'Spatial event data (protests, incidents) with point geometry for mapping';


-- ─── View: Regions summary (for QGIS layer tree) ────────────────────────────
CREATE OR REPLACE VIEW dri.v_regions_overview AS
SELECT
    r.ags_code,
    r.name,
    r.level,
    r.parent_ags,
    r.area_km2,
    r.population,
    CASE WHEN r.population > 0 AND r.area_km2 > 0
         THEN ROUND((r.population / r.area_km2)::numeric, 1)
         ELSE NULL
    END AS pop_density,
    (SELECT COUNT(*) FROM dri.observations o WHERE o.region_id = r.id) AS num_observations,
    (SELECT COUNT(DISTINCT o.indicator_id) FROM dri.observations o WHERE o.region_id = r.id) AS num_indicators,
    ST_IsValid(r.geom) AS geom_valid,
    ST_GeometryType(r.geom) AS geom_type,
    r.geom
FROM dri.regions r
WHERE r.geom IS NOT NULL
ORDER BY r.level, r.ags_code;

COMMENT ON VIEW dri.v_regions_overview IS
    'All regions with geometry summary and observation counts — start here in QGIS';


-- ─── Materialized View: East vs West comparison ─────────────────────────────
-- Useful for quick spatial analysis of the "Mauer im Kopf" divide
CREATE MATERIALIZED VIEW IF NOT EXISTS dri.mv_east_west AS
SELECT
    CASE
        WHEN r.ags_code IN ('11','12','13','14','15','16') THEN 'East'
        ELSE 'West'
    END AS region_group,
    i.indicator_key,
    i.layer,
    o.observed_date,
    AVG(o.value) AS avg_value,
    AVG(ns.score) AS avg_score,
    COUNT(*) AS n_states
FROM dri.observations o
JOIN dri.regions r ON r.id = o.region_id
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE r.level = 'land'
GROUP BY
    CASE WHEN r.ags_code IN ('11','12','13','14','15','16') THEN 'East' ELSE 'West' END,
    i.indicator_key, i.layer, o.observed_date
ORDER BY o.observed_date, i.indicator_key;

COMMENT ON MATERIALIZED VIEW dri.mv_east_west IS
    'East-West comparison of indicators — refresh with: REFRESH MATERIALIZED VIEW dri.mv_east_west';
