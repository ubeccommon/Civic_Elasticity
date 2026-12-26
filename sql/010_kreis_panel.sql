-- ============================================================================
-- 010_kreis_panel.sql
-- Kreis panel on fixed scales (roadmap step 1). Filled by csre/models/panel.py.
-- Needs 001 and 008. Safe to run again: nothing is dropped and no existing rows change.
--
-- Why: percent ranks have a fixed mean and drop magnitudes, so they cannot show a
-- trend. Here every value is measured against the mean and standard deviation of
-- one fixed year. Nothing in this file touches the CEI.
-- ============================================================================
BEGIN;

-- ── One row per indicator: how its values are turned into z ─────────────────
CREATE TABLE IF NOT EXISTS dri.kreis_panel_scale (
    indicator_key varchar(100) PRIMARY KEY REFERENCES dri.indicators(indicator_key),
    transform     text    NOT NULL CHECK (transform IN ('identity', 'log', 'logit')),
    unit          text    NOT NULL,
    ref_year      integer NOT NULL,
    ref_mean      double precision NOT NULL,
    ref_sd        double precision NOT NULL CHECK (ref_sd > 0),
    n_ref         integer NOT NULL,
    note          text    NOT NULL DEFAULT '',
    computed_at   timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE dri.kreis_panel_scale IS
  'Fixed scale of each indicator in dri.kreis_panel: z = (value_t - ref_mean) / ref_sd. ref_mean and ref_sd come '
  'from the counted Kreise (counted = true) of ref_year. note: known limits of the series.';

-- ── One row per Kreis, indicator and year ───────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.kreis_panel (
    region_id     integer NOT NULL REFERENCES dri.regions(id),
    indicator_key varchar(100) NOT NULL REFERENCES dri.kreis_panel_scale(indicator_key),
    year          integer NOT NULL,
    value         double precision NOT NULL,
    value_adj     double precision NOT NULL,
    value_t       double precision NOT NULL,
    z             double precision NOT NULL,
    counted       boolean NOT NULL,
    clipped       boolean NOT NULL,
    PRIMARY KEY (region_id, indicator_key, year)
);
CREATE INDEX IF NOT EXISTS idx_kreis_panel_indicator_year ON dri.kreis_panel (indicator_key, year);
COMMENT ON TABLE dri.kreis_panel IS
  'INKAR indicators per Kreis and year on fixed scales. A year holds its own value only; a missing year has no row.';
COMMENT ON COLUMN dri.kreis_panel.value     IS 'Value as published by INKAR';
COMMENT ON COLUMN dri.kreis_panel.value_adj IS 'Same unit as value; GDP per capita at constant 2020 prices (national GDP deflator)';
COMMENT ON COLUMN dri.kreis_panel.value_t   IS 'value_adj after the transform in dri.kreis_panel_scale';
COMMENT ON COLUMN dri.kreis_panel.z         IS 'Standard deviations from the mean of the reference year. A higher z is a higher value, not a better one: see dri.indicators.direction';
COMMENT ON COLUMN dri.kreis_panel.counted   IS 'false: listed in dri.cei_exclusions (net migration in Kreise with a reception centre for refugees)';
COMMENT ON COLUMN dri.kreis_panel.clipped   IS 'true: share moved to the limit of 0.1 or 99.9 % before the logit; value keeps the original';

COMMIT;
