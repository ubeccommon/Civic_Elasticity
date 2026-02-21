-- ============================================================================
-- 005_dss_schema.sql
-- Decision Support System schema extension
-- Stores model parameters, scenarios, forecasts, and DSS indicators
-- ============================================================================

-- ─── MODEL PARAMETERS ──────────────────────────────────────────────────
-- Persists calibrated model parameters for reproducibility
CREATE TABLE IF NOT EXISTS dri.dss_model_params (
    id              SERIAL PRIMARY KEY,
    model_name      VARCHAR(100) NOT NULL,
    scope           VARCHAR(20) NOT NULL CHECK (scope IN ('point', 'spatial', 'aggregate')),
    global_params   JSONB NOT NULL DEFAULT '{}',
    per_kreis       JSONB NOT NULL DEFAULT '{}',
    fit_diagnostics JSONB DEFAULT '{}',
    calibrated_from DATE,              -- earliest observation used
    calibrated_to   DATE,              -- latest observation used
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_model_params UNIQUE (model_name, calibrated_to)
);

CREATE INDEX IF NOT EXISTS idx_dss_params_model ON dri.dss_model_params (model_name);

-- ─── SCENARIOS ─────────────────────────────────────────────────────────
-- Stores scenario definitions for reproducible runs
CREATE TABLE IF NOT EXISTS dri.dss_scenarios (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(200) NOT NULL,
    description     TEXT DEFAULT '',
    t_start         INTEGER NOT NULL,
    t_end           INTEGER NOT NULL,
    dt              DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    interventions   JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_scenario_name UNIQUE (name)
);

-- ─── FORECAST RUNS ─────────────────────────────────────────────────────
-- Audit trail of DSS forecast executions
CREATE TABLE IF NOT EXISTS dri.dss_forecast_runs (
    id              SERIAL PRIMARY KEY,
    model_name      VARCHAR(100) NOT NULL,
    scenario_id     INTEGER REFERENCES dri.dss_scenarios(id),
    params_id       INTEGER REFERENCES dri.dss_model_params(id),
    status          VARCHAR(20) DEFAULT 'running'
                    CHECK (status IN ('running', 'success', 'failed')),
    diagnostics     JSONB DEFAULT '{}',
    started_at      TIMESTAMPTZ DEFAULT NOW(),
    completed_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_dss_runs_model ON dri.dss_forecast_runs (model_name);
CREATE INDEX IF NOT EXISTS idx_dss_runs_scenario ON dri.dss_forecast_runs (scenario_id);

-- ─── FORECAST RESULTS ──────────────────────────────────────────────────
-- Per-Kreis per-timestep forecast values
CREATE TABLE IF NOT EXISTS dri.dss_forecasts (
    id              BIGSERIAL PRIMARY KEY,
    run_id          INTEGER NOT NULL REFERENCES dri.dss_forecast_runs(id) ON DELETE CASCADE,
    region_id       INTEGER REFERENCES dri.regions(id),
    ags_code        VARCHAR(12) NOT NULL,
    forecast_year   DOUBLE PRECISION NOT NULL,
    theta_c         DOUBLE PRECISION CHECK (theta_c >= 0 AND theta_c <= 1),
    stress          DOUBLE PRECISION,
    engagement      DOUBLE PRECISION,
    CONSTRAINT uq_forecast_point UNIQUE (run_id, ags_code, forecast_year)
);

CREATE INDEX IF NOT EXISTS idx_dss_fc_run ON dri.dss_forecasts (run_id);
CREATE INDEX IF NOT EXISTS idx_dss_fc_ags ON dri.dss_forecasts (ags_code);
CREATE INDEX IF NOT EXISTS idx_dss_fc_year ON dri.dss_forecasts (forecast_year);

-- ─── DSS INDICATORS ────────────────────────────────────────────────────
-- Model-computed indicators (wave speed, Moran's I, fraction depleted, etc.)
CREATE TABLE IF NOT EXISTS dri.dss_indicators (
    id              BIGSERIAL PRIMARY KEY,
    run_id          INTEGER REFERENCES dri.dss_forecast_runs(id) ON DELETE CASCADE,
    model_name      VARCHAR(100) NOT NULL,
    indicator_key   VARCHAR(100) NOT NULL,
    value           DOUBLE PRECISION,
    value_text      TEXT,                -- for non-numeric indicators
    computed_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_dss_indicator UNIQUE (run_id, model_name, indicator_key)
);

CREATE INDEX IF NOT EXISTS idx_dss_ind_model ON dri.dss_indicators (model_name, indicator_key);

-- ─── VIEWS ─────────────────────────────────────────────────────────────

-- Latest forecast per scenario per Kreis (for dashboard)
CREATE OR REPLACE VIEW dri.v_dss_forecast_latest AS
SELECT
    fr.id AS run_id,
    fr.model_name,
    s.name AS scenario_name,
    s.description AS scenario_desc,
    f.ags_code,
    r.name AS kreis_name,
    f.forecast_year,
    f.theta_c,
    f.stress,
    f.engagement,
    fr.completed_at
FROM dri.dss_forecasts f
JOIN dri.dss_forecast_runs fr ON fr.id = f.run_id
JOIN dri.dss_scenarios s ON s.id = fr.scenario_id
LEFT JOIN dri.regions r ON r.ags_code = f.ags_code AND r.level = 'kreis'
WHERE fr.status = 'success'
  AND fr.id = (
      SELECT MAX(fr2.id)
      FROM dri.dss_forecast_runs fr2
      WHERE fr2.model_name = fr.model_name
        AND fr2.scenario_id = fr.scenario_id
        AND fr2.status = 'success'
  );

-- DSS indicators summary view
CREATE OR REPLACE VIEW dri.v_dss_indicators_latest AS
SELECT
    di.model_name,
    di.indicator_key,
    di.value,
    di.value_text,
    s.name AS scenario_name,
    fr.completed_at
FROM dri.dss_indicators di
JOIN dri.dss_forecast_runs fr ON fr.id = di.run_id
JOIN dri.dss_scenarios s ON s.id = fr.scenario_id
WHERE fr.status = 'success'
  AND fr.id = (
      SELECT MAX(fr2.id)
      FROM dri.dss_forecast_runs fr2
      WHERE fr2.model_name = di.model_name
        AND fr2.status = 'success'
  );

-- Scenario comparison view — delta from baseline
CREATE OR REPLACE VIEW dri.v_dss_scenario_comparison AS
WITH baseline AS (
    SELECT ags_code, forecast_year, theta_c AS theta_baseline
    FROM dri.v_dss_forecast_latest
    WHERE scenario_name = 'baseline'
)
SELECT
    f.scenario_name,
    f.ags_code,
    f.kreis_name,
    f.forecast_year,
    f.theta_c,
    b.theta_baseline,
    f.theta_c - b.theta_baseline AS delta_theta
FROM dri.v_dss_forecast_latest f
LEFT JOIN baseline b ON b.ags_code = f.ags_code AND b.forecast_year = f.forecast_year
WHERE f.scenario_name != 'baseline';
