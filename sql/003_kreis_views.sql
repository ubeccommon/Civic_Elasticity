-- ============================================================================
-- Democratic Resilience Index — Kreis-Level PostGIS Views
-- For QGIS, MapServer, GeoServer and dashboard choropleth
-- ============================================================================

-- ─── View: Kreis boundaries with latest resilience index ─────────────────────
CREATE OR REPLACE VIEW dri.v_kreis_resilience AS
SELECT
    r.id AS region_id,
    r.ags_code,
    r.name,
    r.parent_ags,
    p.name AS bundesland,
    r.area_km2,
    r.population,
    ri.observed_date,
    ri.overall_score,
    ri.surface_score,
    ri.percolation_score,
    ri.deep_score,
    r.geom
FROM dri.regions r
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN LATERAL (
    SELECT *
    FROM dri.resilience_index ri2
    WHERE ri2.region_id = r.id
    ORDER BY ri2.observed_date DESC
    LIMIT 1
) ri ON true
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL;

COMMENT ON VIEW dri.v_kreis_resilience IS
    'Latest resilience index per Kreis with geometry for district-level choropleth';


-- ─── View: Latest indicator value per Kreis (pivotable) ─────────────────────
CREATE OR REPLACE VIEW dri.v_kreis_indicators_latest AS
SELECT DISTINCT ON (r.ags_code, i.indicator_key)
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    p.name AS bundesland,
    i.indicator_key,
    i.layer,
    i.name AS indicator_name,
    i.direction,
    o.observed_date,
    o.value AS raw_value,
    ns.score AS normalized_score,
    r.geom
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
JOIN dri.regions r ON r.id = o.region_id
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL
ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC;

COMMENT ON VIEW dri.v_kreis_indicators_latest IS
    'Latest value for each indicator per Kreis — use for thematic maps';


-- ─── View: Kreis time series (all years, all indicators) ─────────────────────
CREATE OR REPLACE VIEW dri.v_kreis_timeseries AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    i.indicator_key,
    i.layer,
    o.observed_date,
    EXTRACT(YEAR FROM o.observed_date)::int AS year,
    o.value AS raw_value,
    ns.score AS normalized_score,
    r.geom
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
JOIN dri.regions r ON r.id = o.region_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE r.level = 'kreis'
ORDER BY r.ags_code, i.indicator_key, o.observed_date;

COMMENT ON VIEW dri.v_kreis_timeseries IS
    'Full time series for all Kreis indicators — use for temporal analysis in QGIS';


-- ─── View: Kreis layer composites ────────────────────────────────────────────
CREATE OR REPLACE VIEW dri.v_kreis_layers AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    li.layer,
    li.observed_date,
    EXTRACT(YEAR FROM li.observed_date)::int AS year,
    li.composite_score,
    li.num_indicators,
    r.geom
FROM dri.layer_indices li
JOIN dri.regions r ON r.id = li.region_id
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL
ORDER BY r.ags_code, li.layer, li.observed_date;

COMMENT ON VIEW dri.v_kreis_layers IS
    'Layer composite scores per Kreis for layered choropleth maps';


-- ─── View: Kreis overview for QGIS layer panel ──────────────────────────────
CREATE OR REPLACE VIEW dri.v_kreis_overview AS
SELECT
    r.ags_code,
    r.name,
    r.parent_ags,
    p.name AS bundesland,
    r.area_km2,
    r.population,
    CASE WHEN r.population > 0 AND r.area_km2 > 0
         THEN ROUND((r.population / r.area_km2)::numeric, 1)
    END AS pop_density,
    (SELECT COUNT(*) FROM dri.observations o WHERE o.region_id = r.id) AS n_obs,
    (SELECT COUNT(DISTINCT o.indicator_id) FROM dri.observations o WHERE o.region_id = r.id) AS n_indicators,
    ST_GeometryType(r.geom) AS geom_type,
    r.geom
FROM dri.regions r
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL
ORDER BY r.ags_code;

COMMENT ON VIEW dri.v_kreis_overview IS
    'All Kreise with geometry summary — start point for QGIS Kreis layer';


-- ─── Materialized View: Latest Kreis-level indicator snapshot ────────────────
-- Wide format: one row per Kreis, one column per indicator
-- Useful for multivariate spatial analysis in QGIS
CREATE MATERIALIZED VIEW IF NOT EXISTS dri.mv_kreis_snapshot AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    p.name AS bundesland,
    r.area_km2,
    r.population,
    -- Pivot latest values (will be NULL if indicator not available for this Kreis)
    MAX(CASE WHEN i.indicator_key = 'inkar_unemployment' THEN o.value END) AS unemployment_rate,
    MAX(CASE WHEN i.indicator_key = 'inkar_gdp_per_capita' THEN o.value END) AS gdp_per_capita,
    MAX(CASE WHEN i.indicator_key = 'inkar_population_density' THEN o.value END) AS pop_density,
    MAX(CASE WHEN i.indicator_key = 'inkar_migration_balance' THEN o.value END) AS migration_balance,
    MAX(CASE WHEN i.indicator_key = 'inkar_child_poverty' THEN o.value END) AS child_poverty,
    MAX(CASE WHEN i.indicator_key = 'inkar_physician_density' THEN o.value END) AS physician_density,
    MAX(CASE WHEN i.indicator_key = 'inkar_broadband' THEN o.value END) AS broadband_50mbit,
    MAX(CASE WHEN i.indicator_key = 'inkar_sgb2_rate' THEN o.value END) AS sgb2_rate,
    MAX(CASE WHEN i.indicator_key = 'kreis_unemployment_rate' THEN o.value END) AS regio_unemployment,
    MAX(CASE WHEN i.indicator_key = 'kreis_gdp_per_capita' THEN o.value END) AS regio_gdp,
    r.geom
FROM dri.regions r
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN LATERAL (
    SELECT DISTINCT ON (o2.indicator_id)
        o2.indicator_id, o2.value
    FROM dri.observations o2
    WHERE o2.region_id = r.id
    ORDER BY o2.indicator_id, o2.observed_date DESC
) o ON true
LEFT JOIN dri.indicators i ON i.id = o.indicator_id
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL
GROUP BY r.ags_code, r.name, r.parent_ags, p.name, r.area_km2, r.population, r.geom;

COMMENT ON MATERIALIZED VIEW dri.mv_kreis_snapshot IS
    'Latest values for all indicators per Kreis in wide format. Refresh: REFRESH MATERIALIZED VIEW dri.mv_kreis_snapshot';

-- Refresh the east-west materialized view to include Kreis data
REFRESH MATERIALIZED VIEW dri.mv_east_west;
