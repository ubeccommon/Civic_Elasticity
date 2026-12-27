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

Working prototype, December 2026. Public website: https://csre.ubec.network (16 of 21 pages online; the five pages of
the decision support system are in preparation). The website is a static build from the same database; its build
script is not in this repository yet.

Three pages of the website are descriptive analyses computed in the browser from the published series: "Crisis and
Recovery" (GDP per capita and unemployment around 2008/09 and 2020), "Types of Kreise" (social situation against
economic strength and density) and "Change of Turnout" (Bundestag elections 2017, 2021, 2025). They describe
conditions and participation; none of them tests whether civic elasticity helps a Kreis to recover.

Three measures, for different questions:

- **Civic Elasticity Index (CEI)** for the 400 Kreise: rank scores from 0 to 1, averaged per dimension, then
  over the three dimensions (associational regeneration, bridging capital, normative renegotiation). The
  published version 1 ("social conditions and participation") uses nine indicators measured per Kreis: eight from
  INKAR and turnout in Bundestag elections. Net migration does not count in 22 Kreise with a reception centre for
  refugees (table `dri.cei_exclusions`, `sql/008_cei_views.sql`). Version 2 will use only civic indicators measured
  per Kreis, as soon as there are three.
- **Structural conditions** of the Kreise: mean rank score of the social and economic indicators of the deep layer
  (table `dri.resilience_index`, level `kreis`; called resilience index of the Kreise until December 2026).
- **Resilience index for Germany**: Bundestag turnout, the Gini coefficient and the V-Dem Liberal Democracy
  Index, each with its own value on a 0–1 scale. Ranks are kept for comparison only.

Party vote shares do not enter any index. The indicator key `extremist_vote_share` is historical: it holds the
AfD second-vote share, marked `neutral` and shown for context only.

The decision support system (`csre/dss/`) is exploratory and not calibrated against observed developments. Its
parameters, including the tipping point θ_crit = 0.35, are defaults, not estimates. Until 26.12.2026 its diffusion
term had the wrong sign; results produced before that date are not valid. Its state variable is the structural
conditions score of each Kreis; the CEI it shows beside it is the published one (`dri.v_cei_kreis_only_3035`).

The exploratory analysis of February 2026 (workstreams A to E) is withdrawn and no longer in this repository. It used
an earlier CEI, and workstreams B and D counted three indicators in the wrong direction. Its results must not be
cited. The files were last contained in commit c6eb583; `sql/009_drop_eda.sql` removes its tables from an existing
database.

## Data Sources

| Source | Used for | Level |
|---|---|---|
| INKAR 2025 (BBSR Bonn) | Economy, social conditions, population, broadband, physicians | Kreise |
| Die Bundeswahlleiterin | Turnout; party fragmentation and AfD share as context | Germany, Länder; turnout also Kreise |
| Eurostat | Gini coefficient; GDP deflator for the Kreis panel | Germany |
| GERDA | Turnout panel since 1990; not in the published indices | Kreise |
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
cp .env.example .env                      # fill in the database connection (PostgreSQL with PostGIS)

python setup_db.py                        # schema: the numbered files in sql/, in order
python run_all.py --source geo            # boundaries: Länder
python run_all.py --source geo_kreise     # boundaries: Kreise
python run_all.py --source inkar          # downloads INKAR 2025 (1.2 GB)
python run_all.py --source elections      # Germany since 1990
python run_all.py --source eurostat
python run_all.py --source vdem           # needs the V-Dem CSV in data/vdem/
python -m csre.run_csre                   # elections per Kreis and Land, CEI, yearly CEI, both panels
python run_all.py --score-only            # resilience index for Germany
python -m csre.validate_cei --html        # checks and report in outputs/cei_validation/
python -m pytest tests/                   # models, panels, backtest and shocks, no database; needs pytest, numpy, scipy
streamlit run dashboard.py
```

The CEI of every Kreis can be compared with the published map by its fingerprint:

```sql
SELECT md5(string_agg(ags_code || ':' || cei_score, ',' ORDER BY ags_code)) FROM dri.v_cei_kreis_only_3035;
-- 21 December 2026: dbe0f1e27f5109aa634aafce8199f55b
```

**Tested** on 21.12.2026 from an empty database with the INKAR values, national series and boundaries published on
the website: the code gives this fingerprint, the published yearly CEI and 75.4 % for Germany in 2025.

**Not covered yet:**

- The boundary loaders use GeoJSON files from GitHub, while the published maps use BKG VG250 with Hanau inside the
  Main-Kinzig-Kreis, as in INKAR. This step is not in the repository.
- The build script of the website is not in the repository.
- `ingestion/elections.py` contains the results for Germany since 1990 as typed-in values.

**Known limits of the index.** CEI version 1 does not measure civic elasticity yet. Eight of its nine indicators
describe social and economic conditions, and it shares them with the structural conditions of the Kreise (r = 0.87).
It is a comparison of the Kreise at one point in time and says nothing about recovery after a shock.

From `csre.validate_cei` (nine indicators, 400 Kreise): the three indicators of
Normative Renegotiation (broadband, general practitioners, turnout) do not vary together (Cronbach's α −0.20), and
those of Associational Regeneration hardly do (0.18). In Bridging Capital (0.75), basic income support and child poverty
are almost the same measure (rank correlation 0.98). The dimension scores are summaries of different conditions.
Full report of 21.12.2026: `docs/validation/cei_report_2026-12-21.html`.

## Kreis panel on fixed scales

`dri.kreis_panel` holds the eight INKAR indicators per Kreis and year, 1995 to 2023, for trend analysis. Ranks do not
show how much a value changed; here each value is measured in standard deviations from the mean of 2017. GDP per capita is at constant 2020 prices.
Every value stands in its own year, and gaps stay empty. The CEI does not use the panel.

```bash
psql -v ON_ERROR_STOP=1 -f sql/010_kreis_panel.sql   # existing database only; setup_db.py includes it
python -m csre.models.panel                          # rebuild
python -m csre.models.panel --check                  # compare with the sources, writes nothing
```

Known limits, also in `dri.kreis_panel_scale.note`:

- **Broadband** has no values for 2018 and 2019 and a break between 2021 and 2022, when the share falls in 333 of 400 Kreise.
  The survey method of the source, the Breitbandatlas, was changed in 2022
  ([IHK Hannover 2026, p. 4](https://www.ihk.de/blueprint/servlet/resource/blob/7098334/6903758cf0edecc0f6a2be2ec940a0b7/standortanalyse-breitband-2026-data.pdf));
  since then it rests on mandatory deliveries per address
  ([Bundesnetzagentur](https://www.bundesnetzagentur.de/SharedDocs/Pressemitteilungen/DE/2024/20240624_Breitband.html)).
- **Net migration** covers moves within Germany only. It cannot measure arrivals from abroad.
- **Child poverty** starts in 2016, so it has no value before the arrivals of 2015.
- **One GDP deflator** serves all Kreise; there is none per Kreis.
- A higher z is a higher value, not a better one. Differences between Kreise are not causes.

## Turnout panel

`dri.turnout_panel` holds turnout per Kreis in Bundestag, European and Landtag elections since 1990, on the 400 Kreise
of INKAR for all years: 8,601 rows, of which 8,057 count. `dri.turnout_election` lists all 153 elections with the
official result. The view `dri.v_turnout_deviation` compares each Kreis with the same election elsewhere. The CEI does
not use the panel, and it holds no votes for parties.

The source is GERDA, the [German Election Database](https://github.com/awiedem/german_election_data). Its files are not in
this repository. Take them from commit `5d042a48af6b97e7b300c0ebe3816993ba16ac2f`; other versions are refused.

```bash
G=https://media.githubusercontent.com/media/awiedem/german_election_data/5d042a48af6b97e7b300c0ebe3816993ba16ac2f/data
mkdir -p data/gerda && cd data/gerda
curl -fLO $G/federal_elections/county_level/final/federal_cty_harm.csv
curl -fLO $G/european_elections/final/european_muni_harm.csv
curl -fLO $G/state_elections/final/state_harm_23.csv && cd ../..
psql -v ON_ERROR_STOP=1 -f sql/011_turnout_panel.sql   # existing database only; setup_db.py includes it
python -m csre.ingestion.turnout_panel --files         # check the files in data/gerda/ (or GERDA_DIR), no database
python -m csre.ingestion.turnout_panel                 # rebuild
python -m csre.ingestion.turnout_panel --check         # compare with the files, writes nothing
```

Known limits:

- **Rheinland-Pfalz 1991 to 2016** has no values in the source, **Bayern 1994 to 2013** no eligible persons.
- **Brandenburg 1990, 1994 and 1999**, **Mecklenburg-Vorpommern 1990** and, in Sachsen 2004, **Leipzig and
  Nordsachsen** are incomplete and do not count.
- **Missing elections:** European before 2009, Schleswig-Holstein 1992 and Thüringen 1990.
- **Postal votes** were partly counted outside the Gemeinde. GERDA allocates them, so some Kreis values are estimates.
- **Same day:** another Bundestag, European or Landtag election is recorded, municipal elections are not.
- **Voting age** fell to 16 in some elections, see `dri.turnout_election.min_age`.
- **Baden-Württemberg:** voters are up to 0.2 % below the official result; the reason is not known.
- **Thüringen 2017:** six Kreise differ from the turnout used in the CEI, because they exchanged Gemeinden later. GERDA
  puts them on today's boundaries.

## Backtest

`csre/models/backtest.py` tests forecasts per Kreis on the past. Every method sees only the data up to the origin of a
forecast, and all methods are scored on the same elections and years. So far only baselines are in it: they are what a
model has to beat before its output may be called a forecast.

```bash
psql -v ON_ERROR_STOP=1 -f sql/012_backtest.sql   # existing database only; setup_db.py includes it
python -m csre.models.backtest                    # needs both panels; prints the skill table
python -m csre.models.backtest --check            # compare with a new calculation, writes nothing
```

Mean absolute error of the best baseline (27 December 2026, view `dri.v_backtest_skill`):

| Target | Ahead | Best baseline | Error | Targets |
|---|---|---|---|---|
| Bundestag turnout | next election | last value | 3.8 points | 8 |
| | the one after | mean of the Kreis | 5.1 points | 6 |
| The same, mean of the election taken as known | next election | AR(1) | 1.5 points | 8 |
| | the one after | AR(1) | 1.6 points | 6 |
| Unemployment rate | 1 year | mean change so far | 0.46 points | 17 |
| | 2 years | last value | 0.65 points | 15 |
| | 4 years | last value | 0.87 points | 11 |
| GDP per capita at 2020 prices | 1 year | AR(1) | 1.1 thousand EUR | 26 |
| | 2 years | AR(1) | 1.6 thousand EUR | 24 |
| | 4 years | AR(1) | 1.9 thousand EUR | 20 |

**When a model passes:** its mean error is below that of every baseline, and it beats the best one in enough separate
elections or years that luck alone does so in at most 5 % of cases (7 of 8 Bundestag elections). Targets whose forecast
periods overlap count once. For the Bundestag election after next and for unemployment in four years there are only three
separate targets: too few to decide.

Known limits:

- **The 400 Kreise move together.** One election is one test, not 400. Intervals therefore come from the errors of whole
  elections or years. The 80 % interval of the last value holds 77 % of the Kreise over six Bundestag elections, but 34 %
  in 2025 and 52 % in 2009.
- **With the mean of the election taken as known,** the result says how well the position of a Kreis can be forecast. It is
  not a forecast of turnout.
- **One year ahead is a nowcast:** INKAR ends in 2023, GDP in 2022.
- **Revised data:** the backtest uses the values published today. Real errors would be larger.

## Economic shock response

`csre/models/shock.py` measures how unemployment and real GDP per capita changed after the crisis of 2009 and after
COVID-19, against the last year before each shock. Both are economic. **This is not civic elasticity.**

```bash
psql -v ON_ERROR_STOP=1 -f sql/013_shock_response.sql   # existing database only; setup_db.py includes it
python -m csre.models.shock                             # needs both panels; prints the results
python -m csre.models.shock --check                     # compare with a new calculation, writes nothing
```

| Mean of the Kreise | Unemployment, 2009 | Unemployment, 2020 | Real GDP per capita, 2009 | Real GDP per capita, 2020 |
|---|---|---|---|---|
| First year | +0.36 points | +0.79 points | −5.5 % | −3.7 % |
| Back at the old level | 2010 | not by 2021 | 2011 | 2022 |
| Kreise that were worse | 300 | 398 | 377 | 356 |
| Differences between Kreise beyond ordinary years | 59 % | 0 % | 34 % | 0 % |
| The same against 2013 to 2019 only | 72 % | 22 % | 55 % | 16 % |

The last two rows are shares of variance, with the level before the shock, East and population density held constant.
Kreise that did worse in 2009 tended to do worse in 2020 as well (correlation 0.34 for unemployment, 0.33 for GDP), so
the differences are not all chance. They are too small for a ranking.

Known limits:

- **Values of single Kreise are for internal use.** There is no half-life per Kreis: the noise does not allow it.
- **Unemployment in 2022 and 2023 does not count.** From June 2022 refugees from Ukraine count as unemployed, without a loss of
  jobs ([Land Baden-Württemberg](https://www.baden-wuerttemberg.de/de/service/presse/pressemitteilung/pid/mehr-arbeitslose-wegen-einbeziehung-von-ukraine-fluechtlingen)).
- **Everyone was hit at once,** so there is no unaffected group. Differences between Kreise are not causes.
- **The old level is not the old trend.** Unemployment was falling before 2009: against the trend of the three years before, it
  was 1.7 points too high in 2009, not 0.4.
- **Two shocks are two cases.** Short-time work and the industries of a Kreis are not in the data.
- **Turnout:** no stable link between the response of a Kreis and its later turnout.

## Licence

- **Code:** MIT – see [LICENSE](LICENSE).
- **Our own outputs** (CEI and index tables, reports and documentation in `Documents/`, `docs/` and `outputs/`):
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), credit "CSRE – Civic Society Resilience and Elasticity".
- **Values derived from V-Dem** (Germany's national percolation and resilience values):
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), as the V-Dem licence requires.
  Coppedge et al. 2026, V-Dem Country-Year Dataset v16, doi:10.23696/vdemds26.
- **Source data** keeps its own terms and, except for the election files in `official_data/btw/`
  (© Die Bundeswahlleiterin, dl-de/by-2-0), the totals in `official_data/elections/` and the GDP deflator in
  `official_data/deflator/` (Source: Eurostat),
  is not part of this repository: INKAR (BBSR Bonn), VG250 (© GeoBasis-DE / BKG, dl-de/by-2-0), Die Bundeswahlleiterin, Eurostat, Deutscher Freiwilligensurvey,
  Mehr Demokratie e.V., OffeneRegister.de, GERDA (Heddesheimer, Hilbig, Sichart and Wiedemann 2025,
  doi:10.1038/s41597-025-04811-5; federal elections CC BY 4.0, for the others the terms are not clear, so they are for
  internal use). Credit each source as its provider asks.

Secrets (database and API credentials) go in a local `.env`, never into the repository; copy
`.env.example` and fill it in.
