-- ============================================================================
-- 004_civic_elasticity.sql
-- CSRE: Civic Society Resilience and Elasticity schema extension
-- ============================================================================

-- ── Step 1: Extend layer CHECK constraint to include 'elasticity' ──────────
ALTER TABLE dri.indicators
    DROP CONSTRAINT IF EXISTS indicators_layer_check;
ALTER TABLE dri.indicators
    ADD CONSTRAINT indicators_layer_check
    CHECK (layer IN ('surface', 'percolation', 'deep', 'elasticity'));

-- ── Step 2: Register CSRE as a data source ─────────────────────────────────
INSERT INTO dri.data_sources (source_key, name, url, license, description)
VALUES (
    'csre',
    'CSRE — Civic Society Resilience & Elasticity',
    'https://github.com/kelpit/PolRes',
    'research',
    'Process-oriented civic elasticity indicators derived from INKAR, Bundeswahlleiter, and other sources'
)
ON CONFLICT (source_key) DO NOTHING;

-- ── Step 3: Elasticity dimension map ────────────────────────────────────────
-- Maps each elasticity indicator_key to one of three CEI dimensions.
CREATE TABLE IF NOT EXISTS dri.elasticity_dimension_map (
    indicator_key TEXT PRIMARY KEY,
    dimension TEXT NOT NULL CHECK (dimension IN (
        'assoc_regen', 'bridging_capital', 'norm_renego'
    )),
    weight NUMERIC DEFAULT 1.0,
    notes TEXT
);

-- Populate dimension map (idempotent)
INSERT INTO dri.elasticity_dimension_map (indicator_key, dimension, notes) VALUES
    -- Associational Regeneration
    ('ce_unemployment_inv',    'assoc_regen',      'Inverted unemployment rate — capacity for civic organisation'),
    ('ce_gdp_capacity',        'assoc_regen',      'GDP per capita — economic base for civic activity'),
    ('ce_pop_density',         'assoc_regen',      'Population density — associational proximity'),
    -- Bridging Capital
    ('ce_sgb2_inv',            'bridging_capital',  'Inverted SGB II rate — welfare dependency (bridging erosion)'),
    ('ce_child_poverty_inv',   'bridging_capital',  'Inverted child poverty — intergenerational social investment'),
    ('ce_net_migration',       'bridging_capital',  'Net migration balance — openness / social mixing'),
    -- Normative Renegotiation
    ('ce_broadband',           'norm_renego',       'Broadband access — digital deliberation infrastructure'),
    ('ce_physician_density',   'norm_renego',       'GP density — trust in local public goods'),
    ('ce_voter_turnout_btw',   'norm_renego',       'Bundestag election turnout — democratic participation')
ON CONFLICT (indicator_key) DO UPDATE SET
    dimension = EXCLUDED.dimension,
    notes = EXCLUDED.notes;

-- ── Step 4: Civic Elasticity Index composite table ──────────────────────────
CREATE TABLE IF NOT EXISTS dri.civic_elasticity_index (
    id SERIAL PRIMARY KEY,
    region_id INTEGER NOT NULL REFERENCES dri.regions(id),
    observed_date DATE NOT NULL,
    cei_score NUMERIC,
    assoc_regen_score NUMERIC,
    bridging_capital_score NUMERIC,
    norm_renego_score NUMERIC,
    n_indicators INTEGER DEFAULT 0,
    computed_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (region_id, observed_date)
);

CREATE INDEX IF NOT EXISTS idx_cei_region
    ON dri.civic_elasticity_index (region_id);
CREATE INDEX IF NOT EXISTS idx_cei_date
    ON dri.civic_elasticity_index (observed_date);

-- Add n_indicators column if table existed from earlier migration
ALTER TABLE dri.civic_elasticity_index
    ADD COLUMN IF NOT EXISTS n_indicators INTEGER DEFAULT 0;

-- Ensure unique constraint exists (may be missing from earlier partial migration)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'dri.civic_elasticity_index'::regclass
          AND contype = 'u'
          AND conname = 'civic_elasticity_index_region_id_observed_date_key'
    ) THEN
        ALTER TABLE dri.civic_elasticity_index
            ADD CONSTRAINT civic_elasticity_index_region_id_observed_date_key
            UNIQUE (region_id, observed_date);
    END IF;
END $$;

-- ── Step 5: Convenience views ───────────────────────────────────────────────
-- Drop existing views first (column changes require DROP + CREATE)
DROP VIEW IF EXISTS dri.v_resilience_vs_elasticity CASCADE;
DROP VIEW IF EXISTS dri.v_elasticity_indicators_latest CASCADE;
DROP VIEW IF EXISTS dri.v_kreis_elasticity_timeseries CASCADE;
DROP VIEW IF EXISTS dri.v_kreis_elasticity CASCADE;

-- Latest CEI per Kreis + geometry
CREATE OR REPLACE VIEW dri.v_kreis_elasticity AS
SELECT DISTINCT ON (r.ags_code)
    r.ags_code,
    r.name AS kreis_name,
    p.name AS bundesland,
    cei.observed_date,
    cei.cei_score,
    cei.assoc_regen_score,
    cei.bridging_capital_score,
    cei.norm_renego_score,
    cei.n_indicators,
    r.geom
FROM dri.civic_elasticity_index cei
JOIN dri.regions r ON r.id = cei.region_id
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
WHERE r.level = 'kreis'
ORDER BY r.ags_code, cei.observed_date DESC;

-- Full CEI time series
CREATE OR REPLACE VIEW dri.v_kreis_elasticity_timeseries AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    p.name AS bundesland,
    EXTRACT(YEAR FROM cei.observed_date)::int AS year,
    cei.cei_score,
    cei.assoc_regen_score,
    cei.bridging_capital_score,
    cei.norm_renego_score,
    cei.n_indicators
FROM dri.civic_elasticity_index cei
JOIN dri.regions r ON r.id = cei.region_id
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
WHERE r.level = 'kreis'
ORDER BY r.name, cei.observed_date;

-- Latest elasticity indicators
CREATE OR REPLACE VIEW dri.v_elasticity_indicators_latest AS
SELECT DISTINCT ON (r.ags_code, i.indicator_key)
    r.ags_code,
    r.name AS kreis_name,
    i.indicator_key,
    i.name AS indicator_name,
    edm.dimension,
    o.value AS raw_value,
    ns.score AS normalized_score,
    o.observed_date
FROM dri.observations o
JOIN dri.indicators i ON i.id = o.indicator_id
JOIN dri.regions r ON r.id = o.region_id
JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
WHERE i.layer = 'elasticity' AND r.level = 'kreis'
ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC;

-- Combined DRI + CEI
CREATE OR REPLACE VIEW dri.v_resilience_vs_elasticity AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    p.name AS bundesland,
    cei.cei_score,
    cei.assoc_regen_score,
    cei.bridging_capital_score,
    cei.norm_renego_score,
    ri.overall_score AS dri_score,
    ri.surface_score,
    ri.percolation_score,
    ri.deep_score,
    r.geom
FROM dri.regions r
LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
LEFT JOIN LATERAL (
    SELECT * FROM dri.civic_elasticity_index c2
    WHERE c2.region_id = r.id
    ORDER BY c2.observed_date DESC LIMIT 1
) cei ON true
LEFT JOIN LATERAL (
    SELECT * FROM dri.resilience_index r2
    WHERE r2.region_id = r.id
    ORDER BY r2.observed_date DESC LIMIT 1
) ri ON true
WHERE r.level = 'kreis'
  AND (cei.cei_score IS NOT NULL OR ri.overall_score IS NOT NULL);
