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
