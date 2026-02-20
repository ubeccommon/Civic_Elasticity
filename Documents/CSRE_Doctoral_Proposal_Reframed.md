# Doctoral Research Proposal (Reframed)

**Civic Society Resilience and Elasticity: An Integrated Governance Analysis Using Open Data Explorative Methods and the Aquifer Model**

*Reframing of the original proposal: "Pathways to Democratic Resilience: Governance Performance, Adaptive Capacities, and Normative Foundations in Times of Crisis"*

Working Draft — February 2026

---

## 1. Introduction

The study of democratic resilience has reached a productive impasse. On one hand, comparative political science has made significant advances in conceptualizing and measuring the structural conditions that enable democracies to resist degradation. Croissant and Lott (2025) represent the state of the art, demonstrating across 103 democracies since 2000 that measurable resilience capacity — encompassing macro-institutional features, political actors, civic culture, and political community — significantly predicts a system's ability to prevent autocratization onset and democratic breakdown. On the other hand, their analysis reveals a striking null finding: these same structural capacities do not systematically predict bounce-back resilience, the ability of a system to recover democratic quality after a period of regression. This suggests that the conditions enabling resistance and those enabling recovery operate through fundamentally different mechanisms.

Simultaneously, critical geographic scholarship has recast resilience itself as a contested political norm. Collier, Cox, Grove, and O'Grady (2025) demonstrate that resilience in the 2020s can no longer be understood through the lens of neoliberal self-regulation that characterized early critical accounts. Resilience has become an explicit aim of robust state interventions, a pillar of state legitimacy claims, and a terrain over which political demands and counter-claims are made. This conjunctural shift demands analytical tools that treat the relationship between resilience and political-economic order as an empirical question rather than a theoretical presupposition.

This doctoral research responds to both challenges. It proposes an integrated analytical framework — Civic Society Resilience and Elasticity (CSRE) — that combines structural resilience measurement with a novel concept of civic elasticity, operationalized through a multi-layered temporal model (the Aquifer Model) and grounded in explorative data analysis of open governmental datasets at the sub-national level. The framework is deliberately regime-neutral: rather than presupposing that bounce-back must lead to democratic improvement, it asks how civil society's latent capacities for regeneration interact with governance structures across different temporal horizons to produce observed resilience outcomes.

The research contributes an open-source spatial analysis platform that integrates German federal, state, and district-level open data sources into a unified PostGIS/Streamlit infrastructure, enabling both the doctoral investigation and broader replication and extension by the research community. This platform already exists as a working prototype at polres.ubec.network, with approximately 76,400 district-level observations across ~400 German Kreise spanning 1995–2023 ingested from INKAR (BBSR), Regionalstatistik, GENESIS (Destatis), V-Dem, Bundeswahlleiter, ACLED, and Eurostat.

---

## 2. Problem Statement and Research Gap

### 2.1 The Bounce-Back Puzzle

Croissant and Lott's Democratic Resilience Capacity (DRC) Index aggregates four dimensions: macro-institutional features (judicial independence, legislative oversight, rule of law), political actors (anti-pluralist party strength, political polarization, political violence), civic culture and civil society (CSO health, power distribution), and political community (institutional trust, democratic satisfaction). Their Bayesian factor analysis demonstrates that these dimensions load coherently onto a single resilience capacity construct, and that this construct has a statistically significant and substantial positive effect on onset prevention and breakdown resistance.

Yet when applied to democratic turnaround cases — instances where systems recovered democratic quality after a period of regression — the DRC Index shows no systematic predictive power. Croissant and Lott themselves identify three possible explanations: operationalization limitations, insufficient temporal measurement (the 1-year lag before breakdown may already reflect the corrosive impact of regression), or a genuine disconnection between structural capacity and bounce-back. They explicitly call for future studies to develop alternative operationalizations of bounce-back resilience.

This research takes up that call by proposing that the disconnect is real but explicable. The structural indicators in the DRC Index — V-Dem's core civil society index (CSO entry/exit, repression, participatory environment) — capture the static health of civic space at a point in time. Bounce-back, however, is a dynamic process that depends on latent capacities for civic regeneration that cannot be observed in point-in-time snapshot measurements. A society may have a formally weakened CSO landscape yet retain deep informal networks, cultural practices of collective action, and institutional memory that enable rapid civic reconstitution once conditions shift.

### 2.2 Temporal Stratification: The Aquifer Model

Existing resilience frameworks treat indicators as existing on a single temporal plane. The CSRE framework introduces explicit temporal stratification through the Aquifer Model, adapted from hydrological systems science. Just as groundwater systems operate across distinct temporal horizons — surface runoff responding to immediate precipitation, percolation filtering through geological strata over months and years, deep aquifers changing over decades — governance resilience and civic capacity operate at different temporal scales:

**Surface Layer (days to weeks):** Fast-moving signals that indicate immediate civic stress or mobilization — protest events, hate crime incidents, parliamentary disruptions, real-time sentiment shifts. These are observable through event databases (ACLED) and media monitoring.

**Percolation Layer (months to years):** Medium-term institutional and participatory dynamics — voter turnout trends, party system fragmentation, press freedom shifts, trust survey trajectories. These filter surface signals into structural patterns and are observable through election data (Bundeswahlleiter), democracy indices (V-Dem), and regular surveys.

**Deep Aquifer (years to decades):** Structural foundations that change slowly but determine the long-run trajectory — socioeconomic inequality (Gini via Eurostat/Destatis), demographic composition, educational attainment, healthcare infrastructure (INKAR), welfare dependency (SGB II rates via Regionalstatistik). These set the baseline conditions within which faster dynamics play out.

**Elasticity (cross-cutting, observed in motion):** Civic elasticity — the capacity of associational life to deform under stress without permanent rupture and reconstitute when pressures are relieved — operates across all three temporal layers but can only be observed dynamically, through changes in indicator trajectories over time rather than through point-in-time values. This is the dimension that structural indicators miss.

The Aquifer Model is not merely a metaphor. It structures the data architecture (indicators are classified into layers in the PostgreSQL schema), the scoring pipeline (layer indices are computed independently before aggregation), the visualization system (the dashboard displays stacked temporal layers), and the analytical approach (explorative analysis examines cross-layer interactions and lead-lag relationships).

### 2.3 Resilience as Contested Practice

The original doctoral proposal framed resilience primarily as a property of democratic systems. Collier et al. (2025) challenge this framing by demonstrating that resilience in the 2020s is itself a site of political contestation. State interventions in the name of resilience — from pandemic emergency measures to energy security policy to supply chain reorganization — exceed the neoliberal logic of market self-regulation and individual responsibilization that earlier critical scholarship identified. Resilience is now invoked to justify robust state action, to make legitimacy claims, and to mobilize political demands.

This insight is directly relevant to the CSRE framework. If resilience is politically contested rather than analytically neutral, then measuring civic society's contribution to resilience cannot presuppose a specific political valence. The regime-neutral framing of civic elasticity accommodates this: it asks whether a society can regenerate collective action capacity regardless of the political direction of recovery. Nord et al.'s (2025b) typology of bounce-back trajectories — U-shaped restoration, J-shaped improvement, L-shaped partial recovery — each potentially involves different governance configurations, and the civic elasticity framework is designed to empirically detect which trajectory a given community follows.

---

## 3. Research Objectives

This doctoral research pursues five objectives that build sequentially:

**First,** to develop and validate the Aquifer Model as an analytical framework that captures the multi-temporal nature of governance resilience, demonstrating that temporal stratification of indicators reveals dynamics invisible in single-layer analysis.

**Second,** to operationalize civic elasticity as a measurable complement to structural resilience, constructing the Civic Elasticity Index (CEI) from open German data sources at the Kreis (district) level and testing whether it captures variance in resilience outcomes that the DRC-type structural indicators miss.

**Third,** to conduct explorative data analysis across ~400 German Kreise using the CSRE platform, identifying spatial patterns, temporal dynamics, and cross-layer interactions in resilience and elasticity indicators — generating empirically grounded hypotheses rather than testing pre-specified ones.

**Fourth,** to investigate through comparative case analysis (Germany, Netherlands, Denmark) how different configurations of institutional arrangements, civic capacities, and governance norms produce different resilience trajectories, with particular attention to the mechanisms of civic bounce-back.

**Fifth,** to contribute the CSRE platform as an open-source research infrastructure — a replicable, extensible spatial analysis system built on open data — that enables other researchers to reproduce, extend, and critique the analysis.

---

## 4. Core Research Questions

The investigation centers on three primary research questions that reflect the integrated framework:

**RQ1: How does temporal stratification of governance indicators — separating structural foundations, institutional dynamics, and fast signals — reveal resilience mechanisms that single-layer analysis obscures?**

This question tests the analytical value of the Aquifer Model itself. It asks whether the relationship between layers (e.g., whether surface disruptions percolate into institutional change, whether deep structural conditions buffer or amplify percolation-layer dynamics) differs systematically across Kreise with different resilience outcomes. The explorative data analysis component will examine lead-lag relationships between layers, identify Kreise where surface signals fail to percolate (suggesting buffering mechanisms) versus those where they amplify through layers (suggesting vulnerability cascades), and test whether the Aquifer Model's temporal decomposition explains variance in resilience trajectories that an undifferentiated composite index does not.

**RQ2: Does civic elasticity — measured through associational regeneration capacity, bridging capital, and normative renegotiation capacity — predict variation in bounce-back outcomes at the sub-national level, after controlling for structural resilience capacity?**

This question directly addresses the Croissant and Lott gap. By operationalizing civic elasticity at the Kreis level, the research tests whether the dimensions they identify as insufficient for bounce-back prediction (static civil society indicators) can be complemented by dynamic measures of civic regeneration capacity that do predict bounce-back. The CEI will be tested both as a standalone predictor and in interaction with the structural resilience indicators from the DRI layers.

**RQ3: How do configurations of civic elasticity, institutional structures, and governance norms differ across established European democracies, and what do these differences reveal about the transferability of resilience-enhancing strategies?**

This question extends the Kreis-level German analysis to comparative case study analysis across Germany, the Netherlands, and Denmark. The indicator matrix underlying the CEI is designed with transferability in mind: voter turnout, association density, media pluralism, and residential integration are measurable across all three case countries. The comparative analysis will use the German Kreis-level findings to identify theoretically productive configurations, then investigate through qualitative methods whether the same mechanisms operate in different institutional contexts.

---

## 5. Theoretical Foundations

### 5.1 Resilience: From Capacity to Elasticity

The theoretical architecture builds on three streams. Democratic resilience theory provides the foundational concepts, particularly Croissant and Lott's (2025) differentiation between resilience as performance (maintenance, resistance, bounce-back) and resilience as capacity. Their DRC Index operationalizes capacity via Bayesian factor analysis across V-Dem, survey, and institutional indicators. This research accepts their framework for the capacity dimension but extends it with the elasticity dimension that their analysis identifies as missing.

Resilience theory from socio-ecological systems contributes the concept of adaptive cycles and panarchy — the idea that systems simultaneously operate at multiple temporal scales, with dynamics at each scale interacting through "revolt" (fast disruptions overwhelming slow stabilizers) and "remember" (slow structures constraining fast recovery). The Aquifer Model translates this into a governance context, with the surface-percolation-deep stratification mapping onto the temporal scales of the adaptive cycle.

Critical geographic scholarship (Collier et al., 2025) provides the necessary reflexivity: if resilience is itself politically contested, then any framework for measuring it must be explicit about its normative assumptions. The regime-neutral framing of civic elasticity — which asks whether societies can regenerate collective action capacity without presupposing the political direction of recovery — responds to this demand.

### 5.2 Civic Elasticity: Three Dimensions

Drawing from materials science (where elasticity describes a material's ability to return to shape after deformation, as opposed to plasticity or brittleness), civic elasticity is defined as the capacity of a society's associational life to deform under stress without permanent rupture, and to reconstitute meaningful collective action when external pressures are relieved or overcome.

It differs from civil society robustness (as measured by Croissant and Lott) in three respects. Temporally, robustness is a stock measure; elasticity is a flow measure — how rapidly civic capacity can be regenerated after depletion. Normatively, robustness is measured against democratic benchmarks (CSO freedom, participatory environment); elasticity is regime-neutral. Mechanistically, robustness indicators describe conditions; elasticity focuses on the processes through which societies rebuild collective action capacity.

Three operationalizable dimensions are proposed:

**Associational Regeneration Capacity** captures the ability of civic organizations to reconstitute after disruption. Indicators include: association registration rates (Vereinsregister), CSO birth-death ratios, volunteer engagement rates (Freiwilligensurvey/SOEP), and civic infrastructure density (associations per km², computed via PostGIS spatial join).

**Bridging Capital and Cross-Cutting Ties** captures the quality of inter-group social connections that enable collective action across cleavages. Indicators include: residential segregation indices (Zensus/Mikrozensus dissimilarity index), inter-municipal cooperation scores (BBSR/INKAR), socioeconomic spread of civic engagement (SOEP), and association thematic diversity (Shannon index from Vereinsregister).

**Normative Renegotiation Capacity** captures society's ability to renegotiate governance norms through public deliberation. Indicators include: voter turnout trends (Bundeswahlleiter at Kreis level), local media density (IVW/Landesmedienanstalten), citizen initiative rates (Mehr Demokratie e.V.), Bürgerrat participation, and broadband penetration as infrastructure for digital deliberation (INKAR, already ingested).

### 5.3 Relationship to the Original Framework

The original doctoral proposal posited three dimensions of democratic resilience: institutional adaptability, societal cohesion, and normative robustness. The CSRE framework subsumes and refines these:

| Original Dimension | CSRE Mapping | Key Shift |
|---|---|---|
| Institutional adaptability | Percolation Layer (medium-term institutional dynamics) + Deep Aquifer (structural institutional foundations) | Temporal decomposition: distinguishes fast institutional responses from slow structural constraints |
| Societal cohesion | Civic Elasticity Index (all three CEI dimensions) | Dynamic reframing: from static cohesion stock to dynamic regeneration capacity observable in motion |
| Normative robustness | Normative Renegotiation Capacity (CEI Dimension 3) + Deep Aquifer indicators | Process orientation: from norms as fixed constraints to norms as products of ongoing public contestation |

---

## 6. Methodological Approach

### 6.1 Research Design: Sequential Mixed Methods with Explorative Data Analysis

The research employs a sequential mixed-methods design in which explorative data analysis (EDA) of open governmental datasets generates empirically grounded hypotheses that are then investigated through comparative qualitative analysis. This reverses the conventional sequence (theory → hypothesis → test) in favor of the abductive logic described in the original proposal, but grounds the abduction in systematic quantitative pattern-detection rather than purely interpretive engagement.

The EDA component is not a supplementary illustration of qualitative findings. It is a primary knowledge-generating activity that exploits the unique analytical opportunity created by the combination of fine-grained German open data (Kreis-level, annual, 1995–2023) and the Aquifer Model's temporal stratification. The platform's capacity to overlay structural foundations, institutional dynamics, fast signals, and elasticity indicators across ~400 geographic units over nearly three decades enables pattern detection that no existing study has attempted at this resolution.

### 6.2 Phase 1: Platform Construction and Data Integration (Months 1–8)

The CSRE platform already exists as a working prototype. Phase 1 completes and validates the data infrastructure:

**Existing infrastructure (operational):**
- PostgreSQL/PostGIS database with `dri` schema: regions, indicators, observations, normalized scores, layer indices, resilience index tables
- 8 ingestion clients: Destatis/GENESIS, Eurostat, V-Dem, ACLED, Bundeswahlleiter (federal + state), Regionalstatistik, INKAR (bulk ZIP)
- ~400 Kreis geometries and 16 Bundesland geometries loaded
- Scoring pipeline: min-max normalization → layer indices → weighted overall resilience
- Streamlit dashboard with 7+ pages: overview, Bundesland map, Kreis map, East/West comparison, layer drill-down, election dynamics, V-Dem indices
- Caddy reverse proxy with HTTPS at polres.ubec.network

**Phase 1 extensions:**
- Deploy CSRE schema migration (`004_civic_elasticity.sql`): new tables for elasticity indicators, scores, and composite CEI
- Execute Phase 1 proxy indicators (derive initial CEI proxies from existing INKAR data — unemployment, SGB II, broadband as inverse/direct proxies)
- Execute Phase 2 voter turnout ingestion (Bundeswahlleiter Kreis-level turnout as primary normative renegotiation indicator)
- Implement Phase 3 Vereinsregister integration (association registration data for associational regeneration capacity)
- Activate 3 new dashboard pages: Elasticity Map, Elasticity Trends, Resilience vs. Elasticity Explorer
- Publish platform and replication code on GitHub (ubeccommon/Civic_Elasticity)

**Data validation:** Each data source will be documented with provenance metadata, coverage gaps, and known limitations. Cross-validation between overlapping sources (e.g., INKAR vs. Regionalstatistik unemployment rates) will quantify measurement consistency.

### 6.3 Phase 2: Explorative Data Analysis (Months 6–18)

The EDA phase uses the completed CSRE platform to conduct systematic exploratory investigation across the four analytical layers. The analysis proceeds through five workstreams:

**Workstream A: Spatial pattern analysis.** Choropleth mapping and spatial autocorrelation analysis (Moran's I) of each layer and the CEI across ~400 Kreise, identifying spatial clusters and outliers. Key questions: Do high-elasticity Kreise cluster geographically? Does the East-West divide visible in structural indicators also appear in elasticity measures? Are there Kreise with high structural vulnerability but high civic elasticity (or vice versa)?

**Workstream B: Temporal dynamics.** Time-series analysis of indicator trajectories within and across layers. Key questions: How do surface disruptions (ACLED events, election volatility) propagate through percolation and deep layers? What is the characteristic lag structure? Do some Kreise show buffering patterns (surface disruptions that fail to percolate) while others show cascade patterns (surface disruptions that amplify through layers)?

**Workstream C: Cross-layer interaction.** Correlation and regression analysis testing the relationship between the Aquifer Model's three structural layers and the Elasticity layer. Key question: Does the CEI capture variance in resilience outcomes that the structural DRI does not? This directly tests the Croissant and Lott gap at sub-national resolution.

**Workstream D: Crisis episode analysis.** Before-during-after comparisons of civic elasticity indicators around specific crisis events affecting German Kreise: the 2015–16 migration inflow, the COVID-19 pandemic (2020–21), and the energy price shock (2022–23). Key question: Do Kreise with higher pre-crisis CEI scores show faster recovery in percolation and surface indicators?

**Workstream E: Configurational analysis.** Qualitative Comparative Analysis (QCA) or similar set-theoretic methods to identify configurations of structural conditions and civic elasticity that are jointly sufficient for resilience outcomes. This workstream generates the hypotheses for Phase 3.

### 6.4 Phase 3: Comparative Case Study Analysis (Months 14–30)

The comparative component follows a most-similar-systems logic, selecting Germany, the Netherlands, and Denmark as cases that share basic institutional features (consolidated democracies, federal/decentralized governance traditions, high Human Development Index) but demonstrate varying patterns in civic elasticity indicators.

**Germany** serves as the primary case, with Kreis-level quantitative analysis providing the empirical baseline. The EDA findings from Phase 2 identify specific Kreise or Kreis clusters for in-depth qualitative investigation — selected as theoretically informative outliers or typical cases within identified configurations.

**The Netherlands and Denmark** serve as comparative cases. The indicator matrix underlying the CEI is designed for transferability: voter turnout (national election authorities), association density (national registries), media pluralism (national media authorities), and residential integration (census data) are available across all three countries. For these cases, the analysis proceeds through qualitative methods:

- Systematic analysis of policy documents, legislative debates, and judicial decisions related to crisis governance
- Semi-structured interviews with policymakers, civil servants, civil society leaders, and academic experts
- Discourse analysis of media coverage and public debates surrounding resilience-related reforms
- Process tracing of specific civic regeneration episodes from disruption through reconstitution

### 6.5 Phase 4: Synthesis and Validation (Months 28–36)

The final phase integrates the quantitative EDA findings and qualitative comparative analysis into a synthetic account of how civic elasticity operates across different institutional contexts and temporal scales. The Aquifer Model provides the integrative structure: findings from each layer and their cross-layer interactions are synthesized into a coherent multi-temporal narrative of resilience mechanisms.

Validation includes: sensitivity analysis of the CEI (alternative weightings, indicator substitutions), robustness checks on EDA findings (different normalization methods, temporal windows), member checking of qualitative findings with interview participants, and peer review of platform code and methodology through the open-source repository.

---

## 7. The CSRE Platform as Research Infrastructure

A distinctive contribution of this research is that the analytical platform itself constitutes a scholarly output. The CSRE platform is not a disposable tool built for a single analysis but a replicable, extensible research infrastructure designed for community use.

**Technical architecture:**
- Database: PostgreSQL with PostGIS extension, structured in a `dri` schema with normalized tables for indicators, observations, scores, and spatial geometries
- Ingestion pipeline: Modular Python clients for each data source, orchestrated by `run_all.py` and `csre/run_csre.py`, with fault-tolerant execution and audit logging
- Scoring engine: Configurable normalization (min-max), layer-level composite scoring (equal-weight mean), overall resilience index (configurable layer weights), and CEI computation (configurable dimension weights)
- Visualization: Streamlit dashboard with Plotly charts, Folium choropleth maps, and interactive parameter controls
- GIS integration: PostGIS views designed for direct connection from QGIS, MapServer, and GeoServer
- Deployment: Caddy reverse proxy with automatic HTTPS, live at polres.ubec.network

**Open data principle:** Every data source used in the CSRE platform is freely available from German and European governmental sources. No proprietary datasets, API paywalls (except Regionalstatistik, which requires free registration), or restricted-access repositories are used. This ensures full replicability.

**Extensibility design:** The modular architecture allows other researchers to add new data sources (by implementing the ingestion interface), new indicators (by registering in the `dri.indicators` table), new geographic levels (by adding to `dri.regions` with PostGIS geometries), and new analytical layers (following the elasticity layer pattern). The platform can be extended to cover the Netherlands and Denmark once equivalent data sources are identified.

---

## 8. Research Timeline

The doctoral research spans three years:

**Year One (Months 1–12):** Platform completion, data validation, and initial EDA. Months 1–4: complete CSRE schema migration, Phase 1–3 data ingestion, and dashboard deployment. Months 4–8: data validation, cross-source consistency checks, documentation. Months 8–12: EDA Workstreams A–C (spatial patterns, temporal dynamics, cross-layer interaction). Deliverables: validated CSRE platform, open-source code release, first working paper on Aquifer Model methodology.

**Year Two (Months 13–24):** Advanced EDA and comparative fieldwork. Months 13–16: EDA Workstreams D–E (crisis episodes, configurational analysis). Months 16–20: Netherlands fieldwork — identify equivalent data sources, conduct interviews, process-trace civic regeneration episodes. Months 20–24: Denmark fieldwork — same methodology. Deliverables: second working paper on civic elasticity at Kreis level, conference presentations.

**Year Three (Months 25–36):** Synthesis, writing, and defense. Months 25–30: comparative analysis, framework synthesis, validation. Months 30–34: dissertation writing and iterative revision. Months 34–36: defense preparation, final platform documentation. Deliverables: completed dissertation, platform maintenance documentation, third working paper on comparative civic elasticity.

---

## 9. Expected Outcomes and Significance

### 9.1 Scholarly Contributions

**Conceptual:** The civic elasticity concept offers a theoretically grounded response to Croissant and Lott's call for alternative operationalizations of bounce-back resilience, explaining why structural civil society indicators fail to predict recovery by distinguishing between robustness (static stock) and elasticity (dynamic flow).

**Methodological:** The Aquifer Model introduces temporal stratification as an organizing principle for resilience research, demonstrating that multi-temporal analysis reveals dynamics invisible in single-layer composite indices. The open-source CSRE platform provides a replicable infrastructure for sub-national resilience analysis.

**Empirical:** The Kreis-level analysis provides the first systematic mapping of civic elasticity across ~400 German districts over nearly three decades, generating a spatial and temporal evidence base for resilience research at a resolution no existing study achieves. The comparative extension to the Netherlands and Denmark tests transferability.

### 9.2 Practical Contributions

The CSRE platform generates directly actionable intelligence for policymakers and civil society actors. Kreis-level elasticity scores identify districts with low civic regeneration capacity — information useful for targeted civic infrastructure investment. The temporal analysis identifies early warning patterns: sequences of indicator movements across Aquifer layers that precede significant resilience deterioration or recovery.

### 9.3 Contribution to the Broader Resilience Agenda

By operationalizing civic elasticity as regime-neutral and grounding it in open data, the research bridges the gap between comparative political science (which measures democratic resilience at the national level using expert-coded datasets) and the broader interdisciplinary resilience agenda (which recognizes that democratic, social, economic, and ecological resilience are deeply intertwined). The Aquifer Model's temporal stratification provides a shared analytical vocabulary for conversations across these domains.

---

## 10. Relationship to the Original Proposal

This reframing preserves the original proposal's core intellectual commitments: the integrative ambition (bridging empirical governance studies and normative democratic theory), the comparative case study design (Germany, Netherlands, Denmark with most-similar-systems logic), the abductive analytical strategy (iterative movement between empirical observation and theoretical reflection), and the emphasis on trust and legitimacy as mediating mechanisms.

What changes is the analytical infrastructure. The original proposal described a conventional qualitative-dominant mixed-methods design with quantitative analysis limited to existing governance indicators. The reframed proposal positions explorative data analysis using open governmental data as a co-equal knowledge-generating activity alongside qualitative research. The Aquifer Model provides the structural backbone for this integration, and the CSRE platform makes it technically feasible.

The original proposal's three preliminary dimensions — institutional adaptability, societal cohesion, and normative robustness — are not abandoned but refined. Institutional adaptability is decomposed across temporal layers (percolation and deep). Societal cohesion is reframed as civic elasticity with three operationalizable dimensions. Normative robustness becomes normative renegotiation capacity — shifting from norms as fixed constraints to norms as products of ongoing civic deliberation, consistent with Collier et al.'s insight that resilience itself is politically contested.

---

## References

Collier, S.J., Cox, S., Grove, K., & O'Grady, N. (2025). Revisiting 'resilience': politics and state practices in a new conjuncture. *Geoforum*, 166, 104377.

Croissant, A., & Lott, L. (2025). Democratic resilience in the twenty-first century: Search for an analytical framework and explorative analysis. *Political Studies*, 1–28.

Nord, M., et al. (2025a). V-Dem Democracy Report 2025.

Nord, M., et al. (2025b). Democratic turnaround typology (U-shaped, J-shaped, L-shaped recovery trajectories). In V-Dem working papers.

---

*This proposal is supported by the CSRE platform prototype deployed at polres.ubec.network, with source code at github.com/ubeccommon/Civic_Elasticity.*
