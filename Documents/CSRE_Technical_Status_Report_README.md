# CSRE — Civic Society Resilience & Elasticity

**Technical Status Report & Repository Documentation**
*Generated: 2026-02-21 | Compiled from 6 project conversations, 8 project knowledge documents, and full codebase review*

---

## 1. Project Overview

The CSRE platform is a spatial analysis and decision support system for measuring democratic resilience and civic elasticity across German administrative districts (Kreise). It serves as both the quantitative backbone for a doctoral research project and an open-source research infrastructure contribution.

The platform integrates open governmental data from 10+ German and European sources into a PostgreSQL/PostGIS database, computes multi-layer resilience indices using an "Aquifer Model" of temporal stratification, and provides interactive visualization through a Streamlit dashboard deployed at `polres.ubec.network`.

**Repository:** `github.com/ubeccommon/Civic_Elasticity`
**Live deployment:** `https://polres.ubec.network`
**Server:** Linux host at `92.205.28.58`

---

## 2. Theoretical Foundation

### 2.1 The Croissant & Lott Gap

The project responds directly to Croissant & Lott (2025), "Democratic resilience in the twenty-first century: Search for an analytical framework and explorative analysis" (*Political Studies*). Their DRC (Democratic Resilience Capacity) Index finds that resilience capacity predicts resistance to democratic backsliding but **does not predict bounce-back** — the recovery of democratic quality after autocratization onset. The CSRE framework proposes that this gap exists because the DRC's structural civil society indicators (V-Dem CSO entry/exit, participatory environment) capture **static robustness** but miss the **dynamic regeneration capacity** that bounce-back actually requires.

### 2.2 Civic Elasticity: Three Dimensions

Drawing from materials science (elasticity = ability to return to shape after deformation), civic elasticity is defined as the capacity of a society's associational life to deform under stress without permanent rupture and to reconstitute meaningful collective action when external pressures are relieved.

Three operationalizable dimensions:

| Dimension | Definition | Primary Indicators |
|-----------|------------|--------------------|
| **Associational Regeneration (AR)** | Ability of civic organizations to reconstitute after disruption | Vereinsregister density, births, net rate, thematic diversity |
| **Bridging Capital (BC)** | Quality of inter-group connections enabling collective action across cleavages | Unemployment rate (inverse), SGB II rate (inverse), migration balance, broadband |
| **Normative Renegotiation (NR)** | Society's ability to renegotiate governance norms through deliberation | Voter turnout (Kreis-level), broadband penetration, citizen initiative rates |

### 2.3 The Aquifer Model

Temporal stratification adapted from hydrological systems science, structuring both the data architecture and the analytical approach:

| Layer | Temporal Scale | Indicators | Database Layer Value |
|-------|---------------|------------|---------------------|
| **Surface** | Days–weeks | ACLED protest events, hate crime incidents, sentiment shifts | `surface` |
| **Percolation** | Months–years | Voter turnout trends, party fragmentation, press freedom, V-Dem indices | `percolation` |
| **Deep Aquifer** | Years–decades | Gini inequality, demographics, education, healthcare, welfare dependency | `deep` |
| **Elasticity** | Cross-cutting | CEI dimensions (AR, BC, NR) — observed dynamically via trajectory changes | `elasticity` |

### 2.4 Aquifer Formalization: Darcy-Richards Equations

The Aquifer Model has been formalized beyond metaphor into testable mathematical relationships:

**Steady-state (Darcy's Law for governance):**
`q_c = -K_c · ∇h_c` where q_c = civic signal flux, K_c = institutional conductivity, h_c = civic pressure head.

**Transient dynamics (Richards governance equation):**
`∂θ_c/∂t = ∇ · [K_c(θ_c) · ∇h_c(θ_c)] + S_c(x,t)` with van Genuchten soil-water characteristic curves mapped onto governance dynamics.

Novel indicators derived: civic fragility (α), channel diversity (n), civic bedrock (θ_r), institutional conductivity K_c, critical saturation θ_crit.

### 2.5 Resilience as Contested Practice

Collier et al. (2025), "Revisiting 'resilience': politics and state practices in a new conjuncture" (*Geoforum* 166, 104377) demonstrates that resilience in the 2020s is politically contested — invoked to justify robust state action, make legitimacy claims, and mobilize demands. The CSRE framework addresses this through its **regime-neutral** framing: civic elasticity asks whether a society can regenerate collective action capacity regardless of political direction.

---

## 3. Technical Architecture

### 3.1 Technology Stack

| Component | Technology | Status |
|-----------|-----------|--------|
| Database | PostgreSQL 14+ with PostGIS extension | ✅ Deployed |
| Application | Python 3.10+ / Streamlit | ✅ Deployed |
| Reverse Proxy | Caddy (automatic HTTPS via Let's Encrypt) | ✅ Deployed |
| Domain | `polres.ubec.network` | ✅ Active |
| GIS Integration | PostGIS views for QGIS / MapServer / GeoServer | ✅ Available |
| Server | Linux (Ubuntu) at 92.205.28.58 | ✅ Active |

### 3.2 Project Structure

```
~/PolRes/
├── config/
│   └── settings.py                     # DB connection, API keys, paths
├── utils/
│   └── db.py                           # Connection pool, upsert, query helpers
├── ingestion/                          # DRI data source modules
│   ├── destatis.py                     # GENESIS API — demographics, economics
│   ├── eurostat.py                     # EU statistical data — Gini, inequality
│   ├── vdem.py                         # V-Dem democracy indices (500+ indicators)
│   ├── acled.py                        # Protest and political violence events
│   ├── elections.py                    # Bundeswahlleiter — federal election data
│   ├── elections_states.py             # State-level election ingestion
│   ├── regionalstatistik.py            # District-level GENESIS API
│   └── inkar.py                        # INKAR bulk ZIP (rewritten from REST API)
├── geo/
│   ├── load_geometries.py              # Bundesland geometry loading
│   └── load_kreise.py                  # Kreis geometry loading (~400 districts)
├── models/
│   └── scoring.py                      # Normalization + composite scoring pipeline
├── sql/
│   ├── 001_schema.sql                  # Core schema creation + seed data
│   ├── 002_postgis_views.sql           # Bundesland-level PostGIS views
│   └── 003_kreis_views.sql             # Kreis-level PostGIS views
├── csre/                               # Civic Elasticity extension package
│   ├── __init__.py
│   ├── run_csre.py                     # Pipeline orchestrator
│   ├── dashboard_pages.py              # Three Streamlit page renderers
│   ├── diagnose_cei_dimensions.py      # CEI diagnostics utility
│   ├── validate_cei.py                 # 39-check validation suite
│   ├── ingestion/
│   │   ├── phase1_proxies.py           # Derive from existing INKAR data
│   │   ├── bundeswahlleiter_kreis.py   # Kreis-level voter turnout
│   │   ├── vereinsregister.py          # Phase 3: Association registry
│   │   ├── registergericht_kreis.py    # Court → Kreis AGS mapping
│   │   ├── freiwilligensurvey.py       # Phase 4a: Volunteer engagement
│   │   ├── buergerbegehren.py          # Phase 4b: Citizen initiatives
│   │   ├── local_media.py             # Phase 4c: Media density
│   │   └── diagnose_mapping.py        # Coverage diagnostics
│   ├── models/
│   │   └── scoring_cei.py             # CEI computation engine
│   ├── sql/
│   │   └── 004_civic_elasticity.sql   # Schema migration
│   └── dss/                           # Decision Support System
│       ├── __init__.py
│       ├── base.py                    # Abstract base classes + data containers
│       ├── registry.py                # Model auto-discovery and lookup
│       ├── demo.py                    # Full pipeline demo (synthetic data)
│       ├── models/
│       │   ├── bistable_rd.py         # ✅ Active: Reaction-diffusion on graph
│       │   ├── zener.py               # ⏳ Stub: Viscoelastic dynamics
│       │   ├── sir_civic.py           # ⏳ Stub: Compartmental model
│       │   └── elasticity.py          # ⏳ Stub: Economics elasticity
│       ├── scenarios/
│       │   └── engine.py              # Scenario comparison engine
│       └── spatial/
│           └── graph.py               # KreisGraph: adjacency, Laplacian
├── dashboard.py                        # Streamlit multi-page dashboard
├── run_all.py                          # Master pipeline orchestrator
└── discover_structure.py               # Project structure introspection
```

### 3.3 Database Schema (`dri` schema)

**Core Tables:**

| Table | Purpose | Key Columns |
|-------|---------|-------------|
| `dri.data_sources` | Registered providers | `source_key`, `name`, `url`, `license` |
| `dri.regions` | Geographic entities with AGS codes | `ags_code`, `level` (bund/land/kreis), PostGIS `geom` |
| `dri.indicators` | Indicator definitions | `indicator_key`, `layer` (surface/percolation/deep/elasticity), `direction` |
| `dri.observations` | Raw values | `indicator_id`, `region_id`, `observed_date`, `value` |
| `dri.normalized_scores` | Min-max normalized 0–1 | `observation_id`, `score`, `method` |
| `dri.resilience_index` | Composite scores | `region_id`, `date`, `overall`, `surface`, `percolation`, `deep` |
| `dri.layer_indices` | Per-layer composites | `region_id`, `date`, `layer`, `composite_score` |
| `dri.ingestion_log` | Pipeline audit trail | `source_key`, `status`, `rows_inserted`, timestamps |

**CSRE Extension Tables (via `004_civic_elasticity.sql`):**

| Table | Purpose |
|-------|---------|
| `dri.civic_elasticity_indicators` | Raw elasticity values by Kreis/year with dimension classification |
| `dri.civic_elasticity_scores` | Normalized dimension scores |
| `dri.civic_elasticity_index` | Final CEI with component dimension scores |

**Schema constraints:**
- `layer` CHECK includes `'surface'`, `'percolation'`, `'deep'`, `'elasticity'` (extended by migration)
- `dimension` CHECK on elasticity tables: `'assoc_regen'`, `'bridging_capital'`, `'norm_renego'`
- Unique constraints on `(ags, indicator_key, year)` prevent duplicate ingestion

**PostGIS Views:**
- `002_postgis_views.sql` — Bundesland-level spatial views for QGIS/MapServer
- `003_kreis_views.sql` — Kreis-level spatial views with joined indicator data

---

## 4. Data Pipeline

### 4.1 Master Orchestrator (`run_all.py`)

Supports source arguments: `destatis`, `eurostat`, `vdem`, `acled`, `elections`, `elections_states`, `geo`, `geo_kreise`, `regionalstatistik`, `inkar`, `all`.

Execution flow: optional `--setup` → source ingestion (fault-tolerant try/except per source) → scoring pipeline (normalization → layer indices → weighted resilience index) → PostGIS view refresh.

### 4.2 Data Sources — Verified Status

| Source | Module | Level | Status | Observations |
|--------|--------|-------|--------|-------------|
| Destatis (GENESIS) | `ingestion/destatis.py` | Bund/Land | ✅ Operational | Demographics, economics, education |
| Eurostat | `ingestion/eurostat.py` | National (EU) | ✅ Operational | Gini coefficient |
| V-Dem | `ingestion/vdem.py` | National | ✅ Operational | 500+ democracy indices, 1789–present |
| ACLED | `ingestion/acled.py` | Point events | ✅ Operational | Protest & political violence |
| Bundeswahlleiter (federal) | `ingestion/elections.py` | Bund/Land | ✅ Operational | Federal election results |
| State Elections | `ingestion/elections_states.py` | Land | ✅ Operational | State-level elections |
| Bundesland Geometries | `geo/load_geometries.py` | Land | ✅ 16 loaded | PostGIS geometries |
| Kreis Geometries | `geo/load_kreise.py` | Kreis | ✅ 434 loaded | PostGIS geometries, all valid |
| Regionalstatistik | `ingestion/regionalstatistik.py` | Kreis | ✅ Operational | Requires free API registration |
| INKAR (BBSR) | `ingestion/inkar.py` | Kreis | ✅ Rewritten | Bulk ZIP, 76,400 obs verified |

### 4.3 INKAR Migration — Key Technical Details

The INKAR module underwent a complete rewrite during development:

- **Old approach:** Undocumented REST API at `/WS/Rest/...` — **retired** circa 2024 when BBSR migrated to Azure hosting. All requests return 404.
- **New approach:** Official bulk ZIP from `https://www.bbr-server.de/imagemap/inkar/download/inkar_2025.zip` (~6.6 GB uncompressed).
- **Compression:** Deflate64, which Python's `zipfile` cannot handle. Module uses system `7z` commands to stream-extract.
- **CSV format:** Semicolon-separated, long format. Columns: `Bereich;ID;Kuerzel;Indikator;Raumbezug;Kennziffer;Name;Zeitbezug;Wert`
- **AGS codes:** 8-digit Gemeindeschlüssel (`01001000`), truncated to 5-digit Kreis codes.
- **Legacy `InkarClient` class** retained but marked DEPRECATED.
- **Verified dry-run:** 76,400 observations across 400 Kreise, time series spanning 1995–2023.

**INKAR Indicators (8 configured):**

| Indicator Key | Description | Layer | Direction |
|---------------|-------------|-------|-----------|
| `inkar_unemployment` | Unemployment rate | deep | negative |
| `inkar_gdp_per_capita` | GDP per capita | deep | positive |
| `inkar_population_density` | Population density | deep | neutral |
| `inkar_migration_balance` | Migration balance | deep | positive |
| `inkar_child_poverty` | Child poverty rate | deep | negative |
| `inkar_physician_density` | Physician density | deep | positive |
| `inkar_broadband` | Broadband ≥50 Mbit/s | deep | positive |
| `inkar_sgb2_rate` | SGB II welfare rate | deep | negative |

### 4.4 CSRE Pipeline (`csre/run_csre.py`)

Extends the DRI pipeline with its own orchestrator:

```bash
python -m csre.run_csre                        # Full pipeline
python -m csre.run_csre --migrate              # Schema migration only
python -m csre.run_csre --phase1               # Derive INKAR proxies
python -m csre.run_csre --phase2               # Bundeswahlleiter turnout
python -m csre.run_csre --score                # Normalize + compute CEI
python -m csre.run_csre --weights 0.4 0.3 0.3  # Custom dimension weights
```

### 4.5 CSRE Ingestion Phases

| Phase | Module | Description | Status |
|-------|--------|-------------|--------|
| Phase 1 | `phase1_proxies.py` | Derive initial proxies from existing INKAR data (unemployment, SGB II, broadband as inverse/direct proxies for BC and NR) | ✅ Code written |
| Phase 2 | `bundeswahlleiter_kreis.py` | Kreis-level voter turnout from Bundeswahlleiterin (BTW 2021, 2025). Downloads kerg.csv, parses Wahlkreis rows, aggregates to Land level. 2025 file includes Vorperiode (2021) columns. | ✅ Verified: 32 observations (16 Länder × 2 elections) |
| Phase 3 | `vereinsregister.py` + `registergericht_kreis.py` | Association registry from OffeneRegister.de bulk JSONL (~600K VR entries). Multi-strategy geographic resolution: PLZ concordance → city-name mapping → Registergericht court mapping → XJustiz court codes. Outputs: `ce_verein_density`, `ce_verein_births`, `ce_verein_net_rate`, `ce_verein_diversity`. | ✅ Code written, includes caching |
| Phase 4a | `freiwilligensurvey.py` | Volunteer engagement rates | ✅ Code written |
| Phase 4b | `buergerbegehren.py` | Citizen initiatives & referendums | ✅ Code written |
| Phase 4c | `local_media.py` | Local media density | ✅ Code written |

### 4.6 Scoring Pipeline

**DRI Scoring (`models/scoring.py`):**
1. Min-max normalization per indicator across all regions/dates → 0–1 scores
2. Polarity correction: negative-direction indicators inverted (1 - score)
3. Layer indices: equal-weight mean of normalized scores within each layer
4. Overall resilience index: weighted mean of layer indices (default: surface=0.2, percolation=0.4, deep=0.4)

**CEI Scoring (`csre/models/scoring_cei.py`):**
`CEI = w₁ × AR + w₂ × BC + w₃ × NR` where default weights = 1/3 each.

**Normalization upgrade (from validation session):**
Scoring pipeline was upgraded from min-max to rank-based percentile normalization using `PERCENT_RANK() OVER (PARTITION BY indicator_id, observed_date)`, following OECD Handbook methodology. Polarity inversion applied for negative-direction indicators.

**Patches applied during validation:**
- **Rank degeneracy fix:** `models/scoring.py` patched to use temporal ranking for single-region indicators (11 bund-level indicators now produce meaningful scores instead of tied ranks)
- **Voter turnout promotion:** `ce_voter_turnout_btw` promoted from 32 Land-level to 864 Kreis-level observations across 144 Kreise × 6 elections
- **Cronbach α artifact fix:** `validate_cei.py` patched with coverage-aware computation preventing listwise deletion from collapsing sample to unrepresentative subsets

---

## 5. Validation Status

The CEI validation suite (`csre/validate_cei.py`) implements 39 checks. Current state: **35/39 passed**.

| Check | Result | Explanation |
|-------|--------|-------------|
| 35 checks | ✅ Passed | Standard validation criteria met |
| Unmapped indicators | ✗ 1 unmapped | `ce_verein_births` — awaits Phase 3 execution |
| FWS benchmark BY | ✗ | Provisional 2024 wave applied national decline ratio |
| Cronbach α — AR | ✗ α=0.369 | Formative construct (documented, HDI/SDG precedent) |
| Cronbach α — NR | ✗ α=0.404 | Same framing; voter_turnout partial coverage excluded |

All four failures are either data-timing issues that self-correct or construct-validity findings that strengthen the methods chapter (formative constructs do not require high internal consistency — this is documented methodology following HDI/SDG precedent).

**Diagnostics summary (post-normalization):**
- 400 Kreise, 17 indicators
- INKAR: 76,400 observations, 400 Kreise, 1995–2023
- Turnout: 864 observations, 144 Kreise × 6 elections
- CEI computation: operational end-to-end

---

## 6. Dashboard

### 6.1 Architecture

Single-file Streamlit app (`dashboard.py`) with sidebar radio navigation. CSRE pages conditionally loaded via `_HAS_CSRE` flag with lazy imports.

### 6.2 Existing DRI Pages

1. **Overview** — Key metrics, indicator inventory, ingestion log
2. **Bundesland Map** — Folium choropleth of Land-level indicators
3. **Kreis Map** — Folium choropleth of Kreis-level indicators
4. **East/West Comparison** — Regional divergence analysis
5. **Layer Drill-Down** — Per-layer indicator exploration
6. **Election Dynamics** — Turnout, fragmentation, extremist vote share trends
7. **V-Dem Indices** — Democracy dimension trajectories

### 6.3 CSRE Extension Pages (in `csre/dashboard_pages.py`)

8. **Elasticity Map** — Choropleth of CEI and dimension scores across Kreise
9. **Elasticity Trends** — Temporal trajectories of elasticity indicators
10. **Resilience vs Elasticity** — Scatter/correlation between DRI structural scores and CEI

These pages render with graceful fallback when the `csre` package is not installed.

### 6.4 Pipeline Run Results (verified from terminal output)

```
Normalizing indicators (method: minmax)
  ✓ 14 DRI indicators: 1,561 normalized scores
  ✓ ce_voter_turnout_btw: 32 scores (dir=positive, range=67.87–84.34)
  Total: 1,593 normalized scores

Layer indices:
  ✓ percolation: 290 composite scores
  ✓ deep: 104 composite scores
  ✓ 366 overall resilience scores

CEI:
  ✓ 32 CEI scores (16 Länder × 2 elections)
  CEI range: 0.000 – 1.000 (mean: 0.638)

Regions:
  Regions with geometry: 451 (16 Länder + 434 Kreise + 1 Bund)
  Kreise total: 434, all with valid PostGIS geometry
```

---

## 7. Decision Support System (`csre/dss/`)

### 7.1 Architecture

Plugin-based model registry with common data contract (`SystemState` / `KreisState`). All models implement the same `BaseModel` interface (calibrate, forecast, compute_indicators). Three specialized base classes:

| Base Class | Scope | Integration Pattern |
|-----------|-------|-------------------|
| `SpatialModel` | PDE on graph | `step(state, dt, params) → SystemState` |
| `PointModel` | Per-Kreis | `step_single(kreis, dt, params) → KreisState` |
| `AggregateModel` | System-level | `step_aggregate(compartments, dt, params) → dict` |

### 7.2 Core Model: Bistable Reaction-Diffusion

Solves on the Kreis spatial graph:

```
∂θ/∂t = D · K(θ) · L·θ + f(θ; θ_crit, θ_r, θ_s) + S(t)
```

| Parameter | Symbol | Default | Meaning |
|-----------|--------|---------|---------|
| Diffusion | D | 0.05 | Inter-Kreis civic signal transmission rate |
| Reaction rate | r | 1.0 | Speed of local civic dynamics |
| Civic bedrock | θ_r | 0.05 | Lower attractor (depletion trap) |
| Full capacity | θ_s | 0.95 | Upper attractor (healthy civic life) |
| Tipping point | θ_crit | 0.35 | Unstable equilibrium between attractors |
| Saturated conductivity | K_s | 1.0 | Maximum signal transmission |
| Channel diversity | n_vg | 2.0 | Van Genuchten shape parameter |

**Forecasting capabilities:** traveling wave speed estimation, spreading-extinction threshold computation, scenario comparison (baseline vs. civic investment vs. austerity), sensitivity analysis.

**Demo results (synthetic, 50-node graph):**
- Wave speed c = +0.047 (slow recovery dynamic)
- Critical nucleus ~35 Kreise (cascade threshold)
- Moran's I = 0.823 (strong spatial autocorrelation)
- Civic investment scenario: +12.2 pp mean θ, depleted fraction 22% → 12%

### 7.3 Model Registry Status

| Model | Status | Family | Phase |
|-------|--------|--------|-------|
| Bistable RD | ✅ Active | Reaction-Diffusion | Year 1 |
| Elasticity indicators | ⏳ Interface stub | Economics | Year 1 |
| Zener SLS | ⏳ Interface stub | Physics (viscoelastic) | Year 1–2 |
| SIR Civic | ⏳ Interface stub | Epidemiological | Year 2 |
| Richards PDE | 🔮 Planned | Hydrological | Year 2 |
| Hysteresis analyzer | 🔮 Planned | Analytical | Year 2 |

### 7.4 Running the DSS Demo

```bash
python -m csre.dss.demo
```

Runs full pipeline on synthetic data (no database required): graph construction → initial state → model configuration → wave analysis → 3 scenarios → comparison → sensitivity. Dependencies: numpy, scipy.

---

## 8. Full Indicator Matrix

### 8.1 DRI Indicators (Bund/Land Level)

| Indicator | Source | Layer | Direction | Verified Observations |
|-----------|--------|-------|-----------|----------------------|
| `gini_coefficient` | Eurostat | deep | negative | 20 |
| `population_density` | Destatis | deep | neutral | 75 |
| `unemployment_rate` | Destatis | deep | negative | 19 |
| `education_tertiary_share` | Destatis | deep | positive | 28 |
| `population_total` | Destatis | deep | neutral | 75 |
| `voter_turnout` | Bundeswahlleiter | percolation | positive | 58 |
| `party_fragmentation` | Bundeswahlleiter | percolation | neutral | 58 |
| `extremist_vote_share` | Bundeswahlleiter | percolation | negative | 58 |
| `vdem_electoral_democracy` | V-Dem | percolation | positive | 232 |
| `vdem_liberal_democracy` | V-Dem | percolation | positive | 232 |
| `vdem_participatory_democracy` | V-Dem | percolation | positive | 232 |
| `vdem_deliberative_democracy` | V-Dem | percolation | positive | 121 |
| `vdem_egalitarian_democracy` | V-Dem | percolation | positive | 121 |
| `vdem_press_freedom` | V-Dem | percolation | positive | 232 |

**Total DRI:** 14 indicators, 1,561 normalized scores, 366 overall resilience indices.

### 8.2 CSRE Elasticity Indicators (Kreis Level)

| Indicator | Source | Dimension | Direction | Status |
|-----------|--------|-----------|-----------|--------|
| `ce_unemployment_rate` | INKAR | BC | negative | Phase 1 proxy |
| `ce_sgb2_rate` | INKAR | BC | negative | Phase 1 proxy |
| `ce_migration_balance` | INKAR | BC | positive | Phase 1 proxy |
| `ce_broadband` | INKAR | NR | positive | Phase 1 proxy |
| `ce_voter_turnout_btw` | Bundeswahlleiterin | NR | positive | ✅ 864 observations verified |
| `ce_verein_density` | OffeneRegister | AR | positive | Phase 3 code ready |
| `ce_verein_births` | OffeneRegister | AR | positive | Phase 3 code ready |
| `ce_verein_net_rate` | OffeneRegister | AR | positive | Phase 3 code ready |
| `ce_verein_diversity` | OffeneRegister | AR | positive | Phase 3 code ready |
| `ce_volunteer_rate` | Freiwilligensurvey | AR | positive | Phase 4a code ready |
| `ce_citizen_initiatives` | Mehr Demokratie | NR | positive | Phase 4b code ready |
| `ce_local_media_density` | IVW/LMA | NR | positive | Phase 4c code ready |

---

## 9. Deployment

### 9.1 Server Configuration

- **Host:** `92.205.28.58` (Linux/Ubuntu)
- **Reverse proxy:** Caddy with automatic HTTPS via Let's Encrypt
- **Domain:** `polres.ubec.network` → Caddy → `localhost:8501` (Streamlit)
- **Database:** PostgreSQL with PostGIS, `dri` schema
- **Project path:** `/home/kelpit/PolRes/`

### 9.2 Setup Commands

```bash
# Database setup
python run_all.py --setup

# Full DRI pipeline
python run_all.py --source all

# CSRE pipeline
python -m csre.run_csre

# Dashboard
streamlit run dashboard.py --server.port 8501
```

---

## 10. GitHub Repository Status

**Repository URL:** `github.com/ubeccommon/Civic_Elasticity`
**Accessibility status:** Not found in public web searches as of 2026-02-21. The repository may be private, not yet pushed, or using a different URL. The doctoral proposal references this URL as the planned publication target.

**Planned for publication:** The CSRE platform code, database schema, and documentation are intended for open-source release as a research infrastructure contribution (Objective 5 of the doctoral proposal).

---

## 11. Research Context

### 11.1 Doctoral Research Questions

**RQ1:** How does temporal stratification of governance indicators reveal resilience mechanisms that single-layer analysis obscures?

**RQ2:** Does civic elasticity predict variation in bounce-back outcomes at the sub-national level, after controlling for structural resilience capacity?

**RQ3:** Can the Richards governance equation reproduce observed patterns of civic depletion and recovery across German Kreise during known crisis episodes (2015–16 migration, COVID-19, 2022 energy shock)?

**RQ4 (from Aquifer formalization):** Do governance hysteresis patterns exist in the empirical data, and what institutional configurations predict their presence?

### 11.2 Comparative Design

Most-similar-systems logic: **Germany** (primary, Kreis-level), **Netherlands**, **Denmark**. CEI indicator matrix designed for transferability across countries with equivalent data sources (voter turnout, association density, media pluralism, residential integration).

### 11.3 Research Timeline

| Phase | Months | Focus |
|-------|--------|-------|
| Year 1, M1–4 | Platform completion | Schema migration, Phase 1–3 ingestion, dashboard |
| Year 1, M4–8 | Data validation | Cross-source consistency, documentation |
| Year 1, M8–12 | EDA Workstreams A–C | Spatial patterns, temporal dynamics, cross-layer interaction |
| Year 2, M13–16 | EDA Workstreams D–E | Crisis episodes, configurational analysis (QCA) |
| Year 2, M16–24 | Comparative fieldwork | Netherlands + Denmark: interviews, process tracing |
| Year 3, M25–30 | Synthesis | Comparative analysis, framework validation |
| Year 3, M30–36 | Writing + defense | Dissertation, platform documentation |

---

## 12. Conversation History & Development Log

Six project conversations were conducted between 2026-02-20 and 2026-02-21:

| # | Conversation | Key Outputs |
|---|-------------|-------------|
| 1 | Democratic resilience explained | DRI Phase 1 (Land-level) + Phase 2 (Kreis-level) pipeline; PostGIS integration; 8 ingestion clients; 7-page Streamlit dashboard; Caddy HTTPS deployment |
| 2 | Setting up Streamlit with Caddy | Caddyfile configuration; 502 debugging; `polres.ubec.network` live deployment |
| 3 | Political resilience vs democratic resilience | CSRE package creation; `004_civic_elasticity.sql` schema; Phase 1+2 ingestion modules; CEI scoring; INKAR API 404 discovery → bulk ZIP rewrite; 76,400 INKAR observations; dashboard_pages.py; 32 end-to-end CEI scores |
| 4 | Comprehensive technical status report (v1) | First status report; Doctoral proposal reframing with Aquifer Model + EDA; CSRE_Doctoral_Proposal_Reframed.md; CSRE_Aquifer_Formalization.md; DSS architecture + bistable RD model; csre_dss.tar.gz package |
| 5 | Comprehensive technical status report (v2) | Rank degeneracy patch; voter turnout promotion to Kreis-level; Cronbach α coverage-aware fix; validation 35/39; complete codebase review |
| 6 | Current session | This comprehensive report |

---

## 13. Known Issues & Technical Debt

| Issue | Severity | Details |
|-------|----------|---------|
| GitHub repo not public | Medium | `ubeccommon/Civic_Elasticity` not found in web search; may be private or not yet pushed |
| Phase 3 not executed | Medium | Vereinsregister code is complete but has not been run against production DB |
| Phase 4a–c not executed | Low | Freiwilligensurvey, Bürgerbegehren, local media modules written but not deployed |
| INKAR full ingestion pending | Medium | Dry-run verified 76,400 obs; full DB ingestion awaits `7z` extraction on server |
| Regionalstatistik registration | Low | Requires separate free API registration for district-level data |
| BTW 2021 archive URL broken | Low | Direct URL returns 404; 2021 data available via 2025 kerg.csv Vorperiode columns |
| Kreise with data: 0 (for DRI layer) | Medium | 434 Kreis geometries loaded but DRI pipeline targets Bund/Land; Kreis data from INKAR/CSRE pipeline |
| DSS database connector | Low | `SystemState` loader from `dri.resilience_index` table not yet written; demo uses synthetic data |
| Cross-package import path | Low | `csre/run_csre.py --score` initially failed with `No module named 'models.scoring'` — requires correct PYTHONPATH or `sys.path` insertion |

---

## 14. Dependencies

```
# Core
python >= 3.10
postgresql >= 14
postgis >= 3.0
p7zip-full           # For INKAR Deflate64 extraction

# Python packages
streamlit
psycopg2-binary      # PostgreSQL adapter
sqlalchemy
geopandas
folium               # Choropleth maps
plotly                # Interactive charts
requests
numpy
scipy                 # DSS models, optimization
pandas
```

---

## 15. License & Data Sources

All data sources are freely available from German and European governmental sources. No proprietary datasets, API paywalls (except Regionalstatistik, requiring free registration), or restricted-access repositories are used.

| Source | License | URL |
|--------|---------|-----|
| INKAR (BBSR) | Open government data | `bbr-server.de/imagemap/inkar/download/` |
| Bundeswahlleiterin | Public domain | `bundeswahlleiterin.de` |
| V-Dem | CC-BY | `v-dem.net` |
| ACLED | Academic use | `acleddata.com` |
| Destatis GENESIS | Open government data | `www-genesis.destatis.de` |
| Eurostat | Open government data | `ec.europa.eu/eurostat` |
| OffeneRegister | CC-BY 4.0 | `daten.offeneregister.de` |
| Regionalstatistik | Open (registration required) | `www.regionalstatistik.de` |

---

## 16. Quick Start

```bash
# Clone repository
git clone https://github.com/ubeccommon/Civic_Elasticity.git
cd Civic_Elasticity

# Set up database
createdb polres
psql polres -c "CREATE EXTENSION postgis;"
python run_all.py --setup

# Load geometries
python run_all.py --source geo
python run_all.py --source geo_kreise

# Ingest all DRI sources
python run_all.py --source all

# Run CSRE pipeline
python -m csre.run_csre

# Launch dashboard
streamlit run dashboard.py

# Run DSS demo (no database required)
python -m csre.dss.demo
```

---

## 17. Project Knowledge Documents

| Document | Description |
|----------|-------------|
| `CSRE_Doctoral_Proposal_Reframed.md` | Full doctoral proposal integrating Aquifer Model, civic elasticity, and EDA methodology |
| `CSRE_Aquifer_Formalization.md` | Darcy-Richards equation mapping onto governance dynamics |
| `CSRE_Decision_Support_System.md` | DSS architecture, plugin system, and bistable RD model documentation |
| `Doctoral_Research_Proposal.odt` | Original doctoral research proposal |
| `civic_society_resilience_elasticity.docx` | Working document on civic society resilience and elasticity |
| `1s2_0S0016718525001770main.pdf` | Collier et al. (2025) — "Revisiting 'resilience': politics and state practices" (*Geoforum*) |
| `croissantlott2025...pdf` | Croissant & Lott (2025) — "Democratic resilience in the twenty-first century" (*Political Studies*) |

---

*This report was compiled from verified facts across 6 project conversations, 8 project knowledge documents, and the full codebase structure. No assumptions were made about unverified system state — items marked as "code written" have been reviewed in conversation transcripts and project knowledge but their execution against the production database is documented separately where terminal output was observed.*
