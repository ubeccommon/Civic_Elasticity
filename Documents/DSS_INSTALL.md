# CSRE Decision Support System — Integration Guide

## Quick Install

```bash
cd ~/CSRE
tar xzf csre_dss_v2.tar.gz

# 1. Create DSS database tables
python run_all.py --setup

# 2. Auto-patch dashboard.py and run_all.py
python patches/integrate_dss.py --apply

# 3. Run DSS pipeline (calibrate + forecast)
python -m csre.dss.run_dss

# 4. Restart dashboard
streamlit run dashboard.py
```

## What's in the tarball

```
csre/dss/                          # NEW — Decision Support System package
├── __init__.py                    # Package init, triggers model registration
├── base.py                        # Abstract base classes & data containers
├── registry.py                    # Model auto-discovery
├── loader.py                      # NEW — Bridges dri.* tables ↔ DSS SystemState
├── run_dss.py                     # NEW — DSS pipeline runner
├── dashboard_pages.py             # NEW — 3 Streamlit pages for DSS
├── demo.py                        # Synthetic demo (no DB needed)
├── models/
│   ├── __init__.py                # Auto-registers all models
│   ├── bistable_rd.py             # ✅ Core: bistable reaction-diffusion
│   ├── zener.py                   # ⏳ Stub: per-Kreis viscoelastic
│   ├── sir_civic.py               # ⏳ Stub: system-level compartmental
│   └── elasticity.py              # ⏳ Stub: economics elasticity
├── scenarios/
│   ├── __init__.py
│   └── engine.py                  # Scenario runner & comparator
└── spatial/
    ├── __init__.py
    └── graph.py                   # KreisGraph from PostGIS

sql/
└── 005_dss_schema.sql             # NEW — DSS tables, views, indexes

patches/
└── integrate_dss.py               # NEW — Auto-patches dashboard.py + run_all.py
```

## What the integration patches do

### dashboard.py (3 changes)

1. **Import block** — adds lazy `_HAS_DSS` import (graceful if DSS not installed)
2. **Sidebar pages** — adds 3 new pages to the navigation radio
3. **Page routing** — adds `elif` blocks for the 3 DSS pages

### run_all.py (2 changes)

1. **Source choice** — adds `"dss"` to `--source` argument choices
2. **Pipeline block** — adds DSS calibration + forecast after CSRE ingestion

Both patches are **idempotent** — running twice won't duplicate changes.
Backups are saved as `*.bak.dss` before any modification.

## New database objects (005_dss_schema.sql)

| Object | Type | Purpose |
|--------|------|---------|
| `dri.dss_model_params` | table | Calibrated model parameters |
| `dri.dss_scenarios` | table | Scenario definitions |
| `dri.dss_forecast_runs` | table | Forecast run audit trail |
| `dri.dss_forecasts` | table | Per-Kreis per-timestep forecasts |
| `dri.dss_indicators` | table | Model-computed indicators |
| `dri.v_dss_forecast_latest` | view | Latest forecast per scenario |
| `dri.v_dss_indicators_latest` | view | Latest indicator values |
| `dri.v_dss_scenario_comparison` | view | Δθ vs baseline |

## New dashboard pages

| Page | Content |
|------|---------|
| 🔮 **Scenario Comparison** | System-wide θ trajectory, depletion fraction, delta distribution |
| 🌊 **Wave Analysis** | Calibrated parameters, spatial indicators, wave speed/direction |
| 🔧 **Sensitivity Explorer** | Interactive parameter sliders, θ_crit sweep, wave speed plot |

## DSS pipeline commands

```bash
# Full pipeline (calibrate + forecast)
python -m csre.dss.run_dss

# Calibrate only
python -m csre.dss.run_dss --calibrate-only

# Forecast only (uses last calibrated params or defaults)
python -m csre.dss.run_dss --forecast-only

# Synthetic demo (no database needed)
python -m csre.dss.run_dss --demo

# Or via run_all.py
python run_all.py --source dss
```

## Data flow

```
dri.observations ─────────┐
dri.resilience_index ──────┤
dri.civic_elasticity_index ┤
dri.regions (PostGIS) ─────┘
         │
         ▼
    loader.py → SystemState
         │
         ├── calibrate() → ModelParameters → dri.dss_model_params
         │
         ├── forecast()  → ForecastResult  → dri.dss_forecasts
         │                                    dri.dss_indicators
         └── compare()   → ComparisonResult → dashboard pages
```
