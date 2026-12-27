-- ============================================================================
-- 011_turnout_panel.sql
-- Turnout per Kreis and election (roadmap step 2). Filled by
-- csre/ingestion/turnout_panel.py. Needs 001. Safe to run again: no table is
-- dropped and no existing rows change.
--
-- Eligible persons and voters only, no votes for parties. Nothing here touches the CEI.
-- ============================================================================
BEGIN;

-- ── One row per election ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.turnout_election (
    election_key      text PRIMARY KEY,
    election_type     text     NOT NULL CHECK (election_type IN ('btw', 'eu', 'ltw')),
    land              char(2),
    election_date     date     NOT NULL,
    min_age           smallint NOT NULL CHECK (min_age IN (16, 18)),
    official_eligible bigint,
    official_voters   bigint,
    official_turnout  double precision,
    sum_eligible      bigint,
    sum_voters        bigint,
    n_kreise          integer  NOT NULL,
    n_counted         integer  NOT NULL,
    status            text     NOT NULL CHECK (status IN ('counted', 'partly', 'not_counted', 'no_data')),
    reason            text     NOT NULL DEFAULT '',
    publishable       boolean  NOT NULL,
    computed_at       timestamptz NOT NULL DEFAULT now(),
    CHECK ((election_type = 'ltw') = (land IS NOT NULL))
);
COMMENT ON TABLE dri.turnout_election IS
  'All Bundestag (btw), European (eu) and Landtag (ltw) elections 1990-2026, with the official result and the sum of the '
  'Kreise in dri.turnout_panel. no_data: the source has no values, so there are no rows in the panel.';
COMMENT ON COLUMN dri.turnout_election.official_turnout IS 'Percent';
COMMENT ON COLUMN dri.turnout_election.publishable IS
  'true: the source allows publication (GERDA federal elections, CC BY 4.0). false: internal use until the licence is clear';

-- ── One row per Kreis and election ──────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dri.turnout_panel (
    region_id    integer NOT NULL REFERENCES dri.regions(id),
    election_key text    NOT NULL REFERENCES dri.turnout_election(election_key),
    eligible     integer CHECK (eligible > 0),
    voters       integer NOT NULL CHECK (voters > 0),
    turnout      double precision CHECK (turnout > 0 AND turnout < 100),
    logit        double precision,
    same_day     text    NOT NULL DEFAULT '',
    counted      boolean NOT NULL,
    reason       text    NOT NULL DEFAULT '',
    PRIMARY KEY (region_id, election_key),
    CHECK ((eligible IS NULL) = (turnout IS NULL) AND (turnout IS NULL) = (logit IS NULL)),
    CHECK (NOT counted OR turnout IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_turnout_panel_election ON dri.turnout_panel (election_key);
COMMENT ON TABLE dri.turnout_panel IS
  'Eligible persons and voters per Kreis and election, on the 400 Kreise of INKAR for all years. Source: GERDA.';
COMMENT ON COLUMN dri.turnout_panel.turnout  IS 'Percent: voters / eligible';
COMMENT ON COLUMN dri.turnout_panel.logit    IS 'ln(turnout / (100 - turnout)), the fixed scale for models';
COMMENT ON COLUMN dri.turnout_panel.same_day IS
  'Another election of dri.turnout_election held in this Kreis on the same day: btw, eu or ltw. Municipal elections are not recorded';
COMMENT ON COLUMN dri.turnout_panel.counted  IS 'false: incomplete at the source, see reason. Do not use in models or charts';

-- ── Election effect and deviation of each Kreis ─────────────────────────────
CREATE OR REPLACE VIEW dri.v_turnout_deviation AS
SELECT p.region_id, r.ags_code, e.election_key, e.election_type, e.land, e.election_date, e.min_age, p.same_day,
       p.turnout, p.logit,
       avg(p.logit) OVER w            AS election_effect,
       p.logit - avg(p.logit) OVER w  AS deviation,
       count(*) OVER w                AS n_compared
  FROM dri.turnout_panel p
  JOIN dri.turnout_election e USING (election_key)
  JOIN dri.regions r ON r.id = p.region_id
 WHERE p.counted
WINDOW w AS (PARTITION BY p.election_key);
COMMENT ON VIEW dri.v_turnout_deviation IS
  'Counted rows only. election_effect: mean logit of all Kreise in the same election (each Kreis counts once); deviation: '
  'the Kreis against it. For Landtag elections the comparison stays within the Land; with n_compared below 6 (Berlin, '
  'Hamburg, Bremen) it says nothing. A deviation is a difference, not a cause.';

-- ── What may be published ───────────────────────────────────────────────────
CREATE OR REPLACE VIEW dri.v_turnout_public AS
SELECT r.ags_code, e.election_type, e.election_date, p.eligible, p.voters, p.turnout, p.same_day
  FROM dri.turnout_panel p
  JOIN dri.turnout_election e USING (election_key)
  JOIN dri.regions r ON r.id = p.region_id
 WHERE p.counted AND e.publishable;
COMMENT ON VIEW dri.v_turnout_public IS
  'Bundestag elections only. Credit: Heddesheimer, Hilbig, Sichart and Wiedemann 2025, GERDA, doi:10.1038/s41597-025-04811-5, CC BY 4.0';

COMMIT;
