-- ==========================================================================
-- Migration 006: Proxemics Extension
-- Phase 5 — Hall (1963) spatial opportunity indicators
-- ==========================================================================
-- Run: psql -d dri -f sql/006_proxemics.sql
--
-- What this adds
-- ---------------
--   1. dri.proxemic_diffusion_params  — per-Kreis κ values for the
--      proxemic D-modifier in the bistable reaction-diffusion model
--   2. dri.proxemic_kappa_cache       — materialized κ(i) values keyed
--      by calibration_date for audit trail
--   3. View: dri.v_proxemic_indicators — wide-format join for DSS loader
-- ==========================================================================

BEGIN;

-- ── 1. Proxemic diffusion parameters table ────────────────────────────────
--
-- Stores per-Kreis κ(i) modifier values computed by
-- csre/dss/models/proxemic_diffusion.py.  Each row represents one
-- calibration run; the DSS loader selects the most recent.

CREATE TABLE IF NOT EXISTS dri.proxemic_diffusion_params (
    id                  SERIAL PRIMARY KEY,
    ags_code            VARCHAR(8)    NOT NULL,
    kappa               FLOAT         NOT NULL
        CHECK (kappa > 0 AND kappa <= 1.5),
    -- Component scores (logged for interpretability / debugging)
    kappa_accessibility FLOAT,    -- contribution from prox_civic_accessibility
    kappa_public_space  FLOAT,    -- contribution from prox_public_space_pc
    kappa_density       FLOAT,    -- contribution from density_optimality (INKAR)
    kappa_mixed_use     FLOAT,    -- contribution from prox_mixed_use_index
    -- Metadata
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
'Per-Kreis proxemic conductivity modifier κ(i) for the bistable '
'reaction-diffusion DSS model. κ modulates the base diffusion coefficient D '
'based on Hall (1963) spatial opportunity indicators from OSM. '
'D_eff(i) = D_base × κ(i). Values near 1.0 = baseline; <1 = suppressed '
'diffusion (isolated Kreis); >1 = enhanced diffusion (dense civic landscape).';


-- ── 2. Materialized κ summary view ───────────────────────────────────────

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
'Most recent κ(i) value per Kreis. Used by the DSS loader to build '
'the proxemic conductivity vector for the bistable RD model.';


-- ── 3. Wide-format proxemic indicator view for DSS loader ─────────────────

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
    -- INKAR population density (required for density_optimality)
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
'Wide-format join of all proxemic indicators plus population density, '
'one row per Kreis. Input to proxemic_diffusion.py compute_kappa_vector().';


-- ── 4. Register OSM data source (idempotent) ──────────────────────────────

INSERT INTO dri.data_sources (source_key, name, url, license, description)
VALUES (
    'osm',
    'OpenStreetMap / Overpass API',
    'https://www.openstreetmap.org',
    'ODbL 1.0 (https://www.openstreetmap.org/copyright)',
    'Crowd-sourced geospatial data: civic venues, public spaces, land use polygons'
)
ON CONFLICT (source_key) DO NOTHING;


-- ── 5. Register proxemic indicators (idempotent) ──────────────────────────

INSERT INTO dri.indicators
    (indicator_key, name, description, layer, direction, frequency, source_id)
VALUES
    (
        'prox_civic_accessibility',
        'Civic venue accessibility (mean network distance, km)',
        'Mean network-weighted walking distance from residential population '
        'centroids to nearest civic gathering venue per Kreis. '
        'Operationalises Hall (1963) social-distance zone as spatial '
        'opportunity for bridging interactions. Source: OSM/Overpass.',
        'elasticity', 'negative', 'quinquennial',
        (SELECT id FROM dri.data_sources WHERE source_key = 'osm')
    ),
    (
        'prox_public_space_pc',
        'Public open space per 1,000 inhabitants (ha)',
        'Total area of publicly accessible open gathering spaces '
        '(parks, Marktplätze, pedestrian zones) per 1,000 population. '
        'Operationalises Hall public territory as substrate for spontaneous '
        'civic co-presence. Source: OSM/Overpass.',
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


-- ── 6. Map proxemic indicators to bridging_capital dimension ──────────────

INSERT INTO dri.elasticity_dimension_map (indicator_key, dimension, weight)
VALUES
    ('prox_civic_accessibility', 'bridging_capital', 1.0),
    ('prox_public_space_pc',     'bridging_capital', 1.0),
    ('prox_mixed_use_index',     'bridging_capital', 1.0)
ON CONFLICT (indicator_key) DO UPDATE SET
    dimension = EXCLUDED.dimension,
    weight    = EXCLUDED.weight;


COMMIT;

-- Verify
SELECT
    indicator_key,
    layer,
    direction,
    (SELECT source_key FROM dri.data_sources WHERE id = source_id) AS source
FROM dri.indicators
WHERE indicator_key LIKE 'prox_%'
ORDER BY indicator_key;
