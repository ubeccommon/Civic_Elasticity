-- ============================================================================
-- Democratic Resilience Index — Germany Prototype
-- PostgreSQL/PostGIS Schema
-- ============================================================================

-- Enable extensions
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Schema namespace
CREATE SCHEMA IF NOT EXISTS dri;

-- ─── SPATIAL REFERENCE: German administrative regions ────────────────────────
CREATE TABLE IF NOT EXISTS dri.regions (
    id              SERIAL PRIMARY KEY,
    ags_code        VARCHAR(12) NOT NULL UNIQUE,  -- Amtlicher Gemeindeschlüssel
    name            VARCHAR(255) NOT NULL,
    level           VARCHAR(50) NOT NULL,          -- 'bund', 'land', 'kreis', 'gemeinde'
    parent_ags      VARCHAR(12),                   -- parent region AGS
    geom            GEOMETRY(MultiPolygon, 4326),  -- WGS84 geometry
    area_km2        DOUBLE PRECISION,
    population      INTEGER,
    CONSTRAINT fk_parent FOREIGN KEY (parent_ags) REFERENCES dri.regions(ags_code)
);

CREATE INDEX idx_regions_geom ON dri.regions USING GIST (geom);
CREATE INDEX idx_regions_level ON dri.regions (level);
CREATE INDEX idx_regions_ags ON dri.regions (ags_code);

-- ─── DATA SOURCE REGISTRY ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.data_sources (
    id              SERIAL PRIMARY KEY,
    source_key      VARCHAR(100) NOT NULL UNIQUE,  -- e.g. 'destatis', 'vdem', 'acled'
    name            VARCHAR(255) NOT NULL,
    url             TEXT,
    license         VARCHAR(255),
    description     TEXT,
    last_fetched    TIMESTAMP WITH TIME ZONE,
    fetch_status    VARCHAR(50) DEFAULT 'pending'  -- 'pending', 'ok', 'error'
);

-- ─── INDICATOR DEFINITIONS ───────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.indicators (
    id              SERIAL PRIMARY KEY,
    indicator_key   VARCHAR(100) NOT NULL UNIQUE,   -- e.g. 'gini_coefficient'
    layer           VARCHAR(20) NOT NULL             -- 'surface', 'percolation', 'deep'
                    CHECK (layer IN ('surface', 'percolation', 'deep')),
    source_id       INTEGER REFERENCES dri.data_sources(id),
    name            VARCHAR(255) NOT NULL,
    description     TEXT,
    unit            VARCHAR(100),
    direction       VARCHAR(20) DEFAULT 'positive'   -- 'positive' = higher is better
                    CHECK (direction IN ('positive', 'negative', 'neutral')),
    frequency       VARCHAR(50),                     -- 'daily', 'monthly', 'annual', 'per_election'
    min_expected    DOUBLE PRECISION,                -- expected range for normalization
    max_expected    DOUBLE PRECISION,
    created_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX idx_indicators_layer ON dri.indicators (layer);
CREATE INDEX idx_indicators_source ON dri.indicators (source_id);

-- ─── RAW OBSERVATIONS ────────────────────────────────────────────────────────
-- The main time-series table: one row per indicator per region per time period
CREATE TABLE IF NOT EXISTS dri.observations (
    id              BIGSERIAL PRIMARY KEY,
    indicator_id    INTEGER NOT NULL REFERENCES dri.indicators(id),
    region_id       INTEGER REFERENCES dri.regions(id),  -- NULL = national level
    observed_date   DATE NOT NULL,                        -- date or start of period
    period_type     VARCHAR(20) NOT NULL DEFAULT 'annual' -- 'daily', 'monthly', 'quarterly', 'annual'
                    CHECK (period_type IN ('daily', 'weekly', 'monthly', 'quarterly', 'annual')),
    value           DOUBLE PRECISION NOT NULL,
    value_text      TEXT,                                 -- optional text annotation
    confidence_low  DOUBLE PRECISION,                     -- uncertainty bounds (e.g. V-Dem)
    confidence_high DOUBLE PRECISION,
    raw_metadata    JSONB,                                -- store original API response snippets
    ingested_at     TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    CONSTRAINT uq_observation UNIQUE (indicator_id, region_id, observed_date, period_type)
);

-- Partition-friendly indexes
CREATE INDEX idx_obs_indicator_date ON dri.observations (indicator_id, observed_date DESC);
CREATE INDEX idx_obs_region ON dri.observations (region_id);
CREATE INDEX idx_obs_date ON dri.observations (observed_date DESC);
CREATE INDEX idx_obs_layer ON dri.observations (indicator_id, observed_date DESC);

-- ─── NORMALIZED SCORES ───────────────────────────────────────────────────────
-- Pre-computed normalized values (0–1 scale, direction-adjusted)
CREATE TABLE IF NOT EXISTS dri.normalized_scores (
    id              BIGSERIAL PRIMARY KEY,
    observation_id  BIGINT NOT NULL REFERENCES dri.observations(id),
    indicator_id    INTEGER NOT NULL REFERENCES dri.indicators(id),
    region_id       INTEGER REFERENCES dri.regions(id),
    observed_date   DATE NOT NULL,
    score           DOUBLE PRECISION NOT NULL CHECK (score >= 0 AND score <= 1),
    z_score         DOUBLE PRECISION,              -- standardized score
    normalization   VARCHAR(50) NOT NULL DEFAULT 'minmax',  -- method used
    computed_at     TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    CONSTRAINT uq_norm_score UNIQUE (observation_id, normalization)
);

CREATE INDEX idx_norm_indicator_date ON dri.normalized_scores (indicator_id, observed_date DESC);
CREATE INDEX idx_norm_region ON dri.normalized_scores (region_id);

-- ─── COMPOSITE LAYER INDICES ─────────────────────────────────────────────────
-- Aggregated resilience scores per aquifer layer
CREATE TABLE IF NOT EXISTS dri.layer_indices (
    id              BIGSERIAL PRIMARY KEY,
    layer           VARCHAR(20) NOT NULL CHECK (layer IN ('surface', 'percolation', 'deep')),
    region_id       INTEGER REFERENCES dri.regions(id),
    observed_date   DATE NOT NULL,
    period_type     VARCHAR(20) NOT NULL DEFAULT 'annual',
    composite_score DOUBLE PRECISION NOT NULL CHECK (composite_score >= 0 AND composite_score <= 1),
    num_indicators  INTEGER NOT NULL,               -- how many indicators went into this
    method          VARCHAR(100) DEFAULT 'equal_weight_mean',
    indicator_weights JSONB,                        -- {indicator_key: weight} used
    computed_at     TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    CONSTRAINT uq_layer_index UNIQUE (layer, region_id, observed_date, period_type, method)
);

CREATE INDEX idx_layer_indices_date ON dri.layer_indices (layer, observed_date DESC);

-- ─── OVERALL RESILIENCE INDEX ────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.resilience_index (
    id              BIGSERIAL PRIMARY KEY,
    region_id       INTEGER REFERENCES dri.regions(id),
    observed_date   DATE NOT NULL,
    period_type     VARCHAR(20) NOT NULL DEFAULT 'annual',
    overall_score   DOUBLE PRECISION NOT NULL CHECK (overall_score >= 0 AND overall_score <= 1),
    surface_score   DOUBLE PRECISION,
    percolation_score DOUBLE PRECISION,
    deep_score      DOUBLE PRECISION,
    layer_weights   JSONB DEFAULT '{"surface": 0.2, "percolation": 0.4, "deep": 0.4}',
    method          VARCHAR(100) DEFAULT 'weighted_mean',
    computed_at     TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    CONSTRAINT uq_resilience UNIQUE (region_id, observed_date, period_type, method)
);

-- ─── EVENT LOG (for surface layer: protests, incidents) ──────────────────────
CREATE TABLE IF NOT EXISTS dri.events (
    id              BIGSERIAL PRIMARY KEY,
    source_id       INTEGER REFERENCES dri.data_sources(id),
    event_date      DATE NOT NULL,
    event_type      VARCHAR(100),                   -- 'protest', 'riot', 'strategic_development'
    sub_type        VARCHAR(100),
    description     TEXT,
    location_name   VARCHAR(255),
    region_id       INTEGER REFERENCES dri.regions(id),
    geom            GEOMETRY(Point, 4326),           -- exact event location
    fatalities      INTEGER DEFAULT 0,
    participants    INTEGER,
    source_ref      VARCHAR(255),                    -- external ID (e.g. ACLED event ID)
    raw_data        JSONB,
    ingested_at     TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX idx_events_geom ON dri.events USING GIST (geom);
CREATE INDEX idx_events_date ON dri.events (event_date DESC);
CREATE INDEX idx_events_type ON dri.events (event_type);
CREATE INDEX idx_events_region ON dri.events (region_id);

-- ─── INGESTION LOG ───────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.ingestion_log (
    id              BIGSERIAL PRIMARY KEY,
    source_key      VARCHAR(100) NOT NULL,
    indicator_key   VARCHAR(100),
    started_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    completed_at    TIMESTAMP WITH TIME ZONE,
    status          VARCHAR(50) DEFAULT 'running'
                    CHECK (status IN ('running', 'success', 'error', 'partial')),
    rows_inserted   INTEGER DEFAULT 0,
    rows_updated    INTEGER DEFAULT 0,
    error_message   TEXT,
    parameters      JSONB                           -- what was requested
);

-- ─── SEED DATA: Sources ──────────────────────────────────────────────────────
INSERT INTO dri.data_sources (source_key, name, url, license, description)
VALUES
    ('destatis', 'Statistisches Bundesamt (GENESIS)',
     'https://www-genesis.destatis.de/genesisWS/rest/2020',
     'Datenlizenz Deutschland - Namensnennung - Version 2.0',
     'German Federal Statistical Office — demographics, economics, education'),

    ('vdem', 'Varieties of Democracy (V-Dem)',
     'https://v-dem.net/data/the-v-dem-dataset/',
     'CC-BY-SA 4.0',
     'Comprehensive democracy indices — 500+ indicators, 1789–present'),

    ('bundeswahlleiter', 'Der Bundeswahlleiter',
     'https://www.bundeswahlleiter.de/en/bundestagwahlen.html',
     'Datenlizenz Deutschland',
     'Official German federal election data — turnout, results, party shares'),

    ('acled', 'Armed Conflict Location & Event Data',
     'https://acleddata.com',
     'ACLED Terms of Use',
     'Global protest and political violence event data — daily resolution'),

    ('rsf', 'Reporters Without Borders',
     'https://rsf.org/en/index',
     'Public',
     'World Press Freedom Index'),

    ('eurostat', 'Eurostat',
     'https://ec.europa.eu/eurostat',
     'Eurostat Copyright/Licence Policy',
     'EU statistical data — Gini coefficient, inequality indicators')
ON CONFLICT (source_key) DO NOTHING;

-- ─── SEED DATA: German Bundesländer ─────────────────────────────────────────
INSERT INTO dri.regions (ags_code, name, level)
VALUES
    ('00', 'Deutschland', 'bund'),
    ('01', 'Schleswig-Holstein', 'land'),
    ('02', 'Hamburg', 'land'),
    ('03', 'Niedersachsen', 'land'),
    ('04', 'Bremen', 'land'),
    ('05', 'Nordrhein-Westfalen', 'land'),
    ('06', 'Hessen', 'land'),
    ('07', 'Rheinland-Pfalz', 'land'),
    ('08', 'Baden-Württemberg', 'land'),
    ('09', 'Bayern', 'land'),
    ('10', 'Saarland', 'land'),
    ('11', 'Berlin', 'land'),
    ('12', 'Brandenburg', 'land'),
    ('13', 'Mecklenburg-Vorpommern', 'land'),
    ('14', 'Sachsen', 'land'),
    ('15', 'Sachsen-Anhalt', 'land'),
    ('16', 'Thüringen', 'land')
ON CONFLICT (ags_code) DO NOTHING;
