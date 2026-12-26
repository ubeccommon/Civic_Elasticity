# CSRE Decision Support System — Architecture & Design

> **Status, 26 December 2026.** The decision support system is exploratory and not calibrated. All parameter
> values in this document, including θ_crit = 0.35, are defaults set before any calibration, not estimates.
> The results in sections 4.3 and 4.4 come from a synthetic 50-node demo that ran before the sign of the
> diffusion term was corrected on 26.12.2026. They are not findings about German Kreise.

## 1. From Exploration to Decision Support

The CSRE platform to date has been a **monitoring and exploration** system: ingest open data, normalize it, layer it into the Aquifer Model, and let the analyst explore patterns. The DSS extends this into **forecasting, scenario analysis, and intervention modeling** — the step from "what happened" and "what is happening" to "what will happen if we do X."

This is the pivot that transforms the doctoral project from a descriptive framework into an operational tool for policymakers and civil society actors.

```
┌─────────────────────────────────────────────────────────────────────┐
│                    CSRE Platform Architecture                       │
│                                                                     │
│  ┌─────────────┐   ┌─────────────┐   ┌──────────────────────────┐  │
│  │  Ingestion   │──▶│  PostgreSQL  │──▶│  Scoring Pipeline        │  │
│  │  (existing)  │   │  (existing)  │   │  (existing)              │  │
│  └─────────────┘   └──────┬──────┘   └────────────┬─────────────┘  │
│                           │                        │                │
│                           ▼                        ▼                │
│                    ┌──────────────────────────────────────┐         │
│                    │  DECISION SUPPORT SYSTEM (NEW)       │         │
│                    │                                      │         │
│                    │  ┌─────────────┐  ┌──────────────┐  │         │
│                    │  │ Model       │  │  Scenario     │  │         │
│                    │  │ Registry    │  │  Engine       │  │         │
│                    │  └──────┬──────┘  └──────┬───────┘  │         │
│                    │         │                 │          │         │
│                    │  ┌──────┴─────────────────┴───────┐  │         │
│                    │  │         MODEL PLUGINS          │  │         │
│                    │  │  ┌──────────────────────────┐  │  │         │
│                    │  │  │ Bistable RD (✅ active)   │  │  │         │
│                    │  │  │ Zener SLS  (⏳ stub)      │  │  │         │
│                    │  │  │ SIR Civic  (⏳ stub)      │  │  │         │
│                    │  │  │ Elasticity (⏳ stub)      │  │  │         │
│                    │  │  │ [future models...]        │  │  │         │
│                    │  │  └──────────────────────────┘  │  │         │
│                    │  └────────────────────────────────┘  │         │
│                    └──────────────────────────────────────┘         │
│                                    │                                │
│                                    ▼                                │
│                    ┌──────────────────────────────┐                 │
│                    │  Dashboard / API / Reports   │                 │
│                    │  (existing + new DSS pages)  │                 │
│                    └──────────────────────────────┘                 │
└─────────────────────────────────────────────────────────────────────┘
```

## 2. Design Principles

**Plugin architecture.** Every model implements the same `BaseModel` interface (calibrate, forecast, compute_indicators). New models are added by creating a Python module that calls `registry.register()` — no modification to existing code required. This accommodates the reality that the doctoral project will develop models incrementally over three years.

**Common data contract.** All models consume and produce `SystemState` objects (collections of `KreisState` per year). This ensures any model can read the output of any other model, enabling composition: the bistable RD model produces θ_c trajectories that the SIR model classifies into compartments, while the Zener model's per-Kreis parameters feed the RD model's local reaction term.

**Scenario-driven.** The `ScenarioEngine` runs any combination of models × scenarios and produces comparable `ForecastResult` objects. This makes the system a genuine decision support tool: policymakers can ask "what happens under austerity vs. civic investment?" and get quantitative, spatially resolved answers.

**Spatial-first.** The Kreis graph (from PostGIS geometries) is the fundamental data structure. The bistable RD model operates on this graph via the graph Laplacian, and the spatial weight matrix feeds calibration of all models through Moran's I and spatial lag correlations.

## 3. Package Structure

```
csre/dss/
├── __init__.py              # Package init, imports trigger model registration
├── base.py                  # Abstract base classes and data containers
│   ├── BaseModel (ABC)      # Universal model interface
│   ├── SpatialModel         # PDE-on-graph models (extends BaseModel)
│   ├── PointModel           # Per-Kreis models (extends BaseModel)
│   ├── AggregateModel       # System-level models (extends BaseModel)
│   ├── KreisState           # State of a single Kreis
│   ├── SystemState          # State of the full landscape
│   ├── Scenario             # Intervention definition
│   ├── ForecastResult       # Model output (time series of states)
│   └── ModelParameters      # Calibrated parameter container
├── registry.py              # Model auto-discovery and lookup
├── spatial/
│   └── graph.py             # KreisGraph: adjacency, weights, Laplacian
│                              • build_graph_from_postgis() — real data
│                              • build_synthetic_graph() — testing
├── models/
│   ├── bistable_rd.py       # ✅ Core: bistable reaction-diffusion on graph
│   ├── zener.py             # ⏳ Stub: per-Kreis viscoelastic dynamics
│   ├── sir_civic.py         # ⏳ Stub: system-level compartmental model
│   └── elasticity.py        # ⏳ Stub: economics elasticity indicators
├── scenarios/
│   └── engine.py            # ScenarioEngine: run, compare, sensitivity
└── demo.py                  # Full pipeline demonstration
```

## 4. The Core Model: Bistable Reaction-Diffusion

### 4.1 The Equation

The model solves on the Kreis spatial graph:

```
∂θ/∂t = −D · K(θ) · L·θ  +  f(θ; θ_crit, θ_r, θ_s)  +  S(t)
         ─────────────       ──────────────────────       ────
         diffusion           reaction (local dynamics)    shocks
         (spatial coupling)  (bistable attractor)         (scenarios)
```

where:
- **θ(i,t)** is civic saturation of Kreis i at time t ∈ [0,1]
- **D** is the base diffusion coefficient (inter-Kreis signal transmission)
- **K(θ)** is van Genuchten conductivity (depleted regions transmit poorly)
- **L** is the graph Laplacian (from PostGIS Kreis adjacency)
- **f(θ)** = r·(θ-θ_r)·(θ_s-θ)·(θ-θ_crit) is the cubic bistable reaction term
- **S(t)** represents external shocks from scenario interventions

### 4.2 Key Parameters

| Parameter | Symbol | Default | Meaning |
|-----------|--------|---------|---------|
| Diffusion | D | 0.05 | Inter-Kreis civic signal transmission rate |
| Reaction rate | r | 1.0 | Speed of local civic dynamics |
| Civic bedrock | θ_r | 0.05 | Lower attractor (depletion trap) |
| Full capacity | θ_s | 0.95 | Upper attractor (healthy civic life) |
| Tipping point | θ_crit | 0.35 | Unstable equilibrium between attractors |
| Saturated conductivity | K_s | 1.0 | Maximum signal transmission |
| Channel diversity | n_vg | 2.0 | Van Genuchten shape (institutional channel diversity) |

### 4.3 Forecasting Capabilities

**Traveling wave speed.** The theoretical wave speed for the bistable front:

```
c = √(D·r/2) · (θ_s + θ_r − 2·θ_crit)
```

- c > 0: high-capacity state invades → recovery spreading
- c < 0: low-capacity state invades → depletion spreading
- c = 0: Maxwell point → front is stationary

The demo computed c = +0.047, indicating a slow recovery dynamic under current parameters.

**Spreading-extinction threshold.** Not every shock triggers a cascade. The critical nucleus size (minimum number of simultaneously depleted Kreise needed to trigger a self-sustaining depletion wave) scales as:

```
N_crit ~ π · (D/r) / (θ_crit − θ_mid)²
```

The demo estimated ~35 Kreise — a substantial simultaneous shock is needed to trigger cascade under baseline parameters.

**Spatial autocorrelation.** Moran's I = 0.823 in the demo describes the synthetic data of the demo. It is not evidence for spatial diffusion among Kreise.

### 4.4 Demo Results

The demo ran three scenarios over 2024–2035 on a 50-node synthetic graph:

| Scenario | Final mean θ | Depleted fraction | Δ vs baseline |
|----------|-------------|-------------------|---------------|
| **Baseline** | 0.709 | 22% | — |
| **Civic investment** (θ_crit → 0.25) | 0.831 | 12% | +0.122 |
| **Austerity** (θ_crit → 0.45, D → 0.03) | 0.550 | 42% | −0.159 |

The sensitivity analysis showed the tipping point θ_crit is the dominant policy lever:

| θ_crit | Final mean θ | Fraction depleted |
|--------|-------------|-------------------|
| 0.20 | 0.864 | 8% |
| 0.35 (baseline) | 0.709 | 22% |
| 0.50 | 0.486 | 50% |

This means: policies that lower the tipping point (making it harder for Kreise to fall into the depletion trap — e.g., civic infrastructure investment, association funding, media pluralism support) have disproportionate impact.

## 5. Model Plugin Interface

Any new model implements this interface:

```python
class MyModel(BaseModel):
    name = "my_model"
    family = ModelFamily.HYDROLOGICAL      # analytical tradition
    scope = ModelScope.POINT               # or SPATIAL, AGGREGATE
    layer = AquiferLayer.PERCOLATION       # Aquifer layer

    def calibrate(self, historical_states, **kwargs) -> ModelParameters:
        """Estimate parameters from CSRE data."""
        ...

    def forecast(self, initial_state, scenario, params=None) -> ForecastResult:
        """Run forward under a scenario."""
        ...

    def compute_indicators(self, state, params=None) -> dict:
        """Compute model-specific diagnostic indicators."""
        ...

# Auto-register
registry.register(MyModel())
```

The three specialized base classes handle different scopes:
- `SpatialModel` requires `step(state, dt, params) → SystemState` (PDE integration)
- `PointModel` requires `step_single(kreis, dt, params) → KreisState` (per-Kreis)
- `AggregateModel` requires `step_aggregate(compartments, dt, params) → dict` (system-level)

## 6. Planned Model Development

| Model | Status | Depends On | Doctoral Phase |
|-------|--------|------------|----------------|
| Bistable RD | ✅ Active | Spatial graph + θ_c time series | Year 1 |
| Elasticity indicators | ⏳ Interface | INKAR stress + engagement composites | Year 1 |
| Zener SLS | ⏳ Interface | Stress-strain composites per Kreis | Year 1–2 |
| SIR Civic | ⏳ Interface | θ_crit from bistable RD | Year 2 |
| Richards PDE | 🔮 Planned | Full Darcy-Richards spatial solver | Year 2 |
| Hysteresis analyzer | 🔮 Planned | Crisis episode identification | Year 2 |

## 7. Integration with Existing CSRE Platform

The DSS plugs into the existing architecture without modifying it:

**Data flow in:** `SystemState` objects are constructed from the `dri.resilience_index` and `dri.observations` tables via a loader function (to be written when connecting to the real database).

**Data flow out:** `ForecastResult` objects can be written to a new `dri.forecasts` table for dashboard display.

**Dashboard integration:** New Streamlit pages for scenario comparison, wave analysis, and sensitivity plots follow the same pattern as the existing `csre/dashboard_pages.py`.

**Spatial graph:** `build_graph_from_postgis()` constructs the `KreisGraph` from the existing `dri.regions` table's PostGIS geometries.

## 8. Running the Demo

```bash
cd /path/to/csre-project
python -m csre.dss.demo
```

This runs the full pipeline on synthetic data: graph construction → initial state → model configuration → wave analysis → three scenarios → comparison → sensitivity analysis. No database connection required.
