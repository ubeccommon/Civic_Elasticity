-- ============================================================================
-- 009_drop_eda.sql
-- Removes the tables and views of the exploratory analysis of February 2026
-- (former migration 007_eda_results.sql, workstreams A to E).
--
-- That analysis was withdrawn on 26.12.2026: it used an earlier CEI, and two
-- workstreams counted unemployment, SGB II and child poverty in the wrong
-- direction. The files were last contained in commit c6eb583.
--
-- Safe to run again, and on a database that never had these objects.
-- No CASCADE: if anything else depends on them, the migration stops and says so.
-- ============================================================================
BEGIN;

DROP VIEW  IF EXISTS dri.v_eda_crisis_heatmap;
DROP VIEW  IF EXISTS dri.v_eda_kreis_profile;

DROP TABLE IF EXISTS dri.eda_phase3_candidates;
DROP TABLE IF EXISTS dri.eda_recovery;
DROP TABLE IF EXISTS dri.eda_typology;
DROP TABLE IF EXISTS dri.eda_crisis_response;
DROP TABLE IF EXISTS dri.eda_yearly_cei;

COMMIT;
