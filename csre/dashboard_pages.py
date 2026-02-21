"""
Dashboard integration for Civic Elasticity pages.

Provides three page renderers for the main dashboard.py.
"""
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px


# ═══════════════════════════════════════════════════════════════
# DATA LOADERS
# ═══════════════════════════════════════════════════════════════

def load_cei_latest(run_query):
    """Latest CEI scores per region."""
    return run_query("""
        SELECT
            r.ags_code, r.name AS kreis_name,
            r.level,
            p.name AS bundesland,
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


def load_cei_timeseries(run_query):
    """CEI time series for all regions."""
    return run_query("""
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


def _load_resilience_vs_elasticity_data(run_query):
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


# ═══════════════════════════════════════════════════════════════
# PAGE: ELASTICITY MAP
# ═══════════════════════════════════════════════════════════════

def render_elasticity_map(run_query, make_choropleth_fn, load_kreis_geojson_fn):
    """Render the Civic Elasticity Map page."""
    st.markdown("# 📊 Civic Elasticity Map")
    st.markdown(
        "Explore the **Civic Elasticity Index (CEI)** and its three dimensions. "
        "Higher scores indicate greater capacity for civic regeneration."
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
                "```\npython -m csre.run_csre\n```"
            )
            return

        if kreis_geojson is not None:
            # Filter to Kreise only for map
            df_kreise = df[df["level"] == "kreis"] if "level" in df.columns else df
            df_plot = df_kreise.rename(columns={
                metric_col: "raw_value",
                "kreis_name": "region_name",
            })

            fig = make_choropleth_fn(
                kreis_geojson, df_plot, "raw_value",
                f"{metric_label} — Latest by Kreis",
                colorscale="YlGnBu",
                reverse_scale=False,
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
                    st.markdown("**Top 10**")
                    top = df.nlargest(10, metric_col)[
                        ["ags_code", "kreis_name", metric_col]].copy()
                    top.columns = ["AGS", "Region", metric_label]
                    st.dataframe(top, use_container_width=True, hide_index=True)
                with col_bot:
                    st.markdown("**Bottom 10**")
                    bot = df.nsmallest(10, metric_col)[
                        ["ags_code", "kreis_name", metric_col]].copy()
                    bot.columns = ["AGS", "Region", metric_label]
                    st.dataframe(bot, use_container_width=True, hide_index=True)


# ═══════════════════════════════════════════════════════════════
# PAGE: ELASTICITY TRENDS
# ═══════════════════════════════════════════════════════════════

def render_elasticity_trends(run_query):
    """Render the Elasticity Trends page."""
    st.markdown("# 📈 Elasticity Trends")
    st.markdown(
        "Track how civic elasticity dimensions evolve over time. "
        "Compare across Kreise or aggregate at the Land level."
    )

    df = load_cei_timeseries(run_query)

    if df.empty:
        st.warning("No CEI time series data. Run: `python -m csre.run_csre`")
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
        names = sorted(df["kreis_name"].dropna().unique())
        selected = st.multiselect("Select Kreise (max 5)", names,
                                  max_selections=5,
                                  default=names[:1] if names else [])
        if not selected:
            st.info("Select at least one Kreis.")
            return

        fig = go.Figure()
        for name in selected:
            kdf = df[df["kreis_name"] == name].sort_values("year")
            for m_label in metrics:
                col = METRIC_MAP[m_label]
                if col in kdf.columns:
                    fig.add_trace(go.Scatter(
                        x=kdf["year"], y=kdf[col],
                        name=f"{name} — {m_label}",
                        mode="lines+markers",
                        line=dict(color=COLORS.get(m_label, "#333")),
                        marker=dict(size=5),
                    ))

    else:  # Land averages
        lands = sorted(df["bundesland"].dropna().unique())
        selected_lands = st.multiselect(
            "Select Länder", lands,
            default=lands[:3] if len(lands) >= 3 else lands)
        if not selected_lands:
            st.info("Select at least one Land.")
            return

        available_cols = [v for v in METRIC_MAP.values() if v in df.columns]
        land_df = (
            df[df["bundesland"].isin(selected_lands)]
            .groupby(["bundesland", "year"])
            .agg({k: "mean" for k in available_cols})
            .reset_index()
        )

        fig = go.Figure()
        for land in selected_lands:
            ldf = land_df[land_df["bundesland"] == land].sort_values("year")
            for m_label in metrics:
                col = METRIC_MAP[m_label]
                if col in ldf.columns:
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
    st.markdown(
        "Explore the relationship between **structural resilience** (DRI) "
        "and **civic elasticity** (CEI). The theoretical proposition is that "
        "these represent distinct causal pathways — robustness prevents "
        "degradation, while elasticity enables recovery."
    )

    df = _load_resilience_vs_elasticity_data(run_query)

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
        x_label = st.selectbox("X axis", list(VARS.keys()), index=4)
    with col2:
        y_label = st.selectbox("Y axis", list(VARS.keys()), index=0)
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
    try:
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
    except ImportError:
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Install scipy for regression line: `pip install scipy`")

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
