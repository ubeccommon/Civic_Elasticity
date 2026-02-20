-- ============================================================================
-- 004_civic_elasticity.sql
-- CSRE: Civic Society Resilience and Elasticity schema extension
--
-- Strategy: Integrate into the existing normalized schema by:
--   1. Adding 'elasticity' as a valid layer in dri.indicators
--   2. Registering CSRE as a data source
--   3. Registering elasticity dimension indicators
--   4. Adding a CEI composite table (parallels dri.resilience_index)
--   5. Adding views for the elasticity dimensions
-- ============================================================================

-- ── Step 1: Extend layer CHECK constraint to include 'elasticity' ──────────
-- The existing constraint allows: 'surface', 'percolation', 'deep'
-- We add 'elasticity' for civic elasticity indicators.
ALTER TABLE dri.indicators
    DROP CONSTRAINT IF EXISTS indicators_layer_check;
ALTER TABLE dri.indicators
    ADD CONSTRAINT indicators_layer_check
    CHECK (layer IN ('surface', 'percolation', 'deep', 'elasticity'));

-- Same for layer_indices
ALTER TABLE dri.layer_indices
    DROP CONSTRAINT IF EXISTS layer_indices_layer_check;
ALTER TABLE dri.layer_indices
    ADD CONSTRAINT layer_indices_layer_check
    CHECK (layer IN ('surface', 'percolation', 'deep', 'elasticity'));

-- ── Step 2: Register CSRE data source ──────────────────────────────────────
INSERT INTO dri.data_sources (source_key, name, url, license, description)
VALUES (
    'csre',
    'Civic Society Resilience and Elasticity (derived)',
    NULL,
    'Derived from existing sources',
    'Proxy indicators for civic elasticity dimensions: associational regeneration, bridging capital, normative renegotiation. Derived from INKAR, Bundeswahlleiter, and other sources.'
)
ON CONFLICT (source_key) DO NOTHING;

-- ── Step 3: CEI composite scores table ─────────────────────────────────────
-- Parallels dri.resilience_index but stores the three elasticity dimensions
CREATE TABLE IF NOT EXISTS dri.civic_elasticity_index (
    id                      BIGSERIAL PRIMARY KEY,
    region_id               INTEGER REFERENCES dri.regions(id),
    observed_date           DATE NOT NULL,
    period_type             VARCHAR(20) NOT NULL DEFAULT 'annual',
    cei_score               DOUBLE PRECISION CHECK (cei_score >= 0 AND cei_score <= 1),
    assoc_regen_score       DOUBLE PRECISION,
    bridging_capital_score  DOUBLE PRECISION,
    norm_renego_score       DOUBLE PRECISION,
    dimension_weights       JSONB DEFAULT '{"assoc_regen": 0.333, "bridging_capital": 0.333, "norm_renego": 0.334}',
    method                  VARCHAR(100) DEFAULT 'weighted_mean',
    computed_at             TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_cei UNIQUE (region_id, observed_date, period_type, method)
);

CREATE INDEX IF NOT EXISTS idx_cei_region ON dri.civic_elasticity_index (region_id);
CREATE INDEX IF NOT EXISTS idx_cei_date   ON dri.civic_elasticity_index (observed_date DESC);

-- ── Step 4: Elasticity dimension mapping table ─────────────────────────────
-- Maps indicator_keys to their elasticity dimension (for scoring)
CREATE TABLE IF NOT EXISTS dri.elasticity_dimension_map (
    indicator_key   VARCHAR(100) PRIMARY KEY REFERENCES dri.indicators(indicator_key),
    dimension       VARCHAR(30) NOT NULL
        CHECK (dimension IN ('assoc_regen', 'bridging_capital', 'norm_renego')),
    notes           TEXT
);

-- ── Step 5: Views ──────────────────────────────────────────────────────────

-- Latest CEI per Kreis with geometry
CREATE OR REPLACE VIEW dri.v_kreis_elasticity AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    p.name AS bundesland,
    cei.observed_date,
    EXTRACT(YEAR FROM cei.observed_date)::int AS year,
    cei.cei_score,
    cei.assoc_regen_score,
    cei.bridging_capital_score,
    cei.norm_renego_score,
    r.geom
FROM dri.regions r
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN LATERAL (
    SELECT *
    FROM dri.civic_elasticity_index cei2
    WHERE cei2.region_id = r.id
    ORDER BY cei2.observed_date DESC
    LIMIT 1
) cei ON true
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL;

COMMENT ON VIEW dri.v_kreis_elasticity IS
    'Latest Civic Elasticity Index per Kreis with geometry for choropleth';

-- CEI time series
CREATE OR REPLACE VIEW dri.v_kreis_elasticity_timeseries AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    p.name AS bundesland,
    EXTRACT(YEAR FROM cei.observed_date)::int AS year,
    cei.cei_score,
    cei.assoc_regen_score,
    cei.bridging_capital_score,
    cei.norm_renego_score
FROM dri.civic_elasticity_index cei
JOIN dri.regions r ON r.id = cei.region_id
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
WHERE r.level = 'kreis'
ORDER BY r.ags_code, cei.observed_date;

COMMENT ON VIEW dri.v_kreis_elasticity_timeseries IS
    'CEI time series for all Kreise';

-- Combined resilience + elasticity for the Explorer page
CREATE OR REPLACE VIEW dri.v_resilience_vs_elasticity AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    p.name AS bundesland,
    EXTRACT(YEAR FROM ri.observed_date)::int AS year,
    ri.overall_score AS dri_score,
    ri.surface_score,
    ri.percolation_score,
    ri.deep_score,
    cei.cei_score,
    cei.assoc_regen_score,
    cei.bridging_capital_score,
    cei.norm_renego_score,
    r.geom
FROM dri.regions r
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN LATERAL (
    SELECT * FROM dri.resilience_index ri2
    WHERE ri2.region_id = r.id
    ORDER BY ri2.observed_date DESC LIMIT 1
) ri ON true
LEFT JOIN LATERAL (
    SELECT * FROM dri.civic_elasticity_index cei2
    WHERE cei2.region_id = r.id
    ORDER BY cei2.observed_date DESC LIMIT 1
) cei ON true
WHERE r.level = 'kreis'
  AND r.geom IS NOT NULL;

COMMENT ON VIEW dri.v_resilience_vs_elasticity IS
    'Combined DRI and CEI scores per Kreis for correlation analysis';

-- Elasticity indicators (from the elasticity layer)
CREATE OR REPLACE VIEW dri.v_elasticity_indicators_latest AS
SELECT DISTINCT ON (r.ags_code, i.indicator_key)
    r.ags_code,
    r.name AS kreis_name,
    r.parent_ags,
    p.name AS bundesland,
    i.indicator_key,
    i.name AS indicator_name,
    i.direction,
    edm.dimension AS elasticity_dimension,
    o.observed_date,
    o.value AS raw_value,
    ns.score AS normalized_score,
    r.geom
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
JOIN dri.regions r ON r.id = o.region_id
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
LEFT JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
WHERE r.level = 'kreis'
  AND i.layer = 'elasticity'
ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC;

COMMENT ON VIEW dri.v_elasticity_indicators_latest IS
    'Latest elasticity-layer indicator values per Kreis with dimension mapping';
