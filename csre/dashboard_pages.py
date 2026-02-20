"""
Dashboard integration for Civic Elasticity pages.

This module provides three page renderers to be integrated into the
existing dashboard.py single-file app. Add these to the sidebar radio
options and call the appropriate renderer.

Integration instructions:
    1. Add imports at the top of dashboard.py
    2. Add page names to the sidebar st.radio() options list
    3. Add elif blocks for each page in the main routing section

See INTEGRATION_GUIDE at the bottom of this file for exact code.
"""
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import json


# ═══════════════════════════════════════════════════════════════
# DATA LOADERS
# ═══════════════════════════════════════════════════════════════

def load_cei_latest(run_query):
    """Latest CEI scores per Kreis."""
    return run_query("""
        SELECT
            r.ags_code, r.name AS kreis_name,
            p.name AS bundesland,
            EXTRACT(YEAR FROM cei.observed_date)::int AS year,
            cei.cei_score, cei.assoc_regen_score,
            cei.bridging_capital_score, cei.norm_renego_score
        FROM dri.civic_elasticity_index cei
        JOIN dri.regions r ON r.id = cei.region_id
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        WHERE r.level = 'kreis'
          AND cei.observed_date = (
              SELECT MAX(observed_date) FROM dri.civic_elasticity_index
          )
        ORDER BY cei.cei_score DESC
    """)


def load_cei_timeseries(run_query):
    """CEI time series for all Kreise."""
    return run_query("""
        SELECT
            r.ags_code, r.name AS kreis_name,
            p.name AS bundesland,
            EXTRACT(YEAR FROM cei.observed_date)::int AS year,
            cei.cei_score, cei.assoc_regen_score,
            cei.bridging_capital_score, cei.norm_renego_score
        FROM dri.civic_elasticity_index cei
        JOIN dri.regions r ON r.id = cei.region_id
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        WHERE r.level = 'kreis'
        ORDER BY r.name, cei.observed_date
    """)


def load_cei_geojson(run_query):
    """GeoJSON features for CEI choropleth."""
    return run_query("""
        SELECT
            r.ags_code,
            r.name AS kreis_name,
            p.name AS bundesland,
            EXTRACT(YEAR FROM cei.observed_date)::int AS year,
            cei.cei_score,
            cei.assoc_regen_score,
            cei.bridging_capital_score,
            cei.norm_renego_score,
            ST_AsGeoJSON(ST_SimplifyPreserveTopology(r.geom, 0.005)) AS geojson
        FROM dri.civic_elasticity_index cei
        JOIN dri.regions r ON r.id = cei.region_id
        LEFT JOIN dri.regions p ON p.ags_code = r.parent_ags
        WHERE r.level = 'kreis'
          AND r.geom IS NOT NULL
          AND cei.observed_date = (
              SELECT MAX(observed_date) FROM dri.civic_elasticity_index
          )
    """)


def load_resilience_vs_elasticity(run_query):
    """Combined DRI and CEI for correlation analysis."""
    return run_query("""
        SELECT
            r.ags_code,
            r.name AS kreis_name,
            p.name AS bundesland,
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


def load_elasticity_indicators(run_query):
    """Available elasticity-layer indicators."""
    return run_query("""
        SELECT
            i.indicator_key,
            i.name,
            i.direction,
            edm.dimension,
            COUNT(DISTINCT o.region_id) AS n_kreise,
            COUNT(*) AS n_obs
        FROM dri.indicators i
        JOIN dri.elasticity_dimension_map edm ON edm.indicator_key = i.indicator_key
        JOIN dri.observations o ON o.indicator_id = i.id
        WHERE i.layer = 'elasticity'
        GROUP BY i.indicator_key, i.name, i.direction, edm.dimension
        ORDER BY edm.dimension, i.indicator_key
    """)


# ═══════════════════════════════════════════════════════════════
# PAGE: ELASTICITY MAP
# ═══════════════════════════════════════════════════════════════

def render_elasticity_map(run_query, make_choropleth_fn, load_kreis_geojson_fn):
    """
    Render the Civic Elasticity Map page.

    Args:
        run_query: the dashboard's run_query() function
        make_choropleth_fn: the dashboard's make_choropleth() function
        load_kreis_geojson_fn: the dashboard's load_kreis_geojson() function
    """
    st.markdown("# 📊 Civic Elasticity Map")
    st.markdown("""
    Explore the **Civic Elasticity Index (CEI)** and its three dimensions
    across German Kreise. Higher scores indicate greater capacity for
    civic regeneration after governance stress.
    """)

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
        st.markdown("**Dimensions**")
        st.caption(
            "**Assoc. Regen.** — capacity to reconstitute civic organisations\n\n"
            "**Bridging Capital** — cross-cutting ties across social divides\n\n"
            "**Norm. Renego.** — public deliberation & participation"
        )

    with col_map:
        kreis_geojson = load_kreis_geojson_fn()
        df = load_cei_latest(run_query)

        if df.empty:
            st.warning(
                "No CEI data available. Run the CSRE pipeline:\n\n"
                "```\npython run_csre.py\n```"
            )
            return

        if kreis_geojson is not None and not df.empty:
            # Rename value column to match choropleth expectations
            df_plot = df.rename(columns={metric_col: "raw_value",
                                         "ags_code": "ags_code",
                                         "kreis_name": "region_name"})

            reverse = False  # higher is always better for elasticity
            fig = make_choropleth_fn(
                kreis_geojson, df_plot, "raw_value",
                f"{metric_label} — Latest by Kreis",
                colorscale="YlGnBu",
                reverse_scale=reverse,
                value_label=metric_label,
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.warning("No Kreis geometries loaded. Run: `python run_all.py --source geo_kreise`")

        # Stats
        if not df.empty and metric_col in df.columns:
            vals = df[metric_col].dropna()
            if not vals.empty:
                st.subheader("📊 Distribution")
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Min", f"{vals.min():.3f}")
                c2.metric("Median", f"{vals.median():.3f}")
                c3.metric("Mean", f"{vals.mean():.3f}")
                c4.metric("Max", f"{vals.max():.3f}")

                col_top, col_bot = st.columns(2)
                with col_top:
                    st.markdown("**Top 10 Kreise**")
                    top = df.nlargest(10, metric_col)[
                        ["ags_code", "kreis_name", metric_col]].copy()
                    top.columns = ["AGS", "Kreis", metric_label]
                    st.dataframe(top, use_container_width=True, hide_index=True)

                with col_bot:
                    st.markdown("**Bottom 10 Kreise**")
                    bot = df.nsmallest(10, metric_col)[
                        ["ags_code", "kreis_name", metric_col]].copy()
                    bot.columns = ["AGS", "Kreis", metric_label]
                    st.dataframe(bot, use_container_width=True, hide_index=True)

    # Elasticity indicators inventory
    df_ind = load_elasticity_indicators(run_query)
    if not df_ind.empty:
        with st.expander("📋 Elasticity Indicators"):
            st.dataframe(df_ind, use_container_width=True, hide_index=True)

    with st.expander("🔗 PostGIS Views"):
        st.markdown("""
        | View | Description |
        |------|------------|
        | `dri.v_kreis_elasticity` | Latest CEI + geometry |
        | `dri.v_kreis_elasticity_timeseries` | Full CEI time series |
        | `dri.v_elasticity_indicators_latest` | Latest indicator values + dimension |
        | `dri.v_resilience_vs_elasticity` | Combined DRI + CEI |
        """)


# ═══════════════════════════════════════════════════════════════
# PAGE: ELASTICITY TRENDS
# ═══════════════════════════════════════════════════════════════

def render_elasticity_trends(run_query):
    """Render the Elasticity Trends page."""

    st.markdown("# 📈 Elasticity Trends")
    st.markdown("""
    Track how civic elasticity dimensions evolve over time.
    Compare across Kreise or aggregate at the Land level to identify
    bounce-back patterns after crises.
    """)

    df = load_cei_timeseries(run_query)

    if df.empty:
        st.warning("No CEI time series data. Run: `python run_csre.py`")
        return

    METRIC_MAP = {
        "CEI":                          "cei_score",
        "Associational Regeneration":   "assoc_regen_score",
        "Bridging Capital":             "bridging_capital_score",
        "Normative Renegotiation":      "norm_renego_score",
    }
    COLORS = {
        "CEI":                          "#1B1B2F",
        "Associational Regeneration":   "#27AE60",
        "Bridging Capital":             "#E67E22",
        "Normative Renegotiation":      "#2980B9",
    }

    col1, col2 = st.columns(2)
    with col1:
        view_mode = st.radio("View", ["Individual Kreise", "Land averages"],
                             horizontal=True)
    with col2:
        metrics = st.multiselect("Dimensions", list(METRIC_MAP.keys()),
                                 default=["CEI"])

    if view_mode == "Individual Kreise":
        kreise = sorted(df["kreis_name"].dropna().unique())
        selected = st.multiselect("Select Kreise (max 5)", kreise,
                                  max_selections=5,
                                  default=kreise[:1] if kreise else [])
        if not selected:
            st.info("Select at least one Kreis.")
            return

        fig = go.Figure()
        for name in selected:
            kdf = df[df["kreis_name"] == name].sort_values("year")
            for m_label in metrics:
                col = METRIC_MAP[m_label]
                fig.add_trace(go.Scatter(
                    x=kdf["year"], y=kdf[col],
                    name=f"{name} — {m_label}",
                    mode="lines+markers",
                    line=dict(color=COLORS.get(m_label, "#333")),
                    marker=dict(size=5),
                ))

    else:  # Land averages
        lands = sorted(df["bundesland"].dropna().unique())
        selected_lands = st.multiselect("Select Länder", lands,
                                        default=lands[:3] if len(lands) >= 3 else lands)
        if not selected_lands:
            st.info("Select at least one Land.")
            return

        land_df = (
            df[df["bundesland"].isin(selected_lands)]
            .groupby(["bundesland", "year"])
            .agg({k: "mean" for k in METRIC_MAP.values()})
            .reset_index()
        )

        fig = go.Figure()
        for land in selected_lands:
            ldf = land_df[land_df["bundesland"] == land].sort_values("year")
            for m_label in metrics:
                col = METRIC_MAP[m_label]
                fig.add_trace(go.Scatter(
                    x=ldf["year"], y=ldf[col],
                    name=f"{land} — {m_label}",
                    mode="lines+markers",
                    marker=dict(size=5),
                ))

    fig.update_layout(
        height=500,
        yaxis_title="Score (0–1)",
        xaxis_title="Year",
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.3),
    )
    st.plotly_chart(fig, use_container_width=True)


# ═══════════════════════════════════════════════════════════════
# PAGE: RESILIENCE VS ELASTICITY
# ═══════════════════════════════════════════════════════════════

def render_resilience_vs_elasticity(run_query):
    """Render the Resilience vs. Elasticity Explorer page."""

    st.markdown("# 🔬 Resilience vs. Elasticity Explorer")
    st.markdown("""
    Explore the relationship between **structural resilience** (DRI)
    and **civic elasticity** (CEI). The theoretical proposition is that
    these represent distinct causal pathways — robustness prevents
    degradation, while elasticity enables recovery.
    """)

    df = load_resilience_vs_elasticity(run_query)

    if df.empty:
        st.warning("No combined data. Run both the DRI and CSRE pipelines first.")
        return

    VARS = {
        "CEI (composite)":              "cei_score",
        "Associational Regeneration":   "assoc_regen_score",
        "Bridging Capital":             "bridging_capital_score",
        "Normative Renegotiation":      "norm_renego_score",
        "DRI (overall)":                "dri_score",
        "DRI Surface":                  "surface_score",
        "DRI Percolation":              "percolation_score",
        "DRI Deep":                     "deep_score",
    }

    col1, col2, col3 = st.columns(3)
    with col1:
        x_label = st.selectbox("X axis", list(VARS.keys()), index=4)  # DRI
    with col2:
        y_label = st.selectbox("Y axis", list(VARS.keys()), index=0)  # CEI
    with col3:
        color_by = st.selectbox("Color by", ["Bundesland", "CEI", "None"])

    x_col = VARS[x_label]
    y_col = VARS[y_label]

    plot_df = df.dropna(subset=[x_col, y_col])

    if plot_df.empty:
        st.info("Not enough data to plot.")
        return

    color_col = ("bundesland" if color_by == "Bundesland"
                 else ("cei_score" if color_by == "CEI" else None))

    fig = px.scatter(
        plot_df,
        x=x_col, y=y_col,
        color=color_col,
        hover_name="kreis_name",
        hover_data={"bundesland": True, "ags_code": True},
        labels={x_col: x_label, y_col: y_label},
        template="plotly_white",
        height=550,
        opacity=0.7,
    )

    # Regression line
    from scipy import stats
    import numpy as np

    x_vals = plot_df[x_col].values
    y_vals = plot_df[y_col].values
    slope, intercept, r_value, p_value, std_err = stats.linregress(x_vals, y_vals)

    x_line = np.linspace(x_vals.min(), x_vals.max(), 100)
    y_line = slope * x_line + intercept

    fig.add_trace(go.Scatter(
        x=x_line, y=y_line,
        mode="lines",
        name=f"R²={r_value**2:.3f}, p={p_value:.4f}",
        line=dict(color="red", dash="dash", width=2),
    ))

    fig.update_layout(
        legend=dict(orientation="h", yanchor="bottom", y=-0.2),
    )
    st.plotly_chart(fig, use_container_width=True)

    st.markdown(
        f"**Pearson r** = {r_value:.4f} &nbsp;|&nbsp; "
        f"**R²** = {r_value**2:.4f} &nbsp;|&nbsp; "
        f"**p-value** = {p_value:.6f} &nbsp;|&nbsp; "
        f"**n** = {len(plot_df)}"
    )

    if abs(r_value) < 0.3:
        st.info(
            "Weak correlation — supports the proposition that resilience "
            "and elasticity capture distinct aspects of civic capacity."
        )
    elif abs(r_value) > 0.7:
        st.warning(
            "Strong correlation — these may measure overlapping constructs. "
            "Consider whether one dimension is driving the other."
        )

    # Correlation matrix
    st.divider()
    st.subheader("Correlation Matrix")

    corr_cols = ["cei_score", "assoc_regen_score", "bridging_capital_score",
                 "norm_renego_score", "dri_score"]
    corr_labels = ["CEI", "Assoc. Regen.", "Bridging Cap.", "Norm. Renego.", "DRI"]

    available = [c for c in corr_cols if c in df.columns and df[c].notna().any()]
    avail_labels = [corr_labels[corr_cols.index(c)] for c in available]

    if len(available) >= 2:
        corr_matrix = df[available].corr()
        corr_matrix.columns = avail_labels
        corr_matrix.index = avail_labels

        fig_corr = px.imshow(
            corr_matrix,
            text_auto=".2f",
            color_continuous_scale="RdBu_r",
            zmin=-1, zmax=1,
            height=400,
        )
        fig_corr.update_layout(template="plotly_white")
        st.plotly_chart(fig_corr, use_container_width=True)


# ═══════════════════════════════════════════════════════════════
# INTEGRATION GUIDE
# ═══════════════════════════════════════════════════════════════
INTEGRATION_GUIDE = """
╔══════════════════════════════════════════════════════════════╗
║  How to integrate into dashboard.py                         ║
╚══════════════════════════════════════════════════════════════╝

1. Add import at the top of dashboard.py:

    from csre.dashboard_pages import (
        render_elasticity_map,
        render_elasticity_trends,
        render_resilience_vs_elasticity,
    )

2. Add new pages to the sidebar radio (around line 733):

    page = st.radio(
        "Navigate to",
        ["🌍 Overview", "🗺️ Bundesland Map", "🔍 Kreis Map",
         "🧱 East vs West",
         "🏗️ Layer Drill-Down", "🗳️ Election Dynamics",
         "📈 V-Dem Indices",
         "📊 Elasticity Map", "📈 Elasticity Trends",     # ← NEW
         "🔬 Resilience vs Elasticity",                    # ← NEW
         "🔬 Data Inventory"],
        label_visibility="collapsed",
    )

3. Add elif blocks in the main routing section (before Data Inventory):

    elif page == "📊 Elasticity Map":
        render_elasticity_map(run_query, make_choropleth, load_kreis_geojson)

    elif page == "📈 Elasticity Trends":
        render_elasticity_trends(run_query)

    elif page == "🔬 Resilience vs Elasticity":
        render_resilience_vs_elasticity(run_query)

4. Update sidebar caption (around line 743):

    st.caption("Data: GENESIS, Eurostat, V-Dem, Bundeswahlleiter, INKAR")
    st.caption("Model: Aquifer (Surface → Percolation → Deep) + Elasticity")

That's it — no changes to database connection, scoring pipeline, or
any other existing code needed.
"""
