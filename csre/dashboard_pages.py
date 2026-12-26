"""
Dashboard integration for Civic Elasticity pages.

Provides four page renderers for the main dashboard.py:
  1. Elasticity Map — CEI choropleth with Bundesland summary & East/West
  2. Elasticity Trends — time-series per Kreis or Land
  3. Resilience vs Elasticity — DRI × CEI scatterplot + correlation matrix
  4. Elasticity Indicators — individual indicator maps & distributions
"""
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px


# ═══════════════════════════════════════════════════════════════
# DATA LOADERS (prefixed _run_query for st.cache_data hashing)
# ═══════════════════════════════════════════════════════════════

@st.cache_data(ttl=300)
def load_cei_latest(_run_query):
    """Latest CEI scores per Kreis."""
    return _run_query("""
        SELECT
            r.ags_code, r.name AS kreis_name,
            r.level,
            p.name AS bundesland,
            LEFT(r.ags_code, 2) AS land_ags,
            EXTRACT(YEAR FROM cei.observed_date)::int AS year,
            cei.cei_score, cei.assoc_regen_score,
            cei.bridging_capital_score, cei.norm_renego_score,
            cei.n_indicators
        FROM dri.civic_elasticity_index cei
        JOIN dri.regions r ON r.id = cei.region_id
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        WHERE r.level = 'kreis'
          AND cei.observed_date = (
            SELECT MAX(c2.observed_date)
            FROM dri.civic_elasticity_index c2
            JOIN dri.regions r2 ON r2.id = c2.region_id
            WHERE r2.level = 'kreis'
        )
        ORDER BY cei.cei_score DESC
    """)


# Indicators with one value per Land, copied to every Kreis; the same list as the view
# dri.v_cei_kreis_only_3035 behind the public WMS  (apply_civic_pages: elasticitymap)
CEI_LAND_LEVEL = ("ce_volunteer_rate", "ce_citizen_initiatives", "ce_initiative_success_rate",
                  "ce_local_media_density")   # apply_civic1: turnout per Kreis
CEI_LAND_CREDITS = {
    "ce_volunteer_rate": "Deutscher Freiwilligensurvey (BMFSFJ / DZA)",
    "ce_citizen_initiatives": "Bürgerbegehrensbericht (Mehr Demokratie e.V.)",
    "ce_initiative_success_rate": "Bürgerbegehrensbericht (Mehr Demokratie e.V.)",
    "ce_local_media_density": "local media: rough Land-level estimate (BDZV / Landesmedienanstalten)",
}
CEI_CREDIT_BWL = "Die Bundeswahlleiterin, Wiesbaden (dl-de/by-2-0)"
CEI_CREDIT_INKAR = "INKAR – Indikatoren und Karten zur Raum- und Stadtentwicklung, BBSR Bonn, 2025"
CEI_CREDIT_VEREIN = ("German register of associations, data from OpenCorporates via OffeneRegister.de "
                     "(Open Knowledge Foundation Deutschland), 2019")
CEI_CREDIT_BKG = "Boundaries: © GeoBasis-DE / BKG (2026), dl-de/by-2-0"
CEI_WMS = "https://mapservice.ubec.network/wms/?map=dri&SERVICE=WMS&REQUEST=GetCapabilities"
DIMENSION_TEXT = {
    "assoc_regen": ("🌱", "Associational Regeneration", "capacity to reconstitute civic organisations"),
    "bridging_capital": ("🌉", "Bridging Capital", "cross-cutting ties across social divides"),
    "norm_renego": ("📜", "Normative Renegotiation", "public deliberation and democratic participation"),
}


@st.cache_data(ttl=300)
def load_cei_kreis_only(_run_query):
    """CEI per Kreis from the Kreis-level indicators only (the view behind the public WMS)."""
    return _run_query("""
        SELECT ags_code, kreis_name, 'kreis' AS level, bundesland,
               LEFT(ags_code, 2) AS land_ags,
               EXTRACT(YEAR FROM observed_date)::int AS year,
               cei_score::float8 AS cei_score, assoc_regen_score::float8 AS assoc_regen_score,
               bridging_capital_score::float8 AS bridging_capital_score,
               norm_renego_score::float8 AS norm_renego_score, n_indicators
          FROM dri.v_cei_kreis_only_3035
         ORDER BY cei_score DESC
    """)


@st.cache_data(ttl=300)
def load_cei_composition(_run_query):
    """Elasticity indicators with Kreis observations, per dimension, with the latest data year."""
    return _run_query("""
        SELECT edm.dimension, i.indicator_key, i.name,
               COUNT(DISTINCT o.region_id) AS n_kreise,
               MAX(EXTRACT(YEAR FROM o.observed_date))::int AS latest
          FROM dri.indicators i
          JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
          JOIN dri.observations o ON o.indicator_id = i.id
          JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
         WHERE i.layer = 'elasticity'
         GROUP BY 1, 2, 3
         ORDER BY 1, 2
    """)


def _cei_dimension_box(comp, full):
    """The indicators of each dimension, marked per Kreis or per Land."""
    if comp is None or comp.empty:
        return
    parts = []
    for dim, (icon, name, what) in DIMENSION_TEXT.items():
        d = comp[comp["dimension"] == dim]
        if not full:
            d = d[~d["indicator_key"].isin(CEI_LAND_LEVEL)]
        items = [f"- {r['name'] or r['indicator_key']} "
                 f"({'per Land' if r['indicator_key'] in CEI_LAND_LEVEL else 'per Kreis'}, {r['latest']})"
                 for _, r in d.iterrows()]
        parts.append(f"{icon} **{name}**: {what}\n" + "\n".join(items))
    st.caption("\n\n".join(parts))


def _cei_credit(comp, full):
    keys = set(comp["indicator_key"]) if comp is not None and not comp.empty else set()
    srcs = [CEI_CREDIT_INKAR]
    if "ce_voter_turnout_btw" in keys:
        srcs.append(CEI_CREDIT_BWL)
    if any(k.startswith("ce_verein") for k in keys):
        srcs.append(CEI_CREDIT_VEREIN)
    if full:
        for k in CEI_LAND_LEVEL:
            c = CEI_LAND_CREDITS[k]
            if k in keys and c not in srcs:
                srcs.append(c)
    return "Data: " + "; ".join(srcs) + ". CEI: own calculation. " + CEI_CREDIT_BKG + "."


@st.cache_data(ttl=300)
def load_cei_timeseries(_run_query):
    """CEI time series for all regions."""
    return _run_query("""
        SELECT
            r.ags_code, r.name AS kreis_name,
            r.level,
            p.name AS bundesland,
            EXTRACT(YEAR FROM cei.observed_date)::int AS year,
            cei.cei_score, cei.assoc_regen_score,
            cei.bridging_capital_score, cei.norm_renego_score
        FROM dri.civic_elasticity_index cei
        JOIN dri.regions r ON r.id = cei.region_id
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        ORDER BY r.name, cei.observed_date
    """)


@st.cache_data(ttl=300)
def _load_resilience_vs_elasticity_data(_run_query):
    """Combined DRI and CEI for correlation analysis."""
    return _run_query("""
        SELECT
            r.ags_code,
            r.name AS kreis_name,
            p.name AS bundesland,
            LEFT(r.ags_code, 2) AS land_ags,
            cei.cei_score,
            cei.assoc_regen_score,
            cei.bridging_capital_score,
            cei.norm_renego_score,
            ri.overall_score AS dri_score,
            ri.surface_score,
            ri.percolation_score,
            ri.deep_score
        FROM dri.regions r
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        LEFT JOIN LATERAL (
            SELECT * FROM dri.civic_elasticity_index c2
            WHERE c2.region_id = r.id
            ORDER BY c2.observed_date DESC LIMIT 1
        ) cei ON true
        LEFT JOIN LATERAL (
            SELECT * FROM dri.resilience_index r2
            WHERE r2.region_id = r.id
            ORDER BY r2.observed_date DESC LIMIT 1
        ) ri ON true
        WHERE r.level = 'kreis'
          AND cei.cei_score IS NOT NULL
    """)


@st.cache_data(ttl=300)
def load_elasticity_indicators(_run_query):
    """List all elasticity-layer indicators with observation counts."""
    return _run_query("""
        SELECT
            i.indicator_key, i.name, i.direction,
            COALESCE(edm.dimension, 'unmapped') AS dimension,
            COUNT(o.id) AS n_obs,
            COUNT(DISTINCT r.ags_code) AS n_kreise,
            MIN(o.observed_date) AS earliest,
            MAX(o.observed_date) AS latest,
            ds.source_key AS source
        FROM dri.indicators i
        LEFT JOIN dri.elasticity_dimension_map edm
            ON edm.indicator_key = i.indicator_key
        LEFT JOIN dri.observations o ON o.indicator_id = i.id
        LEFT JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
        LEFT JOIN dri.data_sources ds ON ds.id = i.source_id
        WHERE i.layer = 'elasticity'
        GROUP BY i.indicator_key, i.name, i.direction,
                 edm.dimension, ds.source_key
        ORDER BY edm.dimension, i.indicator_key
    """)


@st.cache_data(ttl=300)
def load_indicator_kreis_data(_run_query, indicator_key: str):
    """Load latest values for a specific elasticity indicator across Kreise."""
    return _run_query("""
        SELECT DISTINCT ON (r.ags_code)
            r.ags_code,
            r.name AS region_name,
            p.name AS bundesland,
            LEFT(r.ags_code, 2) AS land_ags,
            o.value AS raw_value,
            ns.score AS normalized_score,
            EXTRACT(YEAR FROM o.observed_date)::int AS year
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        JOIN dri.regions r ON r.id = o.region_id
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
        WHERE r.level = 'kreis'
          AND i.indicator_key = %(key)s
        ORDER BY r.ags_code, o.observed_date DESC
    """, {"key": indicator_key})


# ── East/West classification ──────────────────────────────────
EAST_LAENDER = {"11", "12", "13", "14", "15", "16"}  # incl. Berlin

def classify_east_west(land_ags: str) -> str:
    return "East" if land_ags in EAST_LAENDER else "West"


DIMENSION_SHORT = {
    "assoc_regen":      "Assoc. Regen.",
    "bridging_capital":  "Bridging Cap.",
    "norm_renego":       "Norm. Renego.",
}
DIMENSION_COLORS = {
    "assoc_regen":      "#27AE60",
    "bridging_capital":  "#E67E22",
    "norm_renego":       "#2980B9",
}


# ═══════════════════════════════════════════════════════════════
# PAGE 1: ELASTICITY MAP
# ═══════════════════════════════════════════════════════════════

def render_elasticity_map(run_query, make_choropleth_fn, load_kreis_geojson_fn):
    """CEI choropleth + distribution + Bundesland averages + East/West."""
    st.markdown("# 📊 Civic Elasticity Map")
    # apply_civic_pages: elasticitymap - Kreis-only (default, as on the WMS) or full CEI
    # apply_civic_pages: elasticity land count - Land-level indicators counted from the data
    try:
        comp = load_cei_composition(run_query)
    except Exception:
        comp = pd.DataFrame()
    n_land = (int(comp.loc[comp["indicator_key"].isin(CEI_LAND_LEVEL), "indicator_key"].nunique())
              if not comp.empty else len(CEI_LAND_LEVEL))
    VERSIONS = {"Kreis-level indicators only": False,
                f"All indicators, incl. {n_land} Land-level values": True}
    version_label = st.radio(
        "Version", list(VERSIONS), index=0, horizontal=True,
        help="The Kreis-level version is the one published on the WMS and the portfolio. "
             f"The full version adds {n_land} indicators that have one value per Land.")
    full = VERSIONS[version_label]
    try:
        df = load_cei_latest(run_query) if full else load_cei_kreis_only(run_query)
    except Exception:
        df = pd.DataFrame()
    if df.empty:
        st.warning("No data available.")
        return
    n_kreise = int(df["ags_code"].nunique())
    year = int(df["year"].max())
    st.markdown(
        f"The **Civic Elasticity Index (CEI)** for the {n_kreise} German districts (Kreise): "
        "the mean of three dimensions, each the mean of rank-scored indicators (0–1). "
        "Higher means greater capacity for civic regeneration."
    )

    METRIC_OPTIONS = {
        "Civic Elasticity Index (CEI)":  "cei_score",
        "Associational Regeneration":    "assoc_regen_score",
        "Bridging Capital":              "bridging_capital_score",
        "Normative Renegotiation":       "norm_renego_score",
    }

    col_ctrl, col_map = st.columns([1, 3])

    with col_ctrl:
        metric_label = st.selectbox("Metric", list(METRIC_OPTIONS.keys()))
        metric_col = METRIC_OPTIONS[metric_label]
        st.markdown("---")
        st.markdown("**CEI dimensions and indicators**")
        _cei_dimension_box(comp, full)

    with col_map:
        kreis_geojson = load_kreis_geojson_fn()

        if kreis_geojson is not None:
            df_kreise = df[df["level"] == "kreis"] if "level" in df.columns else df
            df_plot = df_kreise.rename(columns={
                metric_col: "raw_value",
                "kreis_name": "region_name",
            })
            fig = make_choropleth_fn(
                kreis_geojson, df_plot, "raw_value",
                f"{metric_label} — {'all indicators' if full else 'Kreis-level'}, data to {year}",
                colorscale="YlGnBu",
                reverse_scale=False,
                value_label=metric_label,
            )
            st.plotly_chart(fig, use_container_width=True)
            st.caption(_cei_credit(comp, full))
            st.caption("Hanau is shown within the Main-Kinzig-Kreis (INKAR boundary).")
            st.caption("The Kreis-level CEI is also published as an OGC Web Map Service: "
                       f"[WMS capabilities]({CEI_WMS})")
        else:
            st.warning("No data available.")

    # ── Distribution stats ────────────────────────────────────
    if df.empty or metric_col not in df.columns:
        return
    vals = df[metric_col].dropna()
    if vals.empty:
        return

    st.subheader("Distribution")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Min",    f"{vals.min():.3f}")
    c2.metric("Q25",    f"{vals.quantile(.25):.3f}")
    c3.metric("Median", f"{vals.median():.3f}")
    c4.metric("Q75",    f"{vals.quantile(.75):.3f}")
    c5.metric("Max",    f"{vals.max():.3f}")

    fig_hist = px.histogram(
        df, x=metric_col, nbins=40,
        labels={metric_col: metric_label},
        template="plotly_white", height=250,
        color_discrete_sequence=["#2980B9"],
    )
    fig_hist.update_layout(margin=dict(l=0, r=0, t=30, b=0), yaxis_title="Kreise")
    st.plotly_chart(fig_hist, use_container_width=True)

    # Top / Bottom
    col_top, col_bot = st.columns(2)
    with col_top:
        st.markdown("**Top 10**")
        top = df.nlargest(10, metric_col)[
            ["ags_code", "kreis_name", "bundesland", metric_col]].copy()
        top.columns = ["AGS", "Kreis", "Land", metric_label]
        st.dataframe(top, use_container_width=True, hide_index=True)
    with col_bot:
        st.markdown("**Bottom 10**")
        bot = df.nsmallest(10, metric_col)[
            ["ags_code", "kreis_name", "bundesland", metric_col]].copy()
        bot.columns = ["AGS", "Kreis", "Land", metric_label]
        st.dataframe(bot, use_container_width=True, hide_index=True)

    # ── Bundesland averages ───────────────────────────────────
    if "bundesland" in df.columns:
        st.divider()
        st.subheader("Bundesland Averages")
        land_avg = (
            df.groupby("bundesland")[metric_col]
            .mean()
            .sort_values(ascending=True)
            .reset_index()
        )
        fig_land = go.Figure(go.Bar(
            y=land_avg["bundesland"],
            x=land_avg[metric_col],
            orientation="h",
            marker_color="#2980B9",
            text=land_avg[metric_col].round(3),
            textposition="outside",
        ))
        fig_land.update_layout(
            title=f"Mean of the Kreise per Land (unweighted) — {metric_label}",
            xaxis_title=metric_label,
            template="plotly_white",
            height=max(400, len(land_avg) * 28),
            margin=dict(l=180),
        )
        st.plotly_chart(fig_land, use_container_width=True)
        if full:
            st.caption(f"In this version {n_land} indicators have the same value for every Kreis of a Land, "
                       "so part of the differences between Länder comes from those Land values.")

    # ── East vs West ──────────────────────────────────────────
    if "land_ags" in df.columns:
        st.divider()
        st.subheader("East vs West")
        df_ew = df.copy()
        df_ew["region_group"] = df_ew["land_ags"].apply(classify_east_west)

        ew_stats = df_ew.groupby("region_group")[metric_col].agg(
            ["mean", "median", "count"]).round(3)
        cw, ce = st.columns(2)
        if "West" in ew_stats.index:
            cw.metric(f"West (n={int(ew_stats.loc['West','count'])})",
                      f"{ew_stats.loc['West','mean']:.3f}")
        if "East" in ew_stats.index:
            east_v = ew_stats.loc["East", "mean"]
            west_v = ew_stats.loc["West", "mean"] if "West" in ew_stats.index else east_v
            ce.metric(f"East (n={int(ew_stats.loc['East','count'])})",
                      f"{east_v:.3f}", delta=f"{east_v - west_v:+.3f}")

        fig_ew = px.box(
            df_ew, x="region_group", y=metric_col,
            color="region_group",
            color_discrete_map={"West": "#3D85C6", "East": "#E07A5F"},
            labels={metric_col: metric_label, "region_group": ""},
            template="plotly_white", height=350,
        )
        fig_ew.update_layout(showlegend=False)
        st.plotly_chart(fig_ew, use_container_width=True)
        st.caption("Means of the Kreise, unweighted (each Kreis counts once). Berlin is counted as East.")


# ═══════════════════════════════════════════════════════════════
# PAGE 2: ELASTICITY TRENDS
# ═══════════════════════════════════════════════════════════════

# ── Elasticity Trends (apply_civic_pages: elasticitytrends) ──────────────
# The CEI's INKAR-based indicators carry the INKAR values unchanged; titles and units
# come from the INKAR source indicator.
CE_SOURCE = {"ce_unemployment_inv": "inkar_unemployment", "ce_gdp_capacity": "inkar_gdp_per_capita",
             "ce_pop_density": "inkar_population_density", "ce_sgb2_inv": "inkar_sgb2_rate",
             "ce_child_poverty_inv": "inkar_child_poverty", "ce_net_migration": "inkar_migration_balance",
             "ce_broadband": "inkar_broadband", "ce_physician_density": "inkar_physician_density"}
TREND_COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd"]


@st.cache_data(ttl=300)
def load_cei_years(_run_query):
    """Years of the yearly CEI (apply_civic_pages: ceiyearly); the CEI table has one date."""
    return _run_query("""
        SELECT year, COUNT(*) AS n FROM dri.cei_kreis_yearly GROUP BY 1 ORDER BY 1
    """)


@st.cache_data(ttl=300)
def load_cei_yearly_kreis(_run_query, ags):
    return _run_query("""
        SELECT r.ags_code AS unit_id, y.year, y.cei_score AS value
          FROM dri.cei_kreis_yearly y JOIN dri.regions r ON r.id = y.region_id
         WHERE r.ags_code = ANY(%(ags)s) ORDER BY 1, 2
    """, {"ags": list(ags)})


@st.cache_data(ttl=300)
def load_cei_yearly_land(_run_query, lands):
    """Unweighted mean of the yearly CEI of the Kreise of each Land."""
    return _run_query("""
        SELECT l.name AS unit_id, y.year, AVG(y.cei_score) AS value
          FROM dri.cei_kreis_yearly y
          JOIN dri.regions r ON r.id = y.region_id
          JOIN dri.regions l ON l.ags_code = LEFT(r.ags_code, 2) AND l.level = 'land'
         WHERE l.name = ANY(%(lands)s) GROUP BY 1, 2 ORDER BY 1, 2
    """, {"lands": list(lands)})


@st.cache_data(ttl=300)
def load_trend_indicators(_run_query):
    """CEI indicators with Kreis data: dimension, direction, years, name of the source indicator."""
    return _run_query("""
        SELECT edm.dimension, i.indicator_key, i.name, i.direction,
               src.name AS source_name,
               COUNT(DISTINCT EXTRACT(YEAR FROM o.observed_date))::int AS n_years,
               MIN(EXTRACT(YEAR FROM o.observed_date))::int AS y0,
               MAX(EXTRACT(YEAR FROM o.observed_date))::int AS y1
          FROM dri.indicators i
          JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
          JOIN dri.observations o ON o.indicator_id = i.id
          JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
          LEFT JOIN dri.indicators src ON src.indicator_key = CASE i.indicator_key
               WHEN 'ce_unemployment_inv' THEN 'inkar_unemployment'
               WHEN 'ce_gdp_capacity' THEN 'inkar_gdp_per_capita'
               WHEN 'ce_pop_density' THEN 'inkar_population_density'
               WHEN 'ce_sgb2_inv' THEN 'inkar_sgb2_rate'
               WHEN 'ce_child_poverty_inv' THEN 'inkar_child_poverty'
               WHEN 'ce_net_migration' THEN 'inkar_migration_balance'
               WHEN 'ce_broadband' THEN 'inkar_broadband'
               WHEN 'ce_physician_density' THEN 'inkar_physician_density' END
         WHERE i.layer = 'elasticity'
         GROUP BY 1, 2, 3, 4, 5
         ORDER BY 1, 2
    """)


@st.cache_data(ttl=300)
def load_kreis_list(_run_query):
    return _run_query("""
        SELECT r.ags_code, r.name, l.name AS land
          FROM dri.regions r
          LEFT JOIN dri.regions l ON l.ags_code = LEFT(r.ags_code, 2) AND l.level = 'land'
         WHERE r.level = 'kreis'
         ORDER BY r.name, r.ags_code
    """)


@st.cache_data(ttl=300)
def load_trend_kreis(_run_query, keys, ags):
    """Measured values per Kreis and year."""
    return _run_query("""
        SELECT i.indicator_key, r.ags_code AS unit_id,
               EXTRACT(YEAR FROM o.observed_date)::int AS year, AVG(o.value) AS value
          FROM dri.observations o
          JOIN dri.indicators i ON i.id = o.indicator_id
          JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
         WHERE i.indicator_key = ANY(%(keys)s) AND r.ags_code = ANY(%(ags)s)
         GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
    """, {"keys": list(keys), "ags": list(ags)})


@st.cache_data(ttl=300)
def load_trend_land(_run_query, keys, lands):
    """Unweighted mean of the Kreise of each Land, per year."""
    return _run_query("""
        SELECT i.indicator_key, l.name AS unit_id,
               EXTRACT(YEAR FROM o.observed_date)::int AS year, AVG(o.value) AS value
          FROM dri.observations o
          JOIN dri.indicators i ON i.id = o.indicator_id
          JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
          JOIN dri.regions l ON l.ags_code = LEFT(r.ags_code, 2) AND l.level = 'land'
         WHERE i.indicator_key = ANY(%(keys)s) AND l.name = ANY(%(lands)s)
         GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
    """, {"keys": list(keys), "lands": list(lands)})


def render_elasticity_trends(run_query):
    """Trends of the CEI's Kreis-level indicators; the CEI itself once it has several years."""
    from plotly.subplots import make_subplots

    st.markdown("# 📈 Elasticity Trends")
    try:
        ind = load_trend_indicators(run_query)
        kreise = load_kreis_list(run_query)
    except Exception:
        st.warning("No data available.")
        return
    try:
        years = load_cei_years(run_query)
    except Exception:
        years = pd.DataFrame()
    cei_years = [int(y) for y in years["year"]] if not years.empty else []
    if len(cei_years) >= 2:
        st.markdown(f"How the yearly Civic Elasticity Index (CEI, {cei_years[0]}–{cei_years[-1]}) and its "
                    "Kreis-level indicators changed over time.")
    else:
        st.markdown("The Civic Elasticity Index (CEI) is computed for one date so far. This page shows how "
                    "its Kreis-level indicators changed over time.")
    if ind.empty or kreise.empty:
        st.warning("No data available.")
        return
    if len(cei_years) >= 2:
        st.info("**The yearly CEI does not measure a trend.** It is built from ranks, which show that a Kreis moved but "
                "not by how much, and it counts GDP per capita in current prices, so inflation alone raises it. Do not "
                "read its slope as a change in civic elasticity. It will be replaced by values on a fixed scale. The "
                "indicator panels show measured values.")
    ind = ind[~ind["indicator_key"].isin(CEI_LAND_LEVEL) & (ind["n_years"] >= 2)]
    dim_names = {k: v[1] for k, v in DIMENSION_TEXT.items()}
    dims = [d for d in dim_names if d in set(ind["dimension"])]
    if not dims:
        st.warning("No data available.")
        return

    col1, col2 = st.columns(2)
    with col1:
        view_mode = st.radio("View", ["Kreise", "Land averages"], horizontal=True)
    with col2:
        dim = st.selectbox("Dimension", dims, format_func=lambda d: dim_names[d])
    sel = ind[ind["dimension"] == dim].reset_index(drop=True)
    keys = tuple(sel["indicator_key"])

    if view_mode == "Kreise":
        twins = kreise.duplicated(["name", "land"], keep=False)    # e.g. city and Landkreis Osnabrück
        labels = {a: (f"{n} ({l}, {a})" if t else f"{n} ({l})") if l else n
                  for a, n, l, t in zip(kreise["ags_code"], kreise["name"], kreise["land"], twins)}
        pick = st.multiselect("Kreise (up to 5)", list(labels), max_selections=5,
                              default=list(labels)[:1], format_func=lambda a: labels.get(a, a))
        if not pick:
            st.info("Select at least one Kreis.")
            return
        data = load_trend_kreis(run_query, keys, tuple(pick))
        names = labels
    else:
        lands = sorted(kreise["land"].dropna().unique())
        pick = st.multiselect("Länder (up to 5)", lands, max_selections=5, default=lands[:3])
        if not pick:
            st.info("Select at least one Land.")
            return
        data = load_trend_land(run_query, keys, tuple(pick))
        names = {l: l for l in pick}

    panels = [(r["indicator_key"],
               (r["source_name"] or r["name"] or r["indicator_key"])
               + (" — lower is better for the CEI" if r["direction"] == "negative" else ""))
              for _, r in sel.iterrows()]
    if len(cei_years) >= 2:      # yearly CEI (apply_civic_pages: ceiyearly)
        cei = (load_cei_yearly_kreis(run_query, tuple(pick)) if view_mode == "Kreise"
               else load_cei_yearly_land(run_query, tuple(pick)))
        cei = cei.assign(indicator_key="__cei__")[["indicator_key", "unit_id", "year", "value"]]
        data = pd.concat([cei, data], ignore_index=True)
        panels.insert(0, ("__cei__", f"Yearly CEI from the 8 INKAR indicators, "
                                     f"{cei_years[0]}–{cei_years[-1]} (0–1)"))

    fig = make_subplots(rows=len(panels), cols=1, subplot_titles=[t for _, t in panels],
                        vertical_spacing=min(0.12, 0.6 / max(len(panels) - 1, 1)))
    for i, (key, _) in enumerate(panels, start=1):
        d = data[data["indicator_key"] == key]
        for j, u in enumerate(pick):
            du = d[d["unit_id"] == u].sort_values("year")
            fig.add_trace(go.Scatter(
                x=du["year"], y=du["value"], mode="lines+markers", name=names.get(u, u),
                legendgroup=u, showlegend=(i == 1),
                line=dict(color=TREND_COLORS[j % len(TREND_COLORS)], width=2), marker=dict(size=4),
                hovertemplate="%{x}: %{y:.2f}<extra>" + str(names.get(u, u)) + "</extra>"),
                row=i, col=1)
    fig.update_xaxes(tickformat="d")
    fig.update_layout(height=240 * len(panels) + 90, template="plotly_white",
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
                      margin=dict(t=90, b=30))
    st.plotly_chart(fig, use_container_width=True)
    if len(cei_years) >= 2:
        st.caption("Yearly CEI: each of the 8 INKAR indicators ranked over all Kreis-years together, "
                   "latest value within 4 years, mean of the three dimensions. The ranks show that a Kreis moved "
                   "among all Kreis-years, not by how much. It differs from the CEI on the Elasticity "
                   "Map, which uses the latest data, ranks within one date and includes the association register. "
                   "Indicators that change in nearly all Kreise at the same time move the yearly CEI of all "
                   "Kreise together; the panels below show each indicator's own trend.")  # apply_civic_pages: trend caption
    st.caption("Indicator panels: measured values as published, not 0–1 scores. "
               "Where lower is better for the CEI, a fall raises the index.")
    if view_mode != "Kreise":
        st.caption("Land averages: unweighted mean of the Kreise of each Land (each Kreis counts once).")
    st.caption(f"Data: {CEI_CREDIT_INKAR}; Bundestag turnout: {CEI_CREDIT_BWL}"
               + (f"; {CEI_CREDIT_VEREIN}" if any(k.startswith("ce_verein") for k in keys) else "")
               + ". Indicators with a single year (association register 2019) and the Land-level "
                 "indicators are not shown.")


# ═══════════════════════════════════════════════════════════════
# PAGE 3: RESILIENCE VS ELASTICITY
# ═══════════════════════════════════════════════════════════════

def render_resilience_vs_elasticity(run_query):
    """DRI × CEI scatter + OLS regression + full correlation matrix."""
    st.markdown("# 🔬 Resilience vs. Elasticity Explorer")
    st.markdown(
        "Explore the relationship between **structural resilience** (DRI) "
        "and **civic elasticity** (CEI). The theoretical proposition is that "
        "these represent distinct causal pathways — robustness prevents "
        "degradation, while elasticity enables recovery."
    )

    df = _load_resilience_vs_elasticity_data(run_query)
    if df.empty:
        st.warning("No combined data. Run both DRI and CSRE pipelines first.")
        return

    VARS = {
        "CEI (composite)":            "cei_score",
        "Associational Regeneration": "assoc_regen_score",
        "Bridging Capital":           "bridging_capital_score",
        "Normative Renegotiation":    "norm_renego_score",
        "DRI (overall)":              "dri_score",
        "DRI Surface":                "surface_score",
        "DRI Percolation":            "percolation_score",
        "DRI Deep":                   "deep_score",
    }
    available_vars = {k: v for k, v in VARS.items()
                      if v in df.columns and df[v].notna().any()}
    if len(available_vars) < 2:
        st.warning("Not enough variables with data for correlation analysis.")
        return

    col1, col2, col3 = st.columns(3)
    with col1:
        x_label = st.selectbox("X axis", list(available_vars.keys()),
                                index=min(4, len(available_vars)-1))
    with col2:
        y_label = st.selectbox("Y axis", list(available_vars.keys()), index=0)
    with col3:
        color_by = st.selectbox("Color by",
                                ["Bundesland", "East/West", "CEI", "None"])

    x_col = available_vars[x_label]
    y_col = available_vars[y_label]
    plot_df = df.dropna(subset=[x_col, y_col]).copy()
    if plot_df.empty:
        st.info("Not enough data to plot.")
        return

    # Color
    if color_by == "East/West" and "land_ags" in plot_df.columns:
        plot_df["_color"] = plot_df["land_ags"].apply(classify_east_west)
        color_col, color_map = "_color", {"West": "#3D85C6", "East": "#E07A5F"}
    elif color_by == "Bundesland":
        color_col, color_map = "bundesland", None
    elif color_by == "CEI" and "cei_score" in plot_df.columns:
        color_col, color_map = "cei_score", None
    else:
        color_col, color_map = None, None

    fig = px.scatter(
        plot_df, x=x_col, y=y_col,
        color=color_col, color_discrete_map=color_map,
        hover_name="kreis_name",
        hover_data={"bundesland": True, "ags_code": True},
        labels={x_col: x_label, y_col: y_label},
        template="plotly_white", height=550, opacity=0.7,
    )

    # OLS regression
    try:
        from scipy import stats as sp_stats
        import numpy as np
        x_vals = plot_df[x_col].values
        y_vals = plot_df[y_col].values
        slope, intercept, r_value, p_value, _ = sp_stats.linregress(x_vals, y_vals)
        x_line = np.linspace(x_vals.min(), x_vals.max(), 100)
        fig.add_trace(go.Scatter(
            x=x_line, y=slope * x_line + intercept,
            mode="lines",
            name=f"OLS: R²={r_value**2:.3f}, p={p_value:.2e}",
            line=dict(color="red", dash="dash", width=2),
        ))
        fig.update_layout(legend=dict(orientation="h", yanchor="bottom", y=-0.2))
        st.plotly_chart(fig, use_container_width=True)

        sc1, sc2, sc3, sc4 = st.columns(4)
        sc1.metric("Pearson r", f"{r_value:.4f}")
        sc2.metric("R²", f"{r_value**2:.4f}")
        sc3.metric("p-value", f"{p_value:.2e}" if p_value < 0.001
                    else f"{p_value:.4f}")
        sc4.metric("n", f"{len(plot_df)}")

        if abs(r_value) < 0.3:
            st.success(
                "**Weak correlation** — supports the proposition that resilience "
                "and elasticity capture distinct aspects of civic capacity.")
        elif abs(r_value) < 0.7:
            st.info(
                "**Moderate correlation** — partial overlap. "
                "Investigate which dimensions drive this.")
        else:
            st.warning(
                "**Strong correlation** — possible construct overlap. "
                "Check whether one dimension dominates.")
    except ImportError:
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Install scipy for regression: `pip install scipy`")

    # ── Full correlation matrix ───────────────────────────────
    st.divider()
    st.subheader("Correlation Matrix")
    corr_cols = ["cei_score", "assoc_regen_score", "bridging_capital_score",
                 "norm_renego_score", "dri_score", "surface_score",
                 "percolation_score", "deep_score"]
    corr_labels = ["CEI", "Assoc.Regen.", "Bridg.Cap.", "Norm.Renego.",
                   "DRI", "Surface", "Percolation", "Deep"]

    available = [c for c in corr_cols if c in df.columns and df[c].notna().any()]
    avail_labels = [corr_labels[corr_cols.index(c)] for c in available]

    if len(available) >= 2:
        corr_matrix = df[available].corr()
        corr_matrix.columns = avail_labels
        corr_matrix.index = avail_labels
        fig_corr = px.imshow(
            corr_matrix, text_auto=".2f",
            color_continuous_scale="RdBu_r",
            zmin=-1, zmax=1, height=400,
        )
        fig_corr.update_layout(template="plotly_white")
        st.plotly_chart(fig_corr, use_container_width=True)


# ═══════════════════════════════════════════════════════════════
# PAGE 4: ELASTICITY INDICATORS (new)
# ═══════════════════════════════════════════════════════════════

def render_elasticity_indicators(run_query, make_choropleth_fn,
                                  load_kreis_geojson_fn):
    """Individual indicator drill-down: map + distribution + rankings."""
    st.markdown("# 🔎 Elasticity Indicator Explorer")
    st.markdown(
        "Drill into individual elasticity indicators. "
        "See spatial distribution, Bundesland variation, and data quality."
    )

    df_ind = load_elasticity_indicators(run_query)
    if df_ind.empty:
        st.warning("No elasticity indicators registered. Run the CSRE pipeline.")
        return

    # ── Picker ────────────────────────────────────────────────
    df_ind["label"] = (
        df_ind["dimension"].map(DIMENSION_SHORT).fillna("?") + " ▸ " +
        df_ind["indicator_key"] + "  (" + df_ind["n_kreise"].astype(str) + " Kreise)"
    )
    selected_label = st.selectbox("Select indicator", df_ind["label"].tolist())
    sel = df_ind[df_ind["label"] == selected_label].iloc[0]
    indicator_key = sel["indicator_key"]

    # Info bar
    ic1, ic2, ic3, ic4, ic5 = st.columns(5)
    ic1.metric("Key", indicator_key)
    ic2.metric("Dimension", DIMENSION_SHORT.get(sel["dimension"], sel["dimension"]))
    ic3.metric("Direction", sel["direction"])
    ic4.metric("Kreise", f"{sel['n_kreise']}")
    ic5.metric("Source", sel["source"] or "—")
    st.caption(
        f"**{sel['name']}** — "
        f"Observations: {sel['n_obs']:,} | "
        f"Period: {str(sel['earliest'])[:10]} – {str(sel['latest'])[:10]}"
    )

    # ── Load Kreis data ───────────────────────────────────────
    df_data = load_indicator_kreis_data(run_query, indicator_key)
    if df_data.empty:
        st.warning(f"No Kreis-level data for {indicator_key}.")
        return

    # ── Map ───────────────────────────────────────────────────
    kreis_geojson = load_kreis_geojson_fn()
    if kreis_geojson is not None:
        use_col = ("normalized_score"
                   if df_data["normalized_score"].notna().any()
                   else "raw_value")
        vlabel = "Normalized (0–1)" if use_col == "normalized_score" else "Raw"
        fig = make_choropleth_fn(
            kreis_geojson, df_data, use_col,
            f"{indicator_key} — {vlabel}",
            colorscale="YlOrRd" if sel["direction"] == "negative" else "YlGnBu",
            reverse_scale=(sel["direction"] == "negative"),
            value_label=vlabel,
        )
        st.plotly_chart(fig, use_container_width=True)

    # ── Distribution ──────────────────────────────────────────
    col_hist, col_box = st.columns(2)
    dim_color = DIMENSION_COLORS.get(sel["dimension"], "#333")

    with col_hist:
        fig_h = px.histogram(
            df_data, x="raw_value", nbins=40,
            title=f"Distribution: {indicator_key}",
            labels={"raw_value": sel["name"]},
            template="plotly_white", height=300,
            color_discrete_sequence=[dim_color],
        )
        fig_h.update_layout(margin=dict(t=40, b=20))
        st.plotly_chart(fig_h, use_container_width=True)

    with col_box:
        if "bundesland" in df_data.columns:
            fig_b = px.box(
                df_data, x="bundesland", y="raw_value",
                title="By Bundesland",
                labels={"raw_value": sel["name"], "bundesland": ""},
                template="plotly_white", height=300,
                color_discrete_sequence=[dim_color],
            )
            fig_b.update_layout(xaxis_tickangle=45, margin=dict(t=40, b=80))
            st.plotly_chart(fig_b, use_container_width=True)

    # ── Stats ─────────────────────────────────────────────────
    vals = df_data["raw_value"].dropna()
    if not vals.empty:
        s1, s2, s3, s4, s5 = st.columns(5)
        s1.metric("Min",    f"{vals.min():.2f}")
        s2.metric("Q25",    f"{vals.quantile(.25):.2f}")
        s3.metric("Median", f"{vals.median():.2f}")
        s4.metric("Q75",    f"{vals.quantile(.75):.2f}")
        s5.metric("Max",    f"{vals.max():.2f}")

    ct, cb = st.columns(2)
    with ct:
        st.markdown("**Top 10**")
        top = df_data.nlargest(10, "raw_value")[
            ["ags_code", "region_name", "bundesland", "raw_value"]].copy()
        top.columns = ["AGS", "Kreis", "Land", "Value"]
        st.dataframe(top, use_container_width=True, hide_index=True)
    with cb:
        st.markdown("**Bottom 10**")
        bot = df_data.nsmallest(10, "raw_value")[
            ["ags_code", "region_name", "bundesland", "raw_value"]].copy()
        bot.columns = ["AGS", "Kreis", "Land", "Value"]
        st.dataframe(bot, use_container_width=True, hide_index=True)
