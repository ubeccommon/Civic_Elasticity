-- ============================================================================
-- Democratic Resilience Index — Useful Queries
-- ============================================================================

-- ── Overview: What's in the database? ────────────────────────────────────────

-- Indicator inventory
SELECT
    i.layer,
    i.indicator_key,
    i.name,
    i.direction,
    ds.source_key,
    COUNT(o.id) AS observations,
    MIN(o.observed_date) AS earliest,
    MAX(o.observed_date) AS latest
FROM dri.indicators i
LEFT JOIN dri.data_sources ds ON ds.id = i.source_id
LEFT JOIN dri.observations o ON o.indicator_id = i.id
GROUP BY i.layer, i.indicator_key, i.name, i.direction, ds.source_key
ORDER BY i.layer, i.indicator_key;


-- ── Aquifer View: All layers over time (national level) ──────────────────────

-- Surface layer indicators
SELECT
    o.observed_date,
    i.indicator_key,
    o.value,
    ns.score AS resilience_score
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE i.layer = 'surface'
  AND o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
ORDER BY o.observed_date DESC, i.indicator_key;

-- Percolation layer indicators
SELECT
    o.observed_date,
    i.indicator_key,
    o.value,
    ns.score AS resilience_score,
    o.confidence_low,
    o.confidence_high
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE i.layer = 'percolation'
  AND o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
ORDER BY o.observed_date DESC, i.indicator_key;

-- Deep aquifer indicators
SELECT
    o.observed_date,
    i.indicator_key,
    o.value,
    ns.score AS resilience_score
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE i.layer = 'deep'
  AND o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
ORDER BY o.observed_date DESC, i.indicator_key;


-- ── Composite resilience index over time ─────────────────────────────────────

SELECT
    observed_date AS year,
    overall_score,
    surface_score,
    percolation_score,
    deep_score,
    layer_weights
FROM dri.resilience_index
WHERE region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
ORDER BY observed_date;


-- ── Election dynamics: turnout vs extremist share vs fragmentation ───────────

SELECT
    o.observed_date AS election_date,
    i.indicator_key,
    o.value,
    ns.score AS resilience_score
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE i.source_id = (SELECT id FROM dri.data_sources WHERE source_key = 'bundeswahlleiter')
ORDER BY o.observed_date, i.indicator_key;


-- ── V-Dem democracy indices for Germany ──────────────────────────────────────

SELECT
    o.observed_date AS year,
    i.indicator_key,
    o.value AS index_value,
    ns.score AS resilience_score,
    o.confidence_low,
    o.confidence_high
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE i.indicator_key LIKE 'vdem_%'
  AND o.observed_date >= '2000-01-01'
ORDER BY i.indicator_key, o.observed_date;


-- ── Trend detection: year-over-year change ───────────────────────────────────

WITH yearly AS (
    SELECT
        i.indicator_key,
        i.layer,
        o.observed_date,
        o.value,
        LAG(o.value) OVER (PARTITION BY i.id ORDER BY o.observed_date) AS prev_value
    FROM dri.observations o
    JOIN dri.indicators i ON i.id = o.indicator_id
    WHERE o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
      AND o.period_type = 'annual'
)
SELECT
    indicator_key,
    layer,
    observed_date,
    value,
    prev_value,
    ROUND(((value - prev_value) / NULLIF(prev_value, 0) * 100)::numeric, 2) AS pct_change
FROM yearly
WHERE prev_value IS NOT NULL
ORDER BY ABS((value - prev_value) / NULLIF(prev_value, 0)) DESC
LIMIT 20;


-- ── Protest events (surface layer detail) ────────────────────────────────────

SELECT
    event_date,
    event_type,
    sub_type,
    location_name,
    description,
    ST_AsText(geom) AS coordinates
FROM dri.events
ORDER BY event_date DESC
LIMIT 50;

-- Monthly protest heatmap
SELECT
    DATE_TRUNC('month', event_date) AS month,
    COUNT(*) AS event_count,
    SUM(fatalities) AS total_fatalities
FROM dri.events
GROUP BY DATE_TRUNC('month', event_date)
ORDER BY month;


-- ── Ingestion health check ───────────────────────────────────────────────────

SELECT
    source_key,
    indicator_key,
    status,
    rows_inserted,
    started_at,
    completed_at,
    error_message
FROM dri.ingestion_log
ORDER BY started_at DESC
LIMIT 20;
