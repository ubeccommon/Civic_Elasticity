# CSRE – Civic Society Resilience and Elasticity

Democratic Resilience Index and Civic Elasticity Index for Germany (prototype).

## The Aquifer Model

A monitoring and forecasting system for democratic resilience, modeled on hydrological
systems: surface runoff (fast signals), percolation (medium-term dynamics), and deep
aquifer (structural foundations).

```
┌─────────────────────────────────────────────────────┐
│  SURFACE LAYER (days–weeks)                         │
│  Protests, events (not measured yet)                │
├─────────────────────────────────────────────────────┤
│  PERCOLATION LAYER (months–years)                   │
│  Voter turnout, democratic institutions             │
├─────────────────────────────────────────────────────┤
│  DEEP AQUIFER (years–decades)                       │
│  Inequality, economy, demographics                  │
└─────────────────────────────────────────────────────┘
```

## Status

Working prototype, December 2026. Public website: https://csre.ubec.network (9 of 22 pages online, the others
in preparation). The website is a static build from the same database; its build script is not in this
repository yet.

Two indices, for different questions:

- **Civic Elasticity Index (CEI)** for the 400 Kreise: rank scores from 0 to 1, averaged per dimension, then
  over the three dimensions (associational regeneration, bridging capital, normative renegotiation). The
  published version uses nine indicators measured per Kreis: eight from INKAR and turnout in Bundestag elections.
- **Resilience index for Germany**: Bundestag turnout, the Gini coefficient and the V-Dem Liberal Democracy
  Index, each with its own value on a 0–1 scale. Ranks are kept for comparison only.

Party vote shares do not enter any index. The indicator key `extremist_vote_share` is historical: it holds the
AfD second-vote share, marked `neutral` and shown for context only.

The decision support system (`csre/dss/`) is exploratory and not calibrated against observed developments.

## Data Sources

| Source | Used for | Level |
|---|---|---|
| INKAR 2025 (BBSR Bonn) | Economy, social conditions, population, broadband, physicians | Kreise |
| Die Bundeswahlleiterin | Turnout; party fragmentation and AfD share as context | Germany, Länder; turnout also Kreise |
| Eurostat | Gini coefficient | Germany |
| V-Dem v16 | Democracy indices | Germany |
| BKG VG250 | Boundaries | Kreise, Länder |
| Deutscher Freiwilligensurvey | Volunteering | Länder |
| Mehr Demokratie e.V. | Citizens' initiatives | Länder |
| Local media | Rough estimate | Länder |
| OffeneRegister.de (2019) | Associations; under revision, not in the published CEI | Kreise |

Loaders for ACLED, Destatis/GENESIS, Regionalstatistik and OpenStreetMap are in the code, but none of their
data is in the published indices.

## Stack

Python 3.10+, PostgreSQL with PostGIS, Streamlit and Plotly for the internal dashboard.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env          # fill in the database connection

# database schema, in this order
for f in 001_schema 002_postgis_views 003_kreis_views 004_civic_elasticity 005_dss_schema \
         006_proxemics 006_proxemics_fix 007_eda_results 008_cei_views; do
  psql -d democratic_resilience -v ON_ERROR_STOP=1 -f "sql/$f.sql"
done

python run_all.py --source inkar     # one source at a time; see python run_all.py --help
python run_all.py --score-only       # resilience index
python -m csre.run_csre --score      # Civic Elasticity Index
streamlit run dashboard.py
```

**Known gaps** (next pull request). The published results cannot yet be rebuilt from this repository alone:

- `python setup_db.py` stops at a file that only `psql` can run; use the loop above.
- `python -m csre.run_csre` without options stops because two function names are wrong; run the phases as
  modules, for example `python -m csre.ingestion.phase1_proxies`.
- The loader for turnout per Kreis and the calculation of the yearly CEI are missing.
- `ingestion/elections_states.py` contains typed-in values. Do not run it; this also means not running
  `python run_all.py` without `--source`.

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
