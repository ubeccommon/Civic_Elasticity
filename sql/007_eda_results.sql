-- ==========================================================================
-- Migration 007: EDA Workstream Results
-- Phase 2 — Workstreams A-E analytical outputs
-- ==========================================================================
-- Run: psql -h localhost -U polres -d democratic_resilience -f sql/007_eda_results.sql
--
-- What this adds
-- ---------------
--   1. dri.eda_yearly_cei          — per-year rank-normalised CEI time series (WS-B)
--   2. dri.eda_crisis_response     — per-crisis buffer/cascade classification (WS-B)
--   3. dri.eda_typology            — CEI-DRI quadrant + QCA fuzzy membership (WS-C/E)
--   4. dri.eda_recovery            — per-crisis turnout recovery scores (WS-D)
--   5. dri.eda_phase3_candidates   — cross-workstream Phase 3 candidate ranking (WS-D)
--   Views:
--      dri.v_eda_kreis_profile     — wide-format all-EDA per-Kreis summary
--      dri.v_eda_crisis_heatmap    — crisis × Kreis classification matrix
-- ==========================================================================

BEGIN;

-- ── 1. Per-year CEI time series ───────────────────────────────────────────
--
-- Rank-normalised CEI scores reconstructed per (Kreis, year) from raw
-- observations. Source: eda_workstream_b.py build_yearly_cei().

CREATE TABLE IF NOT EXISTS dri.eda_yearly_cei (
    id              SERIAL PRIMARY KEY,
    ags_code        VARCHAR(8)    NOT NULL,
    year            SMALLINT      NOT NULL,
    cei_score       FLOAT         NOT NULL CHECK (cei_score >= 0 AND cei_score <= 1),
    n_dims          SMALLINT      NOT NULL,   -- number of CEI dimensions contributing
    computed_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_eyc_region
        FOREIGN KEY (ags_code) REFERENCES dri.regions (ags_code) ON DELETE CASCADE,
    CONSTRAINT uq_eyc_ags_year
        UNIQUE (ags_code, year)
);

CREATE INDEX IF NOT EXISTS idx_eyc_ags   ON dri.eda_yearly_cei (ags_code);
CREATE INDEX IF NOT EXISTS idx_eyc_year  ON dri.eda_yearly_cei (year);

COMMENT ON TABLE dri.eda_yearly_cei IS
'Per-Kreis per-year CEI time series from EDA Workstream B. '
'Constructed by rank-normalising raw indicator observations within each '
'(year, indicator) pair, aggregating to dimension scores, then averaging '
'across available dimensions. Only Kreis-years with >= 2 dimensions included.';


-- ── 2. Crisis response classifications ───────────────────────────────────
--
-- Per-Kreis per-crisis buffer/cascade/moderate classification from
-- before-during-after CEI comparison. Source: eda_workstream_b.py.

CREATE TABLE IF NOT EXISTS dri.eda_crisis_response (
    id              SERIAL PRIMARY KEY,
    ags_code        VARCHAR(8)    NOT NULL,
    crisis          VARCHAR(32)   NOT NULL,   -- 'gfc','migration','covid','energy'
    theta_pre       FLOAT,                    -- mean CEI in pre-crisis window
    theta_during    FLOAT,                    -- mean CEI during crisis
    theta_post      FLOAT,                    -- mean CEI in recovery window
    delta_theta     FLOAT,                    -- during - pre
    classification  VARCHAR(16)   NOT NULL,   -- 'BUFFER','MODERATE','CASCADE'
    east_flag       BOOLEAN       NOT NULL DEFAULT FALSE,
    computed_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_ecr_region
        FOREIGN KEY (ags_code) REFERENCES dri.regions (ags_code) ON DELETE CASCADE,
    CONSTRAINT uq_ecr_ags_crisis
        UNIQUE (ags_code, crisis),
    CONSTRAINT chk_ecr_class
        CHECK (classification IN ('BUFFER','MODERATE','CASCADE'))
);

CREATE INDEX IF NOT EXISTS idx_ecr_ags        ON dri.eda_crisis_response (ags_code);
CREATE INDEX IF NOT EXISTS idx_ecr_crisis     ON dri.eda_crisis_response (crisis);
CREATE INDEX IF NOT EXISTS idx_ecr_class      ON dri.eda_crisis_response (classification);

COMMENT ON TABLE dri.eda_crisis_response IS
'Per-Kreis crisis response classification from EDA Workstream B. '
'BUFFER: Δθ > -0.01 (absorbs shock). '
'MODERATE: -0.05 < Δθ <= -0.01. '
'CASCADE: Δθ <= -0.05 (amplifies shock). '
'Source: CEI time series from eda_yearly_cei.';


-- ── 3. Kreis typology ─────────────────────────────────────────────────────
--
-- CEI-DRI quadrant classification (WS-C) and QCA fuzzy membership (WS-E).

CREATE TABLE IF NOT EXISTS dri.eda_typology (
    id                  SERIAL PRIMARY KEY,
    ags_code            VARCHAR(8)    NOT NULL UNIQUE,

    -- WS-C quadrant (median-split CEI × DRI)
    cei_score           FLOAT,
    dri_score           FLOAT,
    quadrant            VARCHAR(32),  -- 'High-CEI/High-DRI', 'High-CEI/Low-DRI', etc.

    -- WS-B trajectory statistics
    cei_mean            FLOAT,        -- mean θ over full time series
    cei_cv              FLOAT,        -- coefficient of variation (volatility)
    n_buffer_crises     SMALLINT,     -- count of crises classified BUFFER
    n_cascade_crises    SMALLINT,     -- count of crises classified CASCADE

    -- WS-E QCA fuzzy membership scores
    fuzzy_ar            FLOAT CHECK (fuzzy_ar    BETWEEN 0 AND 1),
    fuzzy_bc            FLOAT CHECK (fuzzy_bc    BETWEEN 0 AND 1),
    fuzzy_nr            FLOAT CHECK (fuzzy_nr    BETWEEN 0 AND 1),
    fuzzy_struct        FLOAT CHECK (fuzzy_struct BETWEEN 0 AND 1),
    fuzzy_cei           FLOAT CHECK (fuzzy_cei   BETWEEN 0 AND 1),
    qca_solution_t1     FLOAT,        -- membership in T1: NR * ~EAST

    east_flag           BOOLEAN       NOT NULL DEFAULT FALSE,
    computed_at         TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_et_region
        FOREIGN KEY (ags_code) REFERENCES dri.regions (ags_code) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_et_quadrant ON dri.eda_typology (quadrant);
CREATE INDEX IF NOT EXISTS idx_et_east     ON dri.eda_typology (east_flag);

COMMENT ON TABLE dri.eda_typology IS
'Per-Kreis EDA typology combining WS-B (volatility, buffer/cascade counts), '
'WS-C (CEI-DRI quadrant classification), and WS-E (QCA fuzzy membership). '
'Primary lookup table for dashboard typology and cross-workstream views.';


-- ── 4. Crisis recovery scores ─────────────────────────────────────────────
--
-- Per-Kreis per-crisis voter turnout recovery (WS-D).

CREATE TABLE IF NOT EXISTS dri.eda_recovery (
    id              SERIAL PRIMARY KEY,
    ags_code        VARCHAR(8)    NOT NULL,
    crisis          VARCHAR(32)   NOT NULL,
    btw_pre_year    SMALLINT      NOT NULL,
    btw_post_year   SMALLINT,
    turnout_pre     FLOAT,
    turnout_post    FLOAT,
    delta_turnout   FLOAT,        -- post - pre (percentage points)
    pre_cei         FLOAT,        -- mean CEI in pre-crisis window (predictor)
    cei_quartile    SMALLINT,     -- 1-4 within crisis
    computed_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_er_region
        FOREIGN KEY (ags_code) REFERENCES dri.regions (ags_code) ON DELETE CASCADE,
    CONSTRAINT uq_er_ags_crisis
        UNIQUE (ags_code, crisis)
);

CREATE INDEX IF NOT EXISTS idx_er_ags    ON dri.eda_recovery (ags_code);
CREATE INDEX IF NOT EXISTS idx_er_crisis ON dri.eda_recovery (crisis);

COMMENT ON TABLE dri.eda_recovery IS
'Per-Kreis voter turnout recovery scores from EDA Workstream D. '
'delta_turnout = post-crisis BTW - pre-crisis BTW (pct points). '
'pre_cei = mean CEI in pre-crisis window used as predictor in OLS.';


-- ── 5. Phase 3 candidate scores ───────────────────────────────────────────
--
-- Cross-workstream Phase 3 qualitative case study ranking (WS-D Section 6).

CREATE TABLE IF NOT EXISTS dri.eda_phase3_candidates (
    id                  SERIAL PRIMARY KEY,
    ags_code            VARCHAR(8)    NOT NULL UNIQUE,
    candidate_score     FLOAT         NOT NULL,  -- composite score [0,1]
    -- Component scores
    pre_cei_rank        FLOAT,    -- percentile rank of pre-crisis CEI
    recovery_rank       FLOAT,    -- percentile rank of turnout recovery
    cei_rank            FLOAT,    -- percentile rank of overall CEI
    -- Workstream flags (how many workstream lists this Kreis appeared in)
    ws_a_flag           BOOLEAN DEFAULT FALSE,  -- extreme spatial outlier
    ws_b_flag           BOOLEAN DEFAULT FALSE,  -- consistent buffer
    ws_c_flag           BOOLEAN DEFAULT FALSE,  -- civic compensator quadrant
    ws_d_flag           BOOLEAN DEFAULT FALSE,  -- top recovery case
    ws_count            SMALLINT GENERATED ALWAYS AS (
        ws_a_flag::int + ws_b_flag::int + ws_c_flag::int + ws_d_flag::int
    ) STORED,
    -- Crisis used for recovery score
    recovery_crisis     VARCHAR(32),
    delta_turnout       FLOAT,
    -- Labels
    priority_label      VARCHAR(64),   -- human-readable label for dashboard
    east_flag           BOOLEAN DEFAULT FALSE,
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_ep3_region
        FOREIGN KEY (ags_code) REFERENCES dri.regions (ags_code) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_ep3_score  ON dri.eda_phase3_candidates (candidate_score DESC);
CREATE INDEX IF NOT EXISTS idx_ep3_ws     ON dri.eda_phase3_candidates (ws_count DESC);

COMMENT ON TABLE dri.eda_phase3_candidates IS
'Cross-workstream Phase 3 candidate ranking from EDA Workstream D Section 6. '
'candidate_score = 0.4*pre_cei_rank + 0.4*recovery_rank + 0.2*cei_rank. '
'ws_count = number of EDA workstreams in which Kreis appeared as notable case. '
'ws_count >= 2 recommended minimum for Phase 3 selection.';


-- ── Views ─────────────────────────────────────────────────────────────────

CREATE OR REPLACE VIEW dri.v_eda_kreis_profile AS
SELECT
    r.ags_code,
    r.name                          AS kreis_name,
    LEFT(r.ags_code, 2)             AS land_ags,
    t.quadrant,
    t.cei_score,
    t.dri_score,
    t.cei_mean,
    t.cei_cv                        AS cei_volatility,
    t.n_buffer_crises,
    t.n_cascade_crises,
    t.fuzzy_nr,
    t.fuzzy_struct,
    t.fuzzy_cei,
    t.qca_solution_t1,
    t.east_flag,
    p.candidate_score               AS phase3_score,
    p.ws_count                      AS phase3_ws_count,
    p.priority_label,
    -- Recovery (COVID crisis, most complete)
    rc.delta_turnout                AS covid_recovery_delta,
    rc.pre_cei                      AS covid_pre_cei,
    rc.cei_quartile                 AS covid_cei_quartile
FROM dri.regions r
LEFT JOIN dri.eda_typology          t   ON t.ags_code  = r.ags_code
LEFT JOIN dri.eda_phase3_candidates p   ON p.ags_code  = r.ags_code
LEFT JOIN dri.eda_recovery          rc  ON rc.ags_code = r.ags_code
                                      AND rc.crisis    = 'covid'
WHERE r.level = 'kreis';

COMMENT ON VIEW dri.v_eda_kreis_profile IS
'Wide-format per-Kreis EDA summary joining typology, Phase 3 scores, '
'and COVID crisis recovery. Primary source for dashboard EDA overview page.';


CREATE OR REPLACE VIEW dri.v_eda_crisis_heatmap AS
SELECT
    r.ags_code,
    r.name                                          AS kreis_name,
    LEFT(r.ags_code, 2)                             AS land_ags,
    MAX(CASE WHEN cr.crisis='gfc'        THEN cr.classification END) AS gfc,
    MAX(CASE WHEN cr.crisis='migration'  THEN cr.classification END) AS migration,
    MAX(CASE WHEN cr.crisis='covid'      THEN cr.classification END) AS covid,
    MAX(CASE WHEN cr.crisis='energy'     THEN cr.classification END) AS energy,
    COUNT(CASE WHEN cr.classification='BUFFER'  THEN 1 END)          AS n_buffer,
    COUNT(CASE WHEN cr.classification='CASCADE' THEN 1 END)          AS n_cascade
FROM dri.regions r
LEFT JOIN dri.eda_crisis_response cr ON cr.ags_code = r.ags_code
WHERE r.level = 'kreis'
GROUP BY r.ags_code, r.name;

COMMENT ON VIEW dri.v_eda_crisis_heatmap IS
'Wide-format crisis response matrix: one row per Kreis, one column per crisis. '
'Used for crisis heatmap dashboard page.';


COMMIT;

-- ── Verify ────────────────────────────────────────────────────────────────
SELECT
    tablename,
    pg_size_pretty(pg_total_relation_size('dri.' || tablename)) AS size
FROM pg_tables
WHERE schemaname = 'dri'
  AND tablename LIKE 'eda_%'
ORDER BY tablename;
