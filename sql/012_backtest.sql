-- ============================================================================
-- 012_backtest.sql
-- Backtest of forecasts per Kreis (roadmap step 3). Filled by
-- csre/models/backtest.py. Needs 010 and 011. Safe to run again: no table is
-- dropped and no existing rows change.
--
-- A model may be called a forecast only if it beats all baselines here.
-- Nothing in this file touches the CEI.
-- ============================================================================
BEGIN;

-- ── One row per target and horizon ──────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.backtest_target (
    target_key    text     NOT NULL,
    horizon       smallint NOT NULL CHECK (horizon > 0),
    horizon_unit  text     NOT NULL CHECK (horizon_unit IN ('election', 'year')),
    description   text     NOT NULL,
    unit          text     NOT NULL,
    label         text     NOT NULL,
    n_targets     integer  NOT NULL,
    n_separate    integer  NOT NULL,
    wins_needed   integer,
    publishable   boolean  NOT NULL,
    note          text     NOT NULL DEFAULT '',
    computed_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (target_key, horizon)
);
COMMENT ON TABLE dri.backtest_target IS 'What is forecast, how far ahead, and how many past elections or years can test it';
COMMENT ON COLUMN dri.backtest_target.label IS
  'nowcast; forecast; or forecast given the result: the mean of the election is taken as known, so this is not a forecast of turnout';
COMMENT ON COLUMN dri.backtest_target.n_separate IS 'Targets whose forecast periods do not overlap; only these count as tests';
COMMENT ON COLUMN dri.backtest_target.wins_needed IS
  'A model must beat the best baseline in this many of n_separate targets (chance at most 5 %). NULL: too few targets to decide';

-- ── One row per Kreis and forecast ──────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.backtest_forecast (
    target_key    text     NOT NULL,
    horizon       smallint NOT NULL,
    method        text     NOT NULL,
    region_id     integer  NOT NULL REFERENCES dri.regions(id),
    origin_date   date     NOT NULL,
    target_date   date     NOT NULL CHECK (target_date > origin_date),
    point         double precision NOT NULL,
    lower80       double precision,
    upper80       double precision,
    observed      double precision NOT NULL,
    PRIMARY KEY (target_key, horizon, method, region_id, target_date),
    FOREIGN KEY (target_key, horizon) REFERENCES dri.backtest_target (target_key, horizon),
    CHECK ((lower80 IS NULL) = (upper80 IS NULL) AND (lower80 IS NULL OR (lower80 <= point AND point <= upper80)))
);
COMMENT ON TABLE dri.backtest_forecast IS
  'Forecasts made after the fact: every method saw only data up to origin_date. Values as published today, not as known then';
COMMENT ON COLUMN dri.backtest_forecast.lower80 IS '80 % interval from the earlier errors of the same method; NULL while there are fewer than two';

-- ── One row per method and election or year ─────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.backtest_score (
    target_key    text     NOT NULL,
    horizon       smallint NOT NULL,
    method        text     NOT NULL,
    is_baseline   boolean  NOT NULL,
    series        text     NOT NULL,
    target_date   date     NOT NULL,
    n_kreise      integer  NOT NULL,
    mae           double precision NOT NULL,
    bias          double precision NOT NULL,
    mae_land_out  double precision NOT NULL,
    crps          double precision,
    coverage80    double precision,
    width80       double precision,
    PRIMARY KEY (target_key, horizon, method, series, target_date),
    FOREIGN KEY (target_key, horizon) REFERENCES dri.backtest_target (target_key, horizon)
);
COMMENT ON TABLE dri.backtest_score IS 'Errors over the Kreise of one election or year. The Kreise of one election are not separate tests';
COMMENT ON COLUMN dri.backtest_score.series       IS 'DE, or the Land (two digits) of a Landtag election; /2 after an election without values';
COMMENT ON COLUMN dri.backtest_score.mae          IS 'Mean absolute error in the unit of the target';
COMMENT ON COLUMN dri.backtest_score.bias         IS 'Mean of observed minus forecast';
COMMENT ON COLUMN dri.backtest_score.mae_land_out IS 'mae when a method is fitted without the Land it is applied to';
COMMENT ON COLUMN dri.backtest_score.crps         IS 'Continuous ranked probability score of the whole distribution, unit of the target; lower is better';

-- ── Skill table ─────────────────────────────────────────────────────────────
CREATE OR REPLACE VIEW dri.v_backtest_skill AS
WITH m AS (
    SELECT target_key, horizon, method, is_baseline, count(*) AS n_targets, sum(n_kreise) AS n_forecasts,
           sum(mae * n_kreise) / sum(n_kreise)          AS mae,
           sum(mae_land_out * n_kreise) / sum(n_kreise) AS mae_land_out,
           count(crps)                                  AS n_intervals,
           sum(crps * n_kreise) / sum(n_kreise) FILTER (WHERE crps IS NOT NULL)       AS crps,
           sum(coverage80 * n_kreise) / sum(n_kreise) FILTER (WHERE crps IS NOT NULL) AS coverage80
      FROM dri.backtest_score
     GROUP BY target_key, horizon, method, is_baseline
), b AS (
    SELECT target_key, horizon, min(mae) AS best FROM m WHERE is_baseline GROUP BY target_key, horizon
)
SELECT m.*, 1 - m.mae / b.best AS skill, t.label, t.unit, t.publishable
  FROM m JOIN b USING (target_key, horizon) JOIN dri.backtest_target t USING (target_key, horizon);
COMMENT ON VIEW dri.v_backtest_skill IS
  'Mean over all targets, each Kreis forecast counts once. skill: share of the error of the best baseline that a method saves; '
  '0 for the best baseline itself, negative if worse';

COMMIT;
