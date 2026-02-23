-- ==========================================================================
-- Migration 006: Proxemics Extension — FIXED
-- Applies after the column-missing error on first run.
-- The transaction was rolled back, so all objects need to be recreated.
-- ==========================================================================
-- Run: psql -h localhost -U polres -d democratic_resilience -f sql/006_proxemics_fix.sql
-- ==========================================================================

BEGIN;

-- ── 0. Add weight column to elasticity_dimension_map if it doesn't exist ──
-- (The column is defined in 004_civic_elasticity.sql but was absent from the
--  live DB, which caused the original 006 to fail.)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'dri'
          AND table_name   = 'elasticity_dimension_map'
          AND column_name  = 'weight'
    ) THEN
        ALTER TABLE dri.elasticity_dimension_map
            ADD COLUMN weight NUMERIC DEFAULT 1.0;
        RAISE NOTICE 'Added weight column to dri.elasticity_dimension_map';
    ELSE
        RAISE NOTICE 'weight column already exists — skipping';
    END IF;
END $$;


-- ── 1. Proxemic diffusion parameters table ────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.proxemic_diffusion_params (
    id                  SERIAL PRIMARY KEY,
    ags_code            VARCHAR(8)    NOT NULL,
    kappa               FLOAT         NOT NULL
        CHECK (kappa > 0 AND kappa <= 1.5),
    kappa_accessibility FLOAT,
    kappa_public_space  FLOAT,
    kappa_density       FLOAT,
    kappa_mixed_use     FLOAT,
    calibration_date    DATE          NOT NULL DEFAULT CURRENT_DATE,
    model_version       VARCHAR(32)   NOT NULL DEFAULT 'proxemic_v1',
    notes               TEXT,
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_prox_region
        FOREIGN KEY (ags_code)
        REFERENCES dri.regions (ags_code)
        ON DELETE CASCADE,

    CONSTRAINT uq_prox_ags_date
        UNIQUE (ags_code, calibration_date, model_version)
);

CREATE INDEX IF NOT EXISTS idx_prox_diff_ags
    ON dri.proxemic_diffusion_params (ags_code);
CREATE INDEX IF NOT EXISTS idx_prox_diff_date
    ON dri.proxemic_diffusion_params (calibration_date DESC);

COMMENT ON TABLE dri.proxemic_diffusion_params IS
'Per-Kreis proxemic conductivity modifier kappa(i) for the bistable RD model. '
'D_eff(i) = D_base x kappa(i). Source: Hall (1963) spatial opportunity indicators.';


-- ── 2. Latest kappa view ──────────────────────────────────────────────────
CREATE OR REPLACE VIEW dri.v_proxemic_kappa_latest AS
SELECT DISTINCT ON (p.ags_code)
    p.ags_code,
    r.name             AS kreis_name,
    LEFT(p.ags_code, 2) AS land_ags,
    p.kappa,
    p.kappa_accessibility,
    p.kappa_public_space,
    p.kappa_density,
    p.kappa_mixed_use,
    p.calibration_date,
    p.model_version
FROM dri.proxemic_diffusion_params p
JOIN dri.regions r ON r.ags_code = p.ags_code
ORDER BY p.ags_code, p.calibration_date DESC, p.id DESC;

COMMENT ON VIEW dri.v_proxemic_kappa_latest IS
'Most recent kappa(i) per Kreis for the DSS bistable RD loader.';


-- ── 3. Wide-format raw indicator view for ProxemicDiffusionModifier ──────
CREATE OR REPLACE VIEW dri.v_proxemic_indicators AS
SELECT
    r.ags_code,
    r.name AS kreis_name,
    LEFT(r.ags_code, 2) AS land_ags,
    MAX(CASE WHEN i.indicator_key = 'prox_civic_accessibility'
             THEN o.value END)  AS civic_accessibility_km,
    MAX(CASE WHEN i.indicator_key = 'prox_public_space_pc'
             THEN o.value END)  AS public_space_ha_per_1000,
    MAX(CASE WHEN i.indicator_key = 'prox_mixed_use_index'
             THEN o.value END)  AS mixed_use_index,
    MAX(CASE WHEN i.indicator_key = 'inkar_population_density'
             THEN o.value END)  AS pop_density_per_km2,
    MAX(o.observed_date)        AS latest_obs_date
FROM dri.observations o
JOIN dri.indicators i  ON i.id  = o.indicator_id
JOIN dri.regions    r  ON r.id  = o.region_id
WHERE i.indicator_key IN (
    'prox_civic_accessibility',
    'prox_public_space_pc',
    'prox_mixed_use_index',
    'inkar_population_density'
)
AND r.level = 'kreis'
GROUP BY r.ags_code, r.name;

COMMENT ON VIEW dri.v_proxemic_indicators IS
'Wide-format join of proxemic indicators + INKAR density. '
'Input to proxemic_diffusion.py compute_kappa_vector().';


-- ── 4. Register OSM data source ───────────────────────────────────────────
INSERT INTO dri.data_sources (source_key, name, url, license, description)
VALUES (
    'osm',
    'OpenStreetMap / Overpass API',
    'https://www.openstreetmap.org',
    'ODbL 1.0 (https://www.openstreetmap.org/copyright)',
    'Crowd-sourced geospatial data: civic venues, public spaces, land use polygons'
)
ON CONFLICT (source_key) DO NOTHING;


-- ── 5. Register proxemic indicators ──────────────────────────────────────
INSERT INTO dri.indicators
    (indicator_key, name, description, layer, direction, frequency, source_id)
VALUES
    (
        'prox_civic_accessibility',
        'Civic venue accessibility (mean network distance, km)',
        'Mean network-weighted walking distance from residential population '
        'centroids to nearest civic gathering venue per Kreis. '
        'Hall (1963) social-distance zone as spatial opportunity for bridging '
        'interactions. Source: OSM/Overpass.',
        'elasticity', 'negative', 'quinquennial',
        (SELECT id FROM dri.data_sources WHERE source_key = 'osm')
    ),
    (
        'prox_public_space_pc',
        'Public open space per 1,000 inhabitants (ha)',
        'Total area of publicly accessible open gathering spaces '
        '(parks, Marktplatze, pedestrian zones) per 1,000 population. '
        'Hall public territory as substrate for civic co-presence. '
        'Source: OSM/Overpass.',
        'elasticity', 'positive', 'quinquennial',
        (SELECT id FROM dri.data_sources WHERE source_key = 'osm')
    ),
    (
        'prox_mixed_use_index',
        'Land-use mixing index (Shannon entropy, normalised)',
        'Shannon entropy H of OSM land-use polygons normalised to [0,1]. '
        'High = socio-petal mixed-use; low = socio-fugal homogeneous. '
        'Source: OSM/Overpass.',
        'elasticity', 'positive', 'quinquennial',
        (SELECT id FROM dri.data_sources WHERE source_key = 'osm')
    )
ON CONFLICT (indicator_key) DO UPDATE SET
    description = EXCLUDED.description,
    layer       = EXCLUDED.layer,
    direction   = EXCLUDED.direction;


-- ── 6. Map proxemic indicators → bridging_capital dimension ──────────────
-- NOTE: weight column now guaranteed to exist from step 0 above.
INSERT INTO dri.elasticity_dimension_map (indicator_key, dimension, weight, notes)
VALUES
    ('prox_civic_accessibility', 'bridging_capital', 1.0,
     'Hall (1963): distance to nearest socio-petal venue'),
    ('prox_public_space_pc',     'bridging_capital', 1.0,
     'Hall public territory: open gathering space per capita'),
    ('prox_mixed_use_index',     'bridging_capital', 1.0,
     'Socio-petal / socio-fugal land-use mixing (Shannon entropy)')
ON CONFLICT (indicator_key) DO UPDATE SET
    dimension = EXCLUDED.dimension,
    weight    = EXCLUDED.weight,
    notes     = EXCLUDED.notes;


COMMIT;

-- ── Verify ────────────────────────────────────────────────────────────────
\echo ''
\echo 'Verification:'

SELECT indicator_key, layer, direction,
       (SELECT source_key FROM dri.data_sources WHERE id = source_id) AS source
FROM dri.indicators
WHERE indicator_key LIKE 'prox_%'
ORDER BY indicator_key;

SELECT indicator_key, dimension, weight
FROM dri.elasticity_dimension_map
WHERE dimension = 'bridging_capital'
ORDER BY indicator_key;

SELECT column_name, data_type, column_default
FROM information_schema.columns
WHERE table_schema = 'dri'
  AND table_name   = 'elasticity_dimension_map'
ORDER BY ordinal_position;
