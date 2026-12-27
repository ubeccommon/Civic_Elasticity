-- ============================================================================
-- 013_shock_response.sql
-- Economic shock response of the Kreise (roadmap step 4). Filled by
-- csre/models/shock.py. Needs 010 and 011. Safe to run again: no table is
-- dropped and no existing rows change.
--
-- Unemployment and real GDP per capita after the crisis of 2009 and COVID-19.
-- This is not civic elasticity. Nothing in this file touches the CEI.
-- ============================================================================
BEGIN;

-- ── The shocks ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.shock (
    shock_key   text PRIMARY KEY,
    name        text    NOT NULL,
    before_year integer NOT NULL,
    last_year   integer NOT NULL CHECK (last_year > before_year),
    note        text    NOT NULL DEFAULT ''
);
COMMENT ON COLUMN dri.shock.before_year IS 'Last year before the shock; all responses are measured against it';

-- ── One row per Kreis, indicator and year. Internal: no ranking of Kreise ───
CREATE TABLE IF NOT EXISTS dri.shock_response (
    shock_key text    NOT NULL REFERENCES dri.shock(shock_key),
    indicator text    NOT NULL CHECK (indicator IN ('unemployment', 'gdp_real')),
    region_id integer NOT NULL REFERENCES dri.regions(id),
    year      integer NOT NULL,
    change    double precision NOT NULL,
    response  double precision NOT NULL,
    relative  double precision NOT NULL,
    adjusted  double precision NOT NULL,
    estimate  double precision,
    lower80   double precision,
    upper80   double precision,
    counted   boolean NOT NULL,
    reason    text    NOT NULL DEFAULT '',
    PRIMARY KEY (shock_key, indicator, region_id, year),
    CHECK ((estimate IS NULL) = (lower80 IS NULL) AND (estimate IS NULL) = (upper80 IS NULL))
);
COMMENT ON TABLE dri.shock_response IS
  'Internal use: most differences between single Kreise are no larger than in ordinary years. Do not rank Kreise by it. '
  'All responses: negative = worse.';
COMMENT ON COLUMN dri.shock_response.change   IS 'Against the year before the shock: percentage points of unemployment, percent of real GDP per capita';
COMMENT ON COLUMN dri.shock_response.response IS '100 x change of the logit (unemployment, sign reversed) or logarithm (GDP)';
COMMENT ON COLUMN dri.shock_response.relative IS 'response minus the mean of all Kreise';
COMMENT ON COLUMN dri.shock_response.adjusted IS 'relative with the level before the shock, East and population density held constant';
COMMENT ON COLUMN dri.shock_response.estimate IS
  'adjusted, pulled towards 0 by the share of its variance that ordinary years have too. NULL: no ordinary period of this length';
COMMENT ON COLUMN dri.shock_response.counted  IS 'false: the year does not measure the shock, see reason';

-- ── One row per area and year ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.shock_area (
    shock_key   text    NOT NULL REFERENCES dri.shock(shock_key),
    indicator   text    NOT NULL,
    area_type   text    NOT NULL CHECK (area_type IN ('germany', 'land', 'group')),
    area        text    NOT NULL,
    year        integer NOT NULL,
    n_kreise    integer NOT NULL,
    change      double precision NOT NULL,
    response    double precision NOT NULL,
    compared    double precision,
    ordinary    double precision,
    stands_out  boolean,
    counted     boolean NOT NULL,
    PRIMARY KEY (shock_key, indicator, area_type, area, year)
);
COMMENT ON TABLE dri.shock_area IS 'Means over the Kreise of an area; each Kreis counts once. Differences between areas are not causes';
COMMENT ON COLUMN dri.shock_area.compared   IS
  'Against all Kreise. Land: mean of adjusted. Group: mean of relative, because groups are built from what adjusted holds constant';
COMMENT ON COLUMN dri.shock_area.ordinary   IS
  'Usual size of compared for this area in ordinary periods of the same length (root mean square). Germany: standard deviation of response';
COMMENT ON COLUMN dri.shock_area.stands_out IS
  'Outside the 95 % range of ordinary periods. NULL: fewer than three such periods. Of 24 areas about one stands out by chance';

-- ── Resistance, recovery and what is left ───────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.shock_outcome (
    shock_key     text    NOT NULL REFERENCES dri.shock(shock_key),
    indicator     text    NOT NULL,
    area_type     text    NOT NULL,
    area          text    NOT NULL,
    n_kreise      integer NOT NULL,
    first_change  double precision NOT NULL,
    against_trend double precision NOT NULL,
    year_back     integer,
    last_counted  integer NOT NULL,
    last_change   double precision NOT NULL,
    n_worse       integer NOT NULL,
    n_back        integer NOT NULL,
    PRIMARY KEY (shock_key, indicator, area_type, area)
);
COMMENT ON COLUMN dri.shock_outcome.first_change  IS 'Resistance: change in the first year, percentage points or percent';
COMMENT ON COLUMN dri.shock_outcome.against_trend IS 'The same against the mean change of the three years before';
COMMENT ON COLUMN dri.shock_outcome.year_back     IS 'First later year in which the mean is at the old level or better; NULL: not by last_counted';
COMMENT ON COLUMN dri.shock_outcome.last_change   IS 'Change in last_counted against the year before the shock: what is left, not measured against a trend';
COMMENT ON COLUMN dri.shock_outcome.n_worse       IS 'Kreise that were worse in the first year';
COMMENT ON COLUMN dri.shock_outcome.n_back        IS 'Those of them that were back at their own old level in any later year up to last_counted';

-- ── Fixed tests ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.shock_test (
    test      text NOT NULL CHECK (test IN ('above_ordinary', 'above_ordinary_2013_2019', 'repeats', 'turnout')),
    shock_key text NOT NULL,
    indicator text NOT NULL,
    measure   text NOT NULL CHECK (measure IN ('relative', 'adjusted')),
    period    text NOT NULL DEFAULT '',
    estimate  double precision NOT NULL,
    lower95   double precision,
    upper95   double precision,
    PRIMARY KEY (test, shock_key, indicator, measure, period)
);
COMMENT ON TABLE dri.shock_test IS
  'above_ordinary: share of the variance between Kreise in the first year that ordinary years do not have. repeats: correlation '
  'of the first-year responses to both shocks. turnout: correlation of the first-year response with the later change of the '
  'relative position in Bundestag turnout. Intervals: whole Laender resampled';

COMMIT;
