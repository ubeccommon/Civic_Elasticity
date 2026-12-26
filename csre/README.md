# CSRE — Civic Society Resilience and Elasticity

Extension to the DRI dashboard adding the **Civic Elasticity Index (CEI)**. The aim is a
regime-neutral measure of civil society's capacity for regeneration after stress.
The published version 1 does not reach that aim yet: eight of its nine indicators describe
social and economic conditions, one (turnout) describes participation. See the main README.

## Architecture

This integrates into the existing DRI project as a `csre/` package. It uses
the same database patterns (`utils.db`, `config.settings`), the same normalized
schema (`dri.indicators` → `dri.observations` → `dri.normalized_scores`), and
extends the scoring pipeline with a new `elasticity` layer.

```
your-project/
├── config/settings.py          # existing
├── utils/db.py                 # existing  
├── models/scoring.py           # existing (now also normalizes elasticity layer)
├── ingestion/inkar.py          # existing (source for Phase 1 proxies)
├── sql/
│   ├── 001_schema.sql          # existing
│   ├── 002_postgis_views.sql   # existing
│   ├── 003_kreis_views.sql     # existing
│   └── 004_civic_elasticity.sql  # ← NEW
├── csre/                       # ← NEW PACKAGE
│   ├── __init__.py
│   ├── run_csre.py             # orchestrator
│   ├── dashboard_pages.py      # three new Streamlit pages
│   ├── ingestion/
│   │   ├── phase1_proxies.py   # derive from INKAR
│   │   └── bundeswahlleiter_kreis.py  # Kreis-level turnout
│   ├── models/
│   │   └── scoring_cei.py      # CEI computation
│   └── sql/
│       └── 004_civic_elasticity.sql
├── dashboard.py                # existing (add 3 page routing blocks)
└── run_all.py                  # existing (add csre source)
```

## Installation

```bash
# From your project root:
cp -r csre/ csre/
cp csre/sql/004_civic_elasticity.sql sql/

# Install scipy if not already present (for correlation analysis)
pip install scipy --break-system-packages
```

## Usage

### Standalone

```bash
python -m csre.run_csre                     # Full pipeline
python -m csre.run_csre --migrate           # Schema migration only
python -m csre.run_csre --phase1            # Derive INKAR proxies
python -m csre.run_csre --phase2            # Bundestag elections per Kreis and Land
python -m csre.run_csre --score             # Normalize + compute CEI
python -m csre.run_csre --weights 0.4 0.3 0.3  # Custom weights
```

### Integrated with run_all.py

Add to `run_all.py` main(), before the scoring pipeline section:

```python
if args.source in ("csre", "all"):
    try:
        from csre.run_csre import run_csre_pipeline
        run_csre_pipeline()
    except Exception as e:
        print(f"\n⚠ CSRE pipeline failed: {e}")
```

And add `"csre"` to the `--source` choices list.

## Pipeline

### Phase 1: Proxy Derivation (no new data sources)

Maps existing INKAR observations to elasticity-layer indicators:

| Source indicator | → Elasticity indicator | Dimension | Direction |
|---|---|---|---|
| `inkar_unemployment` | `ce_unemployment_inv` | assoc_regen | inverted |
| `inkar_gdp_per_capita` | `ce_gdp_capacity` | assoc_regen | positive |
| `inkar_population_density` | `ce_pop_density` | assoc_regen | positive |
| `inkar_sgb2_rate` | `ce_sgb2_inv` | bridging_capital | inverted |
| `inkar_child_poverty` | `ce_child_poverty_inv` | bridging_capital | inverted |
| `inkar_migration_balance` | `ce_net_migration` | bridging_capital | positive |
| `inkar_broadband` | `ce_broadband` | norm_renego | positive |
| `inkar_physician_density` | `ce_physician_density` | norm_renego | positive |

### Phase 2: Bundeswahlleiter Turnout

Turnout per Kreis, and turnout, AfD share and party fragmentation per Land, for the Bundestag elections of
2017, 2021 and 2025, from the official files in `official_data/btw/`.

### Scoring

1. The existing `models/scoring.py → normalize_all_indicators()` handles 
   elasticity-layer indicators automatically (they're registered with 
   `layer='elasticity'` in `dri.indicators`)
2. `csre/models/scoring_cei.py` reads the normalized scores, groups by 
   dimension via `dri.elasticity_dimension_map`, and computes the weighted 
   composite CEI
3. Default weights: equal thirds. Adjustable via `--weights`

### CEI Formula

```
CEI = w₁ × mean(assoc_regen indicators) 
    + w₂ × mean(bridging_capital indicators) 
    + w₃ × mean(norm_renego indicators)
```

## Dashboard Integration

See the `INTEGRATION_GUIDE` in `csre/dashboard_pages.py` for exact code.
Three additions to `dashboard.py`:

1. Import the page renderers
2. Add page names to the sidebar radio
3. Add `elif` routing blocks

New pages:
- **📊 Elasticity Map** — CEI choropleth across ~400 Kreise
- **📈 Elasticity Trends** — time series per Kreis or Land
- **🔬 Resilience vs Elasticity** — scatterplot + correlation analysis

## Schema

New database objects (all idempotent):

| Object | Type | Description |
|---|---|---|
| `dri.civic_elasticity_index` | table | CEI composite scores per region/date |
| `dri.elasticity_dimension_map` | table | Maps indicator_keys to dimensions |
| `dri.v_kreis_elasticity` | view | Latest CEI + geometry |
| `dri.v_kreis_elasticity_timeseries` | view | Full CEI time series |
| `dri.v_elasticity_indicators_latest` | view | Latest elasticity indicators |
| `dri.v_resilience_vs_elasticity` | view | Combined DRI + CEI for QGIS |

The `dri.indicators` layer CHECK constraint is extended to include `'elasticity'`.

## Future Phases

- **Phase 3**: Vereinsregister (association registrations/dissolutions)
- **Phase 4**: Freiwilligensurvey, Mehr Demokratie e.V., Landesmedienanstalten
