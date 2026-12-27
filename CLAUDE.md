# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Democratic Resilience Index (DRI)** with **CSRE (Civic Society Resilience and Elasticity)** extension. A sub-national indicator database and decision support system monitoring democratic health at the Kreis (NUTS-3 district) level across ~400 German Kreise.

Built on the **Aquifer Model** — three temporal layers (surface/percolation/deep) plus a fourth **elasticity** layer added by CSRE for the Civic Elasticity Index (CEI). CEI version 1 describes social conditions and participation; it does not yet measure civil society's regeneration capacity.

## Common Commands

```bash
# Database setup
python setup_db.py

# Full DRI ingestion + scoring pipeline
python run_all.py

# CSRE pipeline (all 5 phases)
python -m csre.run_csre

# CSRE individual phases
python -m csre.run_csre --migrate          # Schema migration only
python -m csre.run_csre --phase1           # Derive INKAR proxies
python -m csre.run_csre --phase2           # Bundestag elections per Kreis and Land
python -m csre.run_csre --score            # Normalize + compute CEI
python -m csre.run_csre --yearly           # Yearly CEI 2017-2023
python -m csre.run_csre --panel            # Kreis panel on fixed scales
python -m csre.models.panel --check        # Compare the stored panel with its sources
python -m csre.run_csre --turnout          # Turnout per Kreis and election (files in data/gerda/)
python -m csre.ingestion.turnout_panel --check  # Compare the stored turnout with the files
python -m csre.run_csre --backtest         # Backtest with baselines, prints the skill table
python -m csre.run_csre --shocks           # Economic shock response of 2009 and COVID-19
python -m csre.run_csre --weights 0.4 0.3 0.3  # Custom CEI weights

# DSS calibration + forecast
python -m csre.dss.run_dss

# DSS synthetic demo (no DB required)
python -m csre.dss.demo

# Dashboard
streamlit run dashboard.py

# Tests of the forecast model, both panels, the backtest and the shock response (no database)
python -m pytest tests/

# Diagnostics
python -m csre.validate_cei
python -m csre.diagnose_cei_dimensions
```

## Architecture

### Three-Tier Pipeline

1. **Ingestion** (`ingestion/` for DRI, `csre/ingestion/` for CSRE) — fetches data from external APIs (GENESIS, ACLED, Eurostat, INKAR, Overpass) and upserts into PostgreSQL
2. **Scoring** (`models/scoring.py` for DRI, `csre/models/scoring_cei.py` for CEI) — normalizes indicators to [0,1] and computes composite indices
3. **Dashboard** (`dashboard.py` + `csre/dashboard_pages.py` + `csre/dss/dashboard_pages.py`) — Streamlit app with choropleth maps, time series, and DSS forecasts

### Database Schema (PostgreSQL + PostGIS)

All tables live in the `dri` schema. Migrations are in `sql/` and run sequentially (001–013, there is no 007):
- **Core** (001): `regions`, `data_sources`, `indicators`, `observations`, `normalized_scores`, `layer_indices`
- **Spatial views** (002–003): PostGIS geometry aggregation, materialized views (`mv_kreis_latest`, `mv_east_west`)
- **CSRE** (004): `civic_elasticity_index`, `elasticity_dimension_map`, adds `'elasticity'` layer
- **DSS** (005): `dss_model_params`, `dss_scenarios`, `dss_forecast_runs`, `dss_forecasts`
- **Proxemics** (006): `proxemic_indicators`, `proxemic_diffusion_params`
- **Removed** (007, 009): 007 held the tables of the February 2026 EDA, which is withdrawn; `009_drop_eda.sql` drops them from an existing database
- **Published views** (008): `v_cei_kreis_only_3035` (website, WMS), `cei_kreis_yearly`, `resilience_vdem_compare`; `cei_exclusions` lists values that do not count in the CEI
- **Kreis panel** (010): `kreis_panel` holds the eight INKAR indicators per Kreis and own year as z against 2017, `kreis_panel_scale` the transform, reference mean and SD of each. Use it for every time series; percent ranks are for maps only. Filled by `csre/models/panel.py`
- **Turnout panel** (011): `turnout_panel` holds eligible persons, voters, turnout and logit per Kreis for Bundestag, European and Landtag elections since 1990, `turnout_election` all elections with the official result. Use only `counted` rows; `v_turnout_deviation` compares each Kreis with the same election elsewhere. Only `v_turnout_public` (Bundestag) may be published. No party votes. Filled by `csre/ingestion/turnout_panel.py`
- **Backtest** (012): `backtest_target`, `backtest_forecast`, `backtest_score` and the view `v_backtest_skill` hold rolling-origin forecasts of the baselines. A new model goes into `MODELS` in `csre/models/backtest.py`: a function of `Past`, which ends at the origin. Call its output a forecast only if `verdict()` passes. Targets with `publishable = false` (Landtag) are for internal use
- **Shock response** (013): `shock`, `shock_response` (per Kreis, internal, never as a ranking), `shock_area`, `shock_outcome`, `shock_test`: unemployment and real GDP per capita after 2009 and 2020, compared with ordinary years. Economic, so do not call it civic elasticity. Rows with `counted = false` do not measure the shock. Filled by `csre/models/shock.py`

### CSRE Five Phases

| Phase | Module | What it does |
|-------|--------|-------------|
| 1 | `csre/ingestion/phase1_proxies.py` | Maps 8 INKAR indicators to elasticity proxies (no new sources) |
| 2 | `csre/ingestion/bundeswahlleiter_kreis.py` | Turnout per Kreis; turnout, AfD share and fragmentation per Land, from `official_data/btw/` |
| 3 | `csre/ingestion/vereinsregister.py` | Association registrations/dissolutions |
| 4 | `csre/ingestion/freiwilligensurvey.py`, `buergerbegehren.py`, `local_media.py` | Volunteering, citizens' initiatives, media density |
| 5 | `csre/ingestion/osm_proxemics.py` | OSM/Overpass civic venue accessibility (~4.5h full run; use local Overpass mirror for bulk) |

### Decision Support System (DSS)

Located in `csre/dss/`. Primary model is **BistableReactionDiffusion** (`models/bistable_rd.py`) — solves a PDE on the Kreis adjacency graph:
```
∂θ/∂t = -D·L·θ + f(θ; α, θ_r, θ_s) - S(t)
```
where θ is civic saturation [0,1], L is the graph Laplacian (degree minus adjacency) from PostGIS adjacency, and S(t) is scenario shocks. Each step is split into sub-steps (`n_substeps()`) so that the explicit scheme stays stable. The state θ is the structural conditions score (`dri.resilience_index`); the CEI shown with it is the published view `dri.v_cei_kreis_only_3035`, not `dri.civic_elasticity_index`. The **ProxemicBistableRD** wrapper (`models/proxemic_diffusion.py`) adds per-Kreis diffusivity modifiers based on Hall's proxemics theory.

Alternative models: SIRCivic (compartmental), Zener (elasticity tensor). All implement the abstract `BaseModel` in `csre/dss/base.py`.

### CEI Formula

```
CEI = w₁ × mean(assoc_regen) + w₂ × mean(bridging_capital) + w₃ × mean(norm_renego)
```

Three dimensions mapped via `dri.elasticity_dimension_map`:
- **Associational Regeneration**: unemployment (inv), GDP/capita, population density
- **Bridging Capital**: SGB II welfare (inv), child poverty (inv), net migration
- **Normative Renegotiation**: broadband, physician density, voter turnout

## Key Patterns

- **Database access**: Always use `utils.db.get_connection()` / `get_cursor()` context managers. Bulk inserts via `psycopg2.extras.execute_values()` with `page_size=5000`. Use `%s` placeholders (psycopg2), not `?`.
- **Upsert pattern**: `utils.db.upsert_observations()` for idempotent data loading
- **Indicator registration**: `utils.db.get_or_create_indicator()` — idempotent, looks up by `indicator_key`
- **Configuration**: `.env` for secrets (DB creds, API keys), `config/settings.py` for constants and `INDICATOR_REGISTRY`
- **Streamlit caching**: Use `@st.cache_data(ttl=300)` for database queries in dashboard pages
- **Graceful degradation**: Dashboard and `run_all.py` wrap optional modules in try/except so partial failures don't block the rest
- **Phase 5 rate limiting**: 10-second pause between Overpass API requests per Kreis
