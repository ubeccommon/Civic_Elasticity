# Democratic Resilience Index — Germany Prototype

## The Aquifer Model

A monitoring and forecasting system for democratic resilience, modeled on hydrological
systems: surface runoff (fast signals), percolation (medium-term dynamics), and deep
aquifer (structural foundations).

```
┌─────────────────────────────────────────────────────┐
│  SURFACE LAYER (days–weeks)                         │
│  Protests, hate crimes, parliamentary disruptions   │
├─────────────────────────────────────────────────────┤
│  PERCOLATION LAYER (months–years)                   │
│  Voter turnout, trust surveys, party fragmentation  │
├─────────────────────────────────────────────────────┤
│  DEEP AQUIFER (years–decades)                       │
│  Inequality, demographics, education, media         │
└─────────────────────────────────────────────────────┘
```

## Data Sources

| Layer        | Source              | Type          | Frequency   |
|-------------|---------------------|---------------|-------------|
| Deep        | Destatis/GENESIS    | Gini, demographics | Annual  |
| Deep        | V-Dem               | Democracy indices   | Annual  |
| Percolation | Bundeswahlleiter    | Election data       | Per election |
| Percolation | Eurobarometer       | Trust surveys       | Biannual |
| Surface     | ACLED               | Protest events      | Daily    |
| Cross-cut   | World Press Freedom | Press freedom       | Annual   |

## Stack

- **Python 3.x** — ingestion, processing, analysis
- **PostgreSQL/PostGIS** — storage with spatial and temporal indexing
- **GENESIS REST API** — German federal statistics
- **V-Dem Dataset** — democracy indicators (CSV download)

## Setup

```bash
pip install -r requirements.txt
# Configure database connection in config/settings.py
python -m ingestion.run_all
```

## Licence

- **Code:** MIT – see [LICENSE](LICENSE).
- **Our own outputs** (CEI and index tables, reports and documentation in `Documents/`, `docs/` and `outputs/`):
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), credit "CSRE – Civic Society Resilience and Elasticity".
- **Values derived from V-Dem** (Germany's national percolation and resilience values):
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), as the V-Dem licence requires.
  Coppedge et al. 2026, V-Dem Country-Year Dataset v16, doi:10.23696/vdemds26.
- **Source data** is not part of this repository and keeps its own terms: INKAR (BBSR Bonn), VG250
  (© GeoBasis-DE / BKG, dl-de/by-2-0), Die Bundeswahlleiterin, Eurostat, Deutscher Freiwilligensurvey,
  Mehr Demokratie e.V., OffeneRegister.de. Credit each source as its provider asks.

Secrets (database and API credentials) go in a local `.env`, never into the repository; copy
`.env.example` and fill it in.
