"""
DSS Dashboard Pages — CSRE Decision Support System Visualization
=================================================================

Five page renderers for the main dashboard.py:
  1. Scenario Comparison — trajectory charts, choropleth maps, delta analysis
  2. Kreis Forecast Map  — spatial view of forecast θ with vulnerability overlay
  3. Wave Analysis       — calibration diagnostics, spatial indicators, history
  4. Sensitivity         — interactive parameter sweep (real + synthetic)
  5. Kreis Drill-Down    — per-Kreis trajectory & comparison explorer

Integration follows csre/dashboard_pages.py patterns:
each function receives `run_query` for database access.
"""

import json as _json
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots


# ═══════════════════════════════════════════════════════════════════════
# SHARED DATA LOADERS
# ═══════════════════════════════════════════════════════════════════════

@st.cache_data(ttl=300)
def _load_forecast_runs(_run_query):
    """Available forecast runs — latest per scenario first."""
    return _run_query("""
        SELECT
            fr.id AS run_id, fr.model_name,
            s.name AS scenario_name, s.description AS scenario_desc,
            fr.status, fr.completed_at, s.t_start, s.t_end,
            s.interventions
        FROM dri.dss_forecast_runs fr
        JOIN dri.dss_scenarios s ON s.id = fr.scenario_id
        WHERE fr.status = 'success'
        ORDER BY fr.completed_at DESC
    """)


@st.cache_data(ttl=300)
def _load_forecast_trajectories(_run_query, run_ids: tuple):
    """Per-Kreis per-year forecasts for given run ids."""
    if not run_ids:
        return pd.DataFrame()
    placeholders = ",".join(["%s"] * len(run_ids))
    return _run_query(f"""
        SELECT
            f.run_id, fr.model_name,
            s.name AS scenario_name,
            f.ags_code, r.name AS kreis_name,
            p.name AS bundesland,
            LEFT(f.ags_code, 2) AS land_ags,
            f.forecast_year, f.theta_c, f.stress, f.engagement
        FROM dri.dss_forecasts f
        JOIN dri.dss_forecast_runs fr ON fr.id = f.run_id
        JOIN dri.dss_scenarios s ON s.id = fr.scenario_id
        LEFT JOIN dri.regions r ON r.ags_code = f.ags_code AND r.level = 'kreis'
        LEFT JOIN dri.regions p ON p.ags_code = LEFT(f.ags_code, 2) AND p.level = 'land'
        WHERE f.run_id IN ({placeholders})
        ORDER BY f.forecast_year, f.ags_code
    """, tuple(run_ids))


@st.cache_data(ttl=300)
def _load_dss_indicators(_run_query):
    """DSS model indicators from latest runs."""
    return _run_query("""
        SELECT di.model_name, s.name AS scenario_name,
               di.indicator_key, di.value, di.value_text, fr.completed_at
        FROM dri.dss_indicators di
        JOIN dri.dss_forecast_runs fr ON fr.id = di.run_id
        JOIN dri.dss_scenarios s ON s.id = fr.scenario_id
        WHERE fr.status = 'success'
        ORDER BY fr.completed_at DESC
    """)


@st.cache_data(ttl=300)
def _load_scenario_comparison(_run_query):
    """Scenario delta vs baseline from database view."""
    return _run_query("""
        SELECT * FROM dri.v_dss_scenario_comparison
        ORDER BY scenario_name, forecast_year
    """)


@st.cache_data(ttl=300)
def _load_model_params(_run_query):
    """Latest calibrated model parameters."""
    return _run_query("""
        SELECT model_name, scope, global_params,
               calibrated_from, calibrated_to, created_at
        FROM dri.dss_model_params
        ORDER BY created_at DESC LIMIT 5
    """)


@st.cache_data(ttl=300)
def _load_kreis_geojson(_run_query):
    """Kreis geometries as GeoJSON for Plotly choropleth."""
    df = _run_query("""
        SELECT r.ags_code, r.name,
               -- apply_civic_pages: geometry - simplified to ~200 m for the browser
               ST_AsGeoJSON(ST_SimplifyPreserveTopology(r.geom, 0.002), 4) AS geometry
        FROM dri.regions r
        WHERE r.level = 'kreis' AND r.geom IS NOT NULL
    """)
    if df.empty:
        return None
    features = []
    for _, row in df.iterrows():
        geom = row["geometry"]
        if isinstance(geom, str):
            geom = _json.loads(geom)
        features.append({
            "type": "Feature",
            "id": row["ags_code"],
            "properties": {"name": row["name"], "ags_code": row["ags_code"]},
            "geometry": geom,
        })
    return {"type": "FeatureCollection", "features": features}


@st.cache_data(ttl=300)
def _load_historical_theta(_run_query):
    """Historical mean θ per year (from resilience index)."""
    return _run_query("""
        SELECT
            EXTRACT(YEAR FROM ri.observed_date)::int AS year,
            AVG(ri.overall_score) AS mean_theta,
            STDDEV(ri.overall_score) AS std_theta,
            COUNT(*) AS n_kreise,
            PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY ri.overall_score) AS q25,
            PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY ri.overall_score) AS q75
        FROM dri.resilience_index ri
        JOIN dri.regions r ON r.id = ri.region_id
        WHERE r.level = 'kreis'
        GROUP BY 1
        ORDER BY 1
    """)


@st.cache_data(ttl=300)
def _load_historical_theta_by_kreis(_run_query, ags_code: str):
    """Historical θ for a single Kreis."""
    return _run_query("""
        SELECT
            EXTRACT(YEAR FROM ri.observed_date)::int AS year,
            ri.overall_score AS theta_c,
            ri.surface_score, ri.percolation_score, ri.deep_score
        FROM dri.resilience_index ri
        JOIN dri.regions r ON r.id = ri.region_id
        WHERE r.ags_code = %s AND r.level = 'kreis'
        ORDER BY 1
    """, (ags_code,))


@st.cache_data(ttl=300)
def _load_resilience_snapshot(_run_query):
    """Latest DRI + CEI snapshot for cross-referencing with forecasts."""
    return _run_query("""
        SELECT
            r.ags_code, r.name AS kreis_name,
            p.name AS bundesland,
            LEFT(r.ags_code, 2) AS land_ags,
            ri.overall_score AS dri_score,
            ri.surface_score, ri.percolation_score, ri.deep_score,
            cei.cei_score
        FROM dri.resilience_index ri
        JOIN dri.regions r ON r.id = ri.region_id
        LEFT JOIN dri.regions p ON p.ags_code = LEFT(r.ags_code, 2) AND p.level = 'land'
        LEFT JOIN dri.civic_elasticity_index cei
            ON cei.region_id = ri.region_id
            AND EXTRACT(YEAR FROM cei.observed_date) = EXTRACT(YEAR FROM ri.observed_date)
        WHERE r.level = 'kreis'
          AND ri.observed_date = (
              SELECT MAX(observed_date) FROM dri.resilience_index ri2
              JOIN dri.regions r2 ON r2.id = ri2.region_id WHERE r2.level = 'kreis'
          )
        ORDER BY r.ags_code
    """)

@st.cache_data(ttl=600)
def _load_proxemic_kappa(_run_query):
    """Latest κ per Kreis from dri.v_proxemic_kappa_latest."""
    return _run_query("""
        SELECT ags_code, kreis_name, land_ags,
               kappa,
               kappa_accessibility,
               kappa_public_space,
               kappa_density,
               kappa_mixed_use,
               calibration_date,
               model_version
        FROM dri.v_proxemic_kappa_latest
        ORDER BY ags_code
    """)


@st.cache_data(ttl=600)
def _load_proxemic_indicators(_run_query):
    """Raw proxemic indicator values per Kreis from dri.v_proxemic_indicators."""
    return _run_query("""
        SELECT ags_code, kreis_name, land_ags,
               civic_accessibility_km,
               public_space_ha_per_1000,
               mixed_use_index,
               pop_density_per_km2,
               latest_obs_date
        FROM dri.v_proxemic_indicators
        ORDER BY ags_code
    """)


# ═══════════════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════════════

SCENARIO_COLORS = {
    "baseline":            "#6C757D",
    "civic_investment":    "#52B788",
    "austerity":           "#E63946",
    "connectivity_boost":  "#3D85C6",
}

EAST_AGS = {"11", "12", "13", "14", "15", "16"}


def _sc(name: str) -> str:
    return SCENARIO_COLORS.get(name, "#8E44AD")


def _friendly(name: str) -> str:
    return name.replace("_", " ").title()


def _get_calibrated_params(run_query) -> dict:
    """Return latest calibrated global_params dict, or sensible defaults."""
    df = _load_model_params(run_query)
    if df.empty:
        return {"D": 0.05, "theta_crit": 0.35, "theta_r": 0.05,
                "theta_s": 0.95, "r": 1.0, "K_s": 1.0, "n_vg": 2.0}
    gp = df.iloc[0].get("global_params", {})
    if isinstance(gp, str):
        gp = _json.loads(gp)
    return gp


def _get_latest_run_ids(df_runs):
    """Return tuple of latest run_id per scenario."""
    latest = df_runs.drop_duplicates(subset=["scenario_name"], keep="first")
    return tuple(latest["run_id"].tolist())


def _make_choropleth(geojson, df, value_col, title, colorscale="RdYlGn",
                     reverse_scale=False, value_label="Score",
                     zmin=None, zmax=None, height=500):
    """Plotly choropleth — same pattern as main dashboard make_choropleth."""
    if geojson is None or df.empty:
        fig = go.Figure()
        fig.add_annotation(text="No geometry data available.",
                           showarrow=False, font=dict(size=16))
        return fig
    fig = go.Figure(go.Choropleth(
        geojson=geojson, locations=df["ags_code"], z=df[value_col],
        featureidkey="id", colorscale=colorscale,
        reversescale=reverse_scale,
        zmin=zmin, zmax=zmax,
        colorbar=dict(title=value_label, thickness=15, len=0.7),
        text=df.get("kreis_name", df.get("region_name", df["ags_code"])),
        hovertemplate="<b>%{text}</b><br>" + value_label + ": %{z:.3f}<extra></extra>",
        marker_line_color="white", marker_line_width=0.5,
    ))
    fig.update_geos(fitbounds="locations", visible=False,
                    projection_type="mercator")
    fig.update_layout(title=dict(text=title, font=dict(size=16)),
                      height=height, margin=dict(l=0, r=0, t=50, b=0),
                      template="plotly_white")
    return fig


# ═══════════════════════════════════════════════════════════════════════
# PAGE 1: SCENARIO COMPARISON
# ═══════════════════════════════════════════════════════════════════════

def render_dss_scenarios(run_query):
    """Scenario comparison — trajectories, maps, delta analysis."""
    st.markdown("# 🔮 DSS — Scenario Comparison")
    st.markdown(
        "How does civic capacity evolve under different policy futures? "
        "Each scenario adjusts a model parameter to simulate a policy direction, "
        "then forecasts θ (civic saturation) for every Kreis over the next decade."
    )

    with st.expander("📖 Key terms"):
        st.markdown("""
        **θ (theta, civic saturation)** — A Kreis's overall civic capacity on a 0–1 scale,
        derived from the Democratic Resilience Index. Higher = healthier civic life.

        **θ_crit (tipping point)** — The critical threshold calibrated from historical data.
        Below this, a Kreis is pulled toward the *depletion trap* (low civic engagement
        becomes self-reinforcing). Above it, the Kreis tends toward *civic capacity*
        (engagement breeds more engagement).

        **Scenarios** model different policy directions:
        - *Baseline* — No intervention, current trajectory continues
        - *Civic Investment* — Lowers the tipping point (e.g. funding for civic infrastructure makes it harder to fall into the trap)
        - *Austerity* — Raises the tipping point (cuts make civic life more fragile)
        - *Connectivity Boost* — Doubles inter-Kreis diffusion (investment in regional networks)

        **IQR band** — The shaded area shows the interquartile range (middle 50% of Kreise),
        indicating how spread out outcomes are across districts.
        """)

    df_runs = _load_forecast_runs(run_query)
    if df_runs.empty:
        st.warning("No forecast runs found. Run the DSS pipeline first:\n\n"
                    "```bash\npython3 -m csre.dss.run_dss\n```")
        return

    gp = _get_calibrated_params(run_query)
    theta_crit = gp.get("theta_crit", 0.35)

    run_ids = _get_latest_run_ids(df_runs)
    df_traj = _load_forecast_trajectories(run_query, run_ids)
    if df_traj.empty:
        st.info("No trajectory data in the latest runs.")
        return

    # ── Key metrics ────────────────────────────────────────────
    st.subheader("📊 Headline Results")
    scenarios = df_traj["scenario_name"].unique()
    final_year = df_traj["forecast_year"].max()

    cols = st.columns(len(scenarios))
    for i, scen in enumerate(scenarios):
        sdf = df_traj[(df_traj["scenario_name"] == scen) &
                       (df_traj["forecast_year"] == final_year)]
        theta_vals = sdf["theta_c"].dropna()
        with cols[i]:
            st.markdown(f"**{_friendly(scen)}**")
            mean_t = theta_vals.mean()
            frac_dep = (theta_vals < theta_crit).mean()
            st.metric("Mean θ", f"{mean_t:.3f}")
            st.metric("% Depleted", f"{frac_dep:.0%}")
            st.caption(f"θ_crit = {theta_crit:.3f}")

    # ── System-wide trajectory ─────────────────────────────────
    st.divider()
    st.subheader("📈 System-Wide Trajectory")

    agg = (df_traj.groupby(["scenario_name", "forecast_year"])
           .agg(mean_theta=("theta_c", "mean"),
                std_theta=("theta_c", "std"),
                q25=("theta_c", lambda x: x.quantile(0.25)),
                q75=("theta_c", lambda x: x.quantile(0.75)),
                frac_depleted=("theta_c", lambda x: (x < theta_crit).mean()))
           .reset_index())

    fig = go.Figure()
    for scen in scenarios:
        sdf = agg[agg["scenario_name"] == scen].sort_values("forecast_year")
        color = _sc(scen)
        # IQR band
        fig.add_trace(go.Scatter(
            x=pd.concat([sdf["forecast_year"], sdf["forecast_year"][::-1]]),
            y=pd.concat([sdf["q75"], sdf["q25"][::-1]]),
            fill="toself", fillcolor=color.replace("#", "rgba(") + ")" if False else
                f"rgba({int(color[1:3],16)},{int(color[3:5],16)},{int(color[5:7],16)},0.12)",
            line=dict(width=0), showlegend=False,
            hoverinfo="skip",
        ))
        # Mean line
        fig.add_trace(go.Scatter(
            x=sdf["forecast_year"], y=sdf["mean_theta"],
            mode="lines+markers", name=_friendly(scen),
            line=dict(color=color, width=3), marker=dict(size=5),
            hovertemplate="%{y:.3f}<extra>%{fullData.name}</extra>",
        ))

    # θ_crit line
    fig.add_hline(y=theta_crit, line_dash="dot", line_color="#E63946",
                  annotation_text=f"θ_crit = {theta_crit:.3f}",
                  annotation_position="top left")
    fig.update_layout(
        yaxis_title="Civic Saturation (θ)", xaxis_title="Year",
        yaxis=dict(range=[0, 1.05]), template="plotly_white", height=450,
        legend=dict(orientation="h", yanchor="bottom", y=1.02,
                    xanchor="center", x=0.5),
        hovermode="x unified",
    )
    st.plotly_chart(fig, use_container_width=True)
    st.caption(
        "Each line shows the mean θ across all Kreise for one scenario. "
        "The shaded band is the IQR (25th–75th percentile). "
        "If a line approaches or drops below the red θ_crit line, "
        "it signals a system-wide shift toward the depletion attractor."
    )

    # ── Depletion fraction ─────────────────────────────────────
    st.subheader("⚠️ Kreise Below Tipping Point Over Time")
    fig2 = go.Figure()
    for scen in scenarios:
        sdf = agg[agg["scenario_name"] == scen].sort_values("forecast_year")
        fig2.add_trace(go.Scatter(
            x=sdf["forecast_year"], y=sdf["frac_depleted"] * 100,
            mode="lines+markers", name=_friendly(scen),
            line=dict(color=_sc(scen), width=3),
        ))
    fig2.update_layout(yaxis_title="% Kreise Below θ_crit", xaxis_title="Year",
                       yaxis=dict(range=[0, 100]), template="plotly_white",
                       height=380, legend=dict(orientation="h", yanchor="bottom",
                                               y=1.02, xanchor="center", x=0.5))
    st.plotly_chart(fig2, use_container_width=True)
    st.caption(
        "The percentage of Kreise whose θ has fallen below the tipping point. "
        "A rising line means more districts are entering the depletion trap — "
        "their civic infrastructure is degrading in a self-reinforcing cycle."
    )

    # ── East / West decomposition ──────────────────────────────
    if "land_ags" in df_traj.columns:
        st.divider()
        st.subheader("🧱 East vs West Forecast Divergence")

        df_traj["region_group"] = df_traj["land_ags"].apply(
            lambda x: "East" if x in EAST_AGS else "West")

        ew_agg = (df_traj.groupby(["scenario_name", "forecast_year", "region_group"])
                  .agg(mean_theta=("theta_c", "mean")).reset_index())

        scen_sel = st.selectbox("Scenario", scenarios, key="ew_scen",
                                format_func=_friendly)
        ew_df = ew_agg[ew_agg["scenario_name"] == scen_sel].sort_values("forecast_year")

        fig_ew = go.Figure()
        for grp, color in [("East", "#E07A5F"), ("West", "#3D85C6")]:
            gdf = ew_df[ew_df["region_group"] == grp]
            fig_ew.add_trace(go.Scatter(
                x=gdf["forecast_year"], y=gdf["mean_theta"],
                mode="lines+markers", name=grp,
                line=dict(color=color, width=3),
            ))
        fig_ew.add_hline(y=theta_crit, line_dash="dot", line_color="#E63946")
        fig_ew.update_layout(yaxis_title="Mean θ", xaxis_title="Year",
                             yaxis=dict(range=[0, 1.05]),
                             template="plotly_white", height=380)
        st.plotly_chart(fig_ew, use_container_width=True)

    # ── Scenario delta analysis ────────────────────────────────
    df_comp = _load_scenario_comparison(run_query)
    if not df_comp.empty:
        st.divider()
        st.subheader("📊 Scenario Impact vs Baseline")

        final_year = df_comp["forecast_year"].max()
        df_final = df_comp[df_comp["forecast_year"] == final_year]

        if not df_final.empty:
            for scen in df_final["scenario_name"].unique():
                delta = df_final[df_final["scenario_name"] == scen]["delta_theta"].dropna()
                c1, c2, c3, c4 = st.columns(4)
                with c1:
                    st.metric(_friendly(scen), f"{delta.mean():+.3f}",
                              help="Mean Δθ vs baseline")
                with c2:
                    st.metric("Best Kreis", f"{delta.max():+.3f}")
                with c3:
                    st.metric("Worst Kreis", f"{delta.min():+.3f}")
                with c4:
                    st.metric("Improved / Worsened",
                              f"{int((delta > 0.01).sum())} / {int((delta < -0.01).sum())}")

            fig3 = px.histogram(
                df_final, x="delta_theta", color="scenario_name",
                nbins=40, barmode="overlay", opacity=0.6,
                color_discrete_map=SCENARIO_COLORS,
                labels={"delta_theta": "Δθ vs Baseline", "scenario_name": "Scenario"},
            )
            fig3.add_vline(x=0, line_dash="dash", line_color="black")
            fig3.update_layout(template="plotly_white", height=350)
            st.plotly_chart(fig3, use_container_width=True)


# ═══════════════════════════════════════════════════════════════════════
# PAGE 2: KREIS FORECAST MAP
# ═══════════════════════════════════════════════════════════════════════

def render_dss_forecast_map(run_query):
    """Spatial choropleth of forecast θ — vulnerability & scenario maps."""
    st.markdown("# 🗺️ DSS — Kreis Forecast Map")
    st.markdown(
        "Where are the most vulnerable districts? This page maps forecast "
        "civic saturation across Germany, highlighting which Kreise are "
        "above or below the tipping point under each scenario."
    )

    with st.expander("📖 Reading the maps"):
        st.markdown("""
        **θ Choropleth** — Green districts have high civic saturation (healthy);
        red districts have low saturation (depleted or at risk).

        **Vulnerability map** — Shows θ − θ_crit for each Kreis. Positive (green) =
        safely above tipping point. Negative (red) = already in the depletion trap.
        The closer to zero, the more precarious the district's position.

        **Side-by-side comparison** — Select multiple scenarios to see how different
        policy choices would change the spatial pattern of civic health.
        """)

    df_runs = _load_forecast_runs(run_query)
    if df_runs.empty:
        st.warning("No forecast runs found. Run the DSS pipeline first.")
        return

    geojson = _load_kreis_geojson(run_query)
    gp = _get_calibrated_params(run_query)
    theta_crit = gp.get("theta_crit", 0.35)

    run_ids = _get_latest_run_ids(df_runs)
    df_traj = _load_forecast_trajectories(run_query, run_ids)
    if df_traj.empty:
        return

    scenarios = sorted(df_traj["scenario_name"].unique())
    years = sorted(df_traj["forecast_year"].unique())

    # Controls
    col_s, col_y = st.columns(2)
    with col_s:
        scen = st.selectbox("Scenario", scenarios, format_func=_friendly,
                            key="map_scen")
    with col_y:
        yr = st.select_slider("Forecast Year", years, value=years[-1],
                               key="map_yr")

    sdf = df_traj[(df_traj["scenario_name"] == scen) &
                   (df_traj["forecast_year"] == yr)].copy()

    if sdf.empty or geojson is None:
        st.info("No data for this selection.")
        return

    # ── θ Choropleth ───────────────────────────────────────────
    st.subheader(f"Civic Saturation (θ) — {_friendly(scen)}, {int(yr)}")
    fig = _make_choropleth(
        geojson, sdf, "theta_c",
        f"Forecast θ — {_friendly(scen)} ({int(yr)})",
        colorscale="RdYlGn", zmin=0, zmax=1,
        value_label="θ",
    )
    st.plotly_chart(fig, use_container_width=True)

    # ── Vulnerability map (distance to θ_crit) ─────────────────
    st.divider()
    st.subheader("⚠️ Vulnerability: Distance to Tipping Point")
    sdf["vulnerability"] = sdf["theta_c"] - theta_crit

    fig_vuln = _make_choropleth(
        geojson, sdf, "vulnerability",
        f"θ − θ_crit — Negative = Below Tipping Point",
        colorscale="RdYlGn", zmin=-0.4, zmax=0.4,
        value_label="θ − θ_crit",
    )
    st.plotly_chart(fig_vuln, use_container_width=True)

    # ── Summary stats ──────────────────────────────────────────
    theta_vals = sdf["theta_c"].dropna()
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Mean θ", f"{theta_vals.mean():.3f}")
    c2.metric("Median θ", f"{theta_vals.median():.3f}")
    c3.metric("Min θ", f"{theta_vals.min():.3f}")
    c4.metric("% Below θ_crit", f"{(theta_vals < theta_crit).mean():.0%}")
    c5.metric("θ_crit", f"{theta_crit:.3f}")

    # ── Scenario comparison maps (side by side) ────────────────
    if len(scenarios) >= 2:
        st.divider()
        st.subheader("🔀 Side-by-Side Scenario Comparison")

        comp_scens = st.multiselect("Compare scenarios", scenarios,
                                     default=scenarios[:2],
                                     format_func=_friendly, key="map_comp")
        if len(comp_scens) >= 2:
            map_cols = st.columns(len(comp_scens))
            for i, cs in enumerate(comp_scens):
                cs_df = df_traj[(df_traj["scenario_name"] == cs) &
                                 (df_traj["forecast_year"] == yr)].copy()
                with map_cols[i]:
                    fig_comp = _make_choropleth(
                        geojson, cs_df, "theta_c",
                        _friendly(cs), colorscale="RdYlGn",
                        zmin=0, zmax=1, value_label="θ", height=400,
                    )
                    st.plotly_chart(fig_comp, use_container_width=True)

    # ── Top / bottom Kreise ────────────────────────────────────
    st.divider()
    ct, cb = st.columns(2)
    with ct:
        st.markdown("**Most Resilient (highest θ)**")
        top = sdf.nlargest(10, "theta_c")[
            ["ags_code", "kreis_name", "bundesland", "theta_c"]].copy()
        top.columns = ["AGS", "Kreis", "Land", "θ"]
        st.dataframe(top.style.format({"θ": "{:.3f}"}),
                     use_container_width=True, hide_index=True)
    with cb:
        st.markdown("**Most Vulnerable (lowest θ)**")
        bot = sdf.nsmallest(10, "theta_c")[
            ["ags_code", "kreis_name", "bundesland", "theta_c"]].copy()
        bot.columns = ["AGS", "Kreis", "Land", "θ"]
        st.dataframe(bot.style.format({"θ": "{:.3f}"}),
                     use_container_width=True, hide_index=True)


# ═══════════════════════════════════════════════════════════════════════
# PAGE 3: WAVE & SPATIAL ANALYSIS
# ═══════════════════════════════════════════════════════════════════════

def render_dss_wave_analysis(run_query):
    """Calibration diagnostics, wave speed, spatial indicators, history."""
    st.markdown("# 🌊 DSS — Wave & Spatial Analysis")
    st.markdown(
        "How was the model calibrated, and what does it reveal about the "
        "spatial dynamics of civic life in Germany? This page shows the "
        "model's fitted parameters, historical trajectory, and the physics "
        "of how civic health spreads or retreats across districts."
    )

    with st.expander("📖 Understanding the model"):
        st.markdown("""
        The DSS uses a **bistable reaction-diffusion model** — a class of equations
        from physics that describes systems with two stable states and a tipping
        point between them. Applied to civic society:

        **Two attractors:** Each Kreis is pulled toward either *civic capacity*
        (θ_s ≈ 0.95, healthy engagement) or *depletion* (θ_r ≈ 0.05, civic desert).
        Which attractor wins depends on whether the Kreis is above or below **θ_crit**.

        **Diffusion (D):** Civic dynamics can spread between neighboring Kreise —
        a thriving district can lift its neighbors, but a depleted one can drag them down.
        The calibrated D tells us how strongly this coupling operates in practice.

        **Wave speed:** The model predicts a traveling wave — a front of either
        recovery or depletion moving across the Kreis graph. Positive speed = recovery
        is winning. Negative = depletion is advancing.

        **Maxwell point:** The θ_crit value at which the wave would be stationary
        (neither advancing nor retreating). If θ_crit > Maxwell point,
        depletion has the upper hand.

        **Phase portrait:** Shows the reaction term f(θ) — where it's positive, θ grows
        (toward capacity); where negative, θ declines (toward depletion). The zero
        crossings are the three equilibria: θ_r (stable low), θ_crit (unstable), θ_s (stable high).
        """)

    gp = _get_calibrated_params(run_query)
    theta_crit = gp.get("theta_crit", 0.35)

    # ── Calibrated parameters ──────────────────────────────────
    df_params = _load_model_params(run_query)
    if not df_params.empty:
        st.subheader("⚙️ Calibrated Model Parameters")
        row = df_params.iloc[0]

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.metric("D (diffusion)", f"{gp.get('D', 0):.4f}",
                      help="Inter-Kreis civic signal transmission rate")
        with c2:
            st.metric("θ_crit (tipping)", f"{theta_crit:.4f}",
                      help="Unstable equilibrium — below this, pulled to depletion")
        with c3:
            st.metric("θ_r (bedrock)", f"{gp.get('theta_r', 0):.4f}",
                      help="Lower stable attractor (depletion trap)")
        with c4:
            st.metric("θ_s (capacity)", f"{gp.get('theta_s', 0):.4f}",
                      help="Upper stable attractor (full civic capacity)")

        # Wave speed
        D = gp.get("D", 0.05)
        r = gp.get("r", 1.0)
        theta_r = gp.get("theta_r", 0.05)
        theta_s = gp.get("theta_s", 0.95)
        c_wave = np.sqrt(D * r / 2) * (theta_s + theta_r - 2 * theta_crit)
        maxwell = (theta_s + theta_r) / 2

        c5, c6, c7 = st.columns(3)
        with c5:
            direction = "🟢 Recovery" if c_wave > 0 else "🔴 Depletion"
            st.metric("Wave Speed", f"{c_wave:.4f}", help=direction)
        with c6:
            st.metric("Maxwell Point", f"{maxwell:.3f}",
                      help="θ_crit at which wave is stationary")
        with c7:
            margin = theta_crit - maxwell
            st.metric("Distance to Maxwell", f"{margin:+.3f}",
                      help="Negative = system favors recovery")

        st.caption(f"Calibrated from {row.get('calibrated_from', '?')} "
                   f"to {row.get('calibrated_to', '?')}")

    # ── Historical trajectory ──────────────────────────────────
    st.divider()
    st.subheader("📈 Historical Calibration: Observed θ Trajectory")

    df_hist = _load_historical_theta(run_query)
    if not df_hist.empty:
        fig_h = go.Figure()
        # IQR band
        fig_h.add_trace(go.Scatter(
            x=pd.concat([df_hist["year"], df_hist["year"][::-1]]),
            y=pd.concat([df_hist["q75"], df_hist["q25"][::-1]]),
            fill="toself", fillcolor="rgba(108,117,125,0.15)",
            line=dict(width=0), showlegend=False, hoverinfo="skip",
        ))
        # Mean
        fig_h.add_trace(go.Scatter(
            x=df_hist["year"], y=df_hist["mean_theta"],
            mode="lines+markers", name="Mean θ (observed)",
            line=dict(color="#333", width=3), marker=dict(size=5),
        ))
        fig_h.add_hline(y=theta_crit, line_dash="dot", line_color="#E63946",
                        annotation_text=f"θ_crit = {theta_crit:.3f}")
        fig_h.add_hline(y=maxwell, line_dash="dash", line_color="#999",
                        annotation_text=f"Maxwell = {maxwell:.3f}",
                        annotation_position="bottom left")

        fig_h.update_layout(
            yaxis_title="Mean θ across Kreise", xaxis_title="Year",
            yaxis=dict(range=[0, 1.05]), template="plotly_white",
            height=420, showlegend=False,
        )
        st.plotly_chart(fig_h, use_container_width=True)

        st.caption(
            f"Historical mean θ across {int(df_hist['n_kreise'].iloc[-1])} Kreise "
            f"(shaded = IQR). The model was calibrated against this trajectory, "
            f"estimating θ_crit = {theta_crit:.3f} from the point where per-Kreis "
            f"annual changes reverse sign. Years where the mean approaches θ_crit "
            f"represent system-wide vulnerability windows."
        )

    # ── Indicators table ───────────────────────────────────────
    df_ind = _load_dss_indicators(run_query)
    if not df_ind.empty:
        st.divider()
        st.subheader("📊 Model Indicators by Scenario")

        numeric = df_ind[df_ind["value"].notna()].drop_duplicates(
            subset=["scenario_name", "indicator_key"], keep="first")

        if not numeric.empty:
            pivot = numeric.pivot_table(index="indicator_key",
                                        columns="scenario_name",
                                        values="value", aggfunc="first")
            rename = {
                "mean_theta": "Mean θ", "std_theta": "Std θ",
                "fraction_depleted": "Fraction Depleted",
                "fraction_healthy": "Fraction Healthy",
                "wave_speed": "Wave Speed",
                "morans_i": "Moran's I",
                "n_vulnerable": "N Vulnerable",
            }
            pivot.index = [rename.get(k, k) for k in pivot.index]
            st.dataframe(pivot.style.format("{:.4f}", na_rep="—"),
                         use_container_width=True)

        # Wave direction badges
        text_ind = df_ind[df_ind["value_text"].notna()].copy()
        wave_dirs = text_ind[text_ind["indicator_key"] == "wave_direction"]
        if not wave_dirs.empty:
            st.markdown("**Wave Direction per Scenario:**")
            for _, wd in wave_dirs.drop_duplicates(
                    subset=["scenario_name"], keep="first").iterrows():
                direction = wd["value_text"].strip('"')
                icon = "🟢" if direction == "recovery" else "🔴"
                st.markdown(f"  {icon} **{_friendly(wd['scenario_name'])}**: {direction}")

    # ── Phase portrait ─────────────────────────────────────────
    st.divider()
    st.subheader("🔬 Reaction Term Phase Portrait")

    theta_arr = np.linspace(0, 1, 200)
    reaction = r * (theta_arr - theta_r) * (theta_s - theta_arr) * (theta_arr - theta_crit)

    fig_phase = go.Figure()
    fig_phase.add_trace(go.Scatter(
        x=theta_arr, y=reaction, mode="lines",
        line=dict(color="#333", width=3), name="f(θ)",
    ))
    fig_phase.add_hline(y=0, line_dash="solid", line_color="#ccc")

    for pt, label, color in [(theta_r, "θ_r", "#52B788"),
                              (theta_crit, "θ_crit", "#E63946"),
                              (theta_s, "θ_s", "#52B788")]:
        fig_phase.add_vline(x=pt, line_dash="dot", line_color=color)
        fig_phase.add_annotation(x=pt, y=max(reaction) * 0.9, text=label,
                                  showarrow=False, font=dict(color=color, size=12))

    fig_phase.update_layout(
        xaxis_title="θ (civic saturation)",
        yaxis_title="f(θ) — reaction rate",
        template="plotly_white", height=350,
        annotations=[
            dict(x=(theta_r + theta_crit) / 2, y=min(reaction) * 0.6,
                 text="← Pulled to depletion", showarrow=False,
                 font=dict(color="#E63946", size=11)),
            dict(x=(theta_crit + theta_s) / 2, y=max(reaction) * 0.6,
                 text="Pulled to capacity →", showarrow=False,
                 font=dict(color="#52B788", size=11)),
        ],
    )
    st.plotly_chart(fig_phase, use_container_width=True)
    st.caption(
        "The bistable reaction term f(θ) = r·(θ−θ_r)·(θ_s−θ)·(θ−θ_crit). "
        "Where the curve is above zero, civic saturation grows; below zero, it declines. "
        "θ_r and θ_s are the two stable equilibria (the attractors). θ_crit is the "
        "unstable tipping point — a Kreis balanced exactly here will tip one way or the other "
        "from any small perturbation."
    )


# ═══════════════════════════════════════════════════════════════════════
# PAGE 4: SENSITIVITY EXPLORER
# ═══════════════════════════════════════════════════════════════════════

def render_dss_sensitivity(run_query):
    """Interactive sensitivity — parameter sweeps using calibrated defaults."""
    st.markdown("# 🔧 DSS — Sensitivity Explorer")
    st.markdown(
        "How sensitive are the forecasts to model assumptions? "
        "Adjust parameters to see how outcomes change. Sliders start at "
        "values calibrated from the historical data."
    )

    with st.expander("📖 What the parameters mean"):
        st.markdown("""
        **D (diffusion)** — How strongly civic dynamics in one Kreis affect its neighbors.
        Higher D = more spatial coupling, so recovery or depletion spreads faster between districts.
        In policy terms: investment in regional civic networks, cross-district programs, or infrastructure
        that connects communities.

        **θ_crit (tipping point)** — The threshold between the two attractors.
        A lower θ_crit means districts need less civic capacity to avoid the depletion trap —
        equivalent to civic infrastructure investment that makes communities more robust.
        A higher θ_crit means communities are more fragile.

        **r (reaction rate)** — How fast local dynamics operate.
        Higher r = districts converge to their attractor more quickly (for better or worse).

        **Phase diagram** — The heatmap shows which combinations of D and θ_crit produce
        recovery waves (green) vs depletion waves (red). The black × marks where
        the calibrated model sits.
        """)

    # Load calibrated defaults
    gp = _get_calibrated_params(run_query)

    st.subheader("⚙️ Parameters")
    c1, c2 = st.columns(2)
    with c1:
        D = st.slider("D (diffusion)", 0.001, 0.300,
                       float(np.clip(gp.get("D", 0.05), 0.001, 0.300)),
                       0.001, format="%.3f",
                       help="Inter-Kreis civic signal transmission")
        theta_crit = st.slider("θ_crit (tipping point)", 0.10, 0.60,
                                float(np.clip(gp.get("theta_crit", 0.35), 0.10, 0.60)),
                                0.01, help="Unstable equilibrium")
    with c2:
        r = st.slider("r (reaction rate)", 0.1, 3.0,
                       float(np.clip(gp.get("r", 1.0), 0.1, 3.0)),
                       0.1, help="Speed of local dynamics")
        n_years = st.slider("Forecast horizon", 5, 25, 11, 1)

    n_kreise = st.slider("Synthetic Kreise", 20, 100, 50, 10)

    if st.button("🚀 Run Sensitivity Analysis", type="primary"):
        with st.spinner("Running parameter sweeps..."):
            _run_sensitivity_analysis(D, theta_crit, r, n_years, n_kreise, gp)


def _run_sensitivity_analysis(D, theta_crit, r, n_years, n_kreise, gp):
    """Full sensitivity: θ_crit sweep, D sweep, 2D heatmap."""
    from csre.dss.models.bistable_rd import BistableReactionDiffusion
    from csre.dss.spatial.graph import build_synthetic_graph
    from csre.dss.base import Scenario, SystemState, KreisState, ModelParameters, ModelScope

    graph = build_synthetic_graph(n=n_kreise)
    rng = np.random.RandomState(42)
    kreise = {}
    for ags in graph.ags_codes:
        x, y = graph.coords[ags]
        base = 0.3 + 0.5 * x + rng.normal(0, 0.05)
        if x < 0.3 and y < 0.3:
            base = 0.15 + rng.normal(0, 0.03)
        kreise[ags] = KreisState(ags_code=ags, year=2024,
                                  theta_c=float(np.clip(base, 0.02, 0.98)))
    state = SystemState(year=2024, kreise=kreise,
                        adjacency=graph.adjacency, ags_index=graph.ags_codes)
    rd = BistableReactionDiffusion(graph=graph)

    theta_r = gp.get("theta_r", 0.05)
    theta_s = gp.get("theta_s", 0.95)

    # ── 1. θ_crit sweep ───────────────────────────────────────
    st.subheader("📊 θ_crit Sensitivity Sweep")
    crit_values = np.arange(0.15, 0.56, 0.05)
    sweep = []
    for tc in crit_values:
        params = ModelParameters(
            model_name="bistable_rd", scope=ModelScope.SPATIAL,
            global_params={"D": D, "r": r, "theta_r": theta_r, "theta_s": theta_s,
                           "theta_crit": float(tc), "K_s": 1.0, "n_vg": 2.0,
                           "use_vg_diffusion": 1.0},
        )
        result = rd.forecast(state, Scenario(name="sweep", t_start=2024,
                                              t_end=2024 + n_years, dt=1.0), params)
        final = result.states[-1].to_vector("theta_c")
        sweep.append({"theta_crit": tc, "mean_theta": np.mean(final),
                       "frac_depleted": np.mean(final < tc), "min_theta": np.min(final)})
    df_sw = pd.DataFrame(sweep)

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Scatter(x=df_sw["theta_crit"], y=df_sw["mean_theta"],
                              mode="lines+markers", name="Mean θ (final)",
                              line=dict(color="#52B788", width=3)), secondary_y=False)
    fig.add_trace(go.Scatter(x=df_sw["theta_crit"], y=df_sw["frac_depleted"],
                              mode="lines+markers", name="Fraction Depleted",
                              line=dict(color="#E63946", width=3, dash="dash")),
                  secondary_y=True)
    fig.add_vline(x=theta_crit, line_dash="dot", line_color="#6C757D",
                  annotation_text=f"θ_crit={theta_crit:.2f}")
    fig.update_layout(xaxis_title="θ_crit", template="plotly_white", height=420)
    fig.update_yaxes(title_text="Mean θ", range=[0, 1], secondary_y=False)
    fig.update_yaxes(title_text="Fraction Depleted", range=[0, 1], secondary_y=True)
    st.plotly_chart(fig, use_container_width=True)

    # ── 2. Wave speed curve ────────────────────────────────────
    st.subheader("🌊 Wave Speed vs θ_crit")
    df_sw["wave_speed"] = np.sqrt(D * r / 2) * (theta_s + theta_r - 2 * df_sw["theta_crit"])

    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=df_sw["theta_crit"], y=df_sw["wave_speed"],
                               mode="lines+markers",
                               line=dict(color="#3D85C6", width=3)))
    fig2.add_hline(y=0, line_dash="dash", line_color="black")
    fig2.add_vline(x=theta_crit, line_dash="dot", line_color="#6C757D")
    fig2.add_annotation(x=0.2, y=df_sw["wave_speed"].max() * 0.7,
                         text="← Recovery", showarrow=False,
                         font=dict(color="#52B788", size=14))
    fig2.add_annotation(x=0.50, y=df_sw["wave_speed"].min() * 0.7,
                         text="Depletion →", showarrow=False,
                         font=dict(color="#E63946", size=14))
    fig2.update_layout(xaxis_title="θ_crit", yaxis_title="Wave Speed (c)",
                       template="plotly_white", height=350)
    st.plotly_chart(fig2, use_container_width=True)

    # ── 3. D × θ_crit heatmap ─────────────────────────────────
    st.subheader("🔥 D × θ_crit Phase Diagram")
    d_vals = np.linspace(0.001, 0.3, 12)
    tc_vals = np.linspace(0.15, 0.55, 12)
    Z_speed = np.zeros((len(tc_vals), len(d_vals)))
    for i, tc in enumerate(tc_vals):
        for j, d in enumerate(d_vals):
            Z_speed[i, j] = np.sqrt(d * r / 2) * (theta_s + theta_r - 2 * tc)

    fig3 = go.Figure(go.Heatmap(
        x=np.round(d_vals, 3), y=np.round(tc_vals, 3), z=Z_speed,
        colorscale="RdYlGn", zmid=0,
        colorbar=dict(title="Wave Speed"),
        hovertemplate="D=%{x:.3f}, θ_crit=%{y:.2f}<br>Speed=%{z:.4f}<extra></extra>",
    ))
    # Mark current position
    fig3.add_trace(go.Scatter(
        x=[D], y=[theta_crit], mode="markers",
        marker=dict(size=14, color="black", symbol="x"),
        name="Current", showlegend=False,
    ))
    fig3.update_layout(xaxis_title="D (diffusion)", yaxis_title="θ_crit",
                       template="plotly_white", height=450)
    st.plotly_chart(fig3, use_container_width=True)
    st.caption("Green = recovery wave (civic capacity spreads across districts). "
               "Red = depletion wave (civic decline is contagious). "
               "The boundary where color shifts from green to red is the Maxwell point — "
               "the critical combination of D and θ_crit where the system is balanced. "
               "Black × = current calibrated position from historical data.")


# ═══════════════════════════════════════════════════════════════════════
# PAGE 5: KREIS DRILL-DOWN
# ═══════════════════════════════════════════════════════════════════════

def render_dss_kreis_drilldown(run_query):
    """Per-Kreis trajectory explorer with historical + forecast."""
    st.markdown("# 🔍 DSS — Kreis Drill-Down")
    st.markdown(
        "Select any district to see its full story: historical civic capacity, "
        "how it's expected to evolve under each scenario, and its current "
        "resilience profile. The solid line is observed data; dashed lines are "
        "model forecasts."
    )

    with st.expander("📖 Reading the trajectory"):
        st.markdown("""
        **Solid black line** — Historical observed θ from the Democratic Resilience Index,
        computed from real indicator data (INKAR, elections, V-Dem, etc.).

        **Dashed colored lines** — Model forecasts under each scenario, starting from
        the last observed year. The gap between scenarios shows how much policy
        choices matter for this specific Kreis.

        **Status at final year** — "Healthy" means θ > θ_crit (above the tipping point);
        "Depleted" means θ < θ_crit (caught in the depletion trap).

        **Margin** — Distance from θ_crit. Positive = safely above. Negative = below.
        A margin near zero means the Kreis is precarious — small shocks could tip it.

        **Layer scores** — Surface, Percolation, and Deep layers from the Aquifer Model.
        If a layer score is particularly low, it indicates where the vulnerability lies
        (e.g., low Deep score = structural problems like inequality or demographics).
        """)

    df_runs = _load_forecast_runs(run_query)
    if df_runs.empty:
        st.warning("No forecast runs found.")
        return

    gp = _get_calibrated_params(run_query)
    theta_crit = gp.get("theta_crit", 0.35)

    run_ids = _get_latest_run_ids(df_runs)
    df_traj = _load_forecast_trajectories(run_query, run_ids)
    if df_traj.empty:
        return

    # Build Kreis selector
    kreis_options = (df_traj[["ags_code", "kreis_name", "bundesland"]]
                     .drop_duplicates()
                     .sort_values("kreis_name"))
    kreis_options["label"] = (kreis_options["kreis_name"].fillna("") + " (" +
                               kreis_options["ags_code"] + ", " +
                               kreis_options["bundesland"].fillna("") + ")")

    selected_label = st.selectbox("Select Kreis", kreis_options["label"].tolist(),
                                   key="kreis_dd")
    sel_row = kreis_options[kreis_options["label"] == selected_label].iloc[0]
    ags = sel_row["ags_code"]
    kreis_name = sel_row["kreis_name"]

    st.markdown(f"### {kreis_name} ({ags})")

    # ── Historical + Forecast trajectory ───────────────────────
    df_hist_k = _load_historical_theta_by_kreis(run_query, ags)

    fig = go.Figure()

    # Historical
    if not df_hist_k.empty:
        fig.add_trace(go.Scatter(
            x=df_hist_k["year"], y=df_hist_k["theta_c"],
            mode="lines+markers", name="Observed θ",
            line=dict(color="#333", width=3), marker=dict(size=5),
        ))

    # Forecast per scenario
    for scen in df_traj["scenario_name"].unique():
        sdf = df_traj[(df_traj["ags_code"] == ags) &
                       (df_traj["scenario_name"] == scen)].sort_values("forecast_year")
        if not sdf.empty:
            fig.add_trace(go.Scatter(
                x=sdf["forecast_year"], y=sdf["theta_c"],
                mode="lines+markers", name=_friendly(scen),
                line=dict(color=_sc(scen), width=2, dash="dash"),
                marker=dict(size=4),
            ))

    fig.add_hline(y=theta_crit, line_dash="dot", line_color="#E63946",
                  annotation_text=f"θ_crit = {theta_crit:.3f}")
    fig.update_layout(
        yaxis_title="Civic Saturation (θ)", xaxis_title="Year",
        yaxis=dict(range=[0, 1.05]), template="plotly_white", height=450,
        legend=dict(orientation="h", yanchor="bottom", y=1.02,
                    xanchor="center", x=0.5),
    )
    st.plotly_chart(fig, use_container_width=True)

    # ── Layer breakdown (historical) ───────────────────────────
    if not df_hist_k.empty and "surface_score" in df_hist_k.columns:
        has_layers = (df_hist_k[["surface_score", "percolation_score", "deep_score"]]
                      .notna().any().any())
        if has_layers:
            st.divider()
            st.subheader("🏗️ Layer Scores (Historical)")

            layer_colors = {"surface_score": "#3D85C6",
                            "percolation_score": "#E07A5F",
                            "deep_score": "#52B788"}
            layer_names = {"surface_score": "Surface",
                           "percolation_score": "Percolation",
                           "deep_score": "Deep"}
            fig_l = go.Figure()
            for col, color in layer_colors.items():
                if df_hist_k[col].notna().any():
                    fig_l.add_trace(go.Scatter(
                        x=df_hist_k["year"], y=df_hist_k[col],
                        mode="lines+markers", name=layer_names[col],
                        line=dict(color=color, width=2),
                    ))
            fig_l.update_layout(yaxis_title="Layer Score", xaxis_title="Year",
                                yaxis=dict(range=[0, 1.05]),
                                template="plotly_white", height=350)
            st.plotly_chart(fig_l, use_container_width=True)

    # ── Cross-reference with DRI/CEI ───────────────────────────
    df_snap = _load_resilience_snapshot(run_query)
    if not df_snap.empty:
        snap_row = df_snap[df_snap["ags_code"] == ags]
        if not snap_row.empty:
            snap = snap_row.iloc[0]
            st.divider()
            st.subheader("📋 Current Resilience Profile")
            c1, c2, c3, c4, c5 = st.columns(5)
            _fmt = lambda v: f"{v:.3f}" if pd.notna(v) else "—"
            c1.metric("DRI (overall)", _fmt(snap.get('dri_score')))
            c2.metric("Surface", _fmt(snap.get('surface_score')))
            c3.metric("Percolation", _fmt(snap.get('percolation_score')))
            c4.metric("Deep", _fmt(snap.get('deep_score')))
            c5.metric("CEI", _fmt(snap.get('cei_score')))

    # ── Scenario outcome for this Kreis ────────────────────────
    st.divider()
    st.subheader("📊 Scenario Outcomes at Final Year")
    final_year = df_traj["forecast_year"].max()

    outcomes = []
    for scen in df_traj["scenario_name"].unique():
        sdf = df_traj[(df_traj["ags_code"] == ags) &
                       (df_traj["scenario_name"] == scen) &
                       (df_traj["forecast_year"] == final_year)]
        if not sdf.empty:
            theta = sdf["theta_c"].values[0]
            outcomes.append({"Scenario": _friendly(scen), "θ (final)": theta,
                             "Status": "✅ Healthy" if theta >= theta_crit else "⚠️ Depleted",
                             "Margin": theta - theta_crit})

    if outcomes:
        df_out = pd.DataFrame(outcomes)
        st.dataframe(df_out.style.format({"θ (final)": "{:.3f}", "Margin": "{:+.3f}"}),
                     use_container_width=True, hide_index=True)


# ═══════════════════════════════════════════════════════════════════════
# PAGE 6: PROXEMICS — Spatial Opportunity & κ Diffusion Modifier
# ═══════════════════════════════════════════════════════════════════════

# Component display config: (db_col, label, colorscale, reverse, help_text)
_KAPPA_COMPONENTS = [
    ("kappa_accessibility", "κ — Civic Accessibility",  "RdYlGn", False,
     "Higher = shorter walking distance to civic venues (community centres, "
     "libraries, Vereinslokale, markets). Reference: 2 km = κ 1.0. "
     "Exponential decay beyond reference."),
    ("kappa_public_space",  "κ — Public Space per Capita", "RdYlGn", False,
     "Higher = more publicly accessible open space (parks, Marktplätze, "
     "pedestrian zones) per 1,000 inhabitants. WHO reference: 9 ha/1,000."),
    ("kappa_density",       "κ — Density Optimality",   "RdYlGn", False,
     "Tent function peaked at 1,500 pop/km². Both rural isolation "
     "(co-presence deficit) and extreme urban crowding (behavioral sink) "
     "suppress civic signal propagation."),
    ("kappa_mixed_use",     "κ — Land-Use Mixing",      "RdYlGn", False,
     "Normalised Shannon entropy of OSM land-use classes. "
     "High = socio-petal mixed-use environment; low = socio-fugal "
     "homogeneous zoning."),
]

_RAW_COMPONENTS = [
    ("civic_accessibility_km",   "Civic Accessibility (km)",      "RdYlGn", True,
     "Mean network walking distance to nearest civic venue. Lower = better."),
    ("public_space_ha_per_1000", "Public Space (ha / 1,000 pop)", "Greens",  False,
     "Open gathering space per 1,000 inhabitants."),
    ("mixed_use_index",          "Mixed-Use Index (0–1)",          "Viridis",  False,
     "Shannon entropy of land-use polygon classes, normalised to [0, 1]."),
    ("pop_density_per_km2",      "Population Density (pop/km²)",   "Blues",  False,
     "INKAR population density — feeds the optimality tent function."),
]

_COMP_COLORS = {
    "kappa_accessibility": "#3D85C6",
    "kappa_public_space":  "#52B788",
    "kappa_density":       "#E07A5F",
    "kappa_mixed_use":     "#8E44AD",
    "kappa":               "#1B4332",
}


def _proxemic_not_ready():
    """Shared empty-state block for when OSM ingestion hasn't run yet."""
    st.info(
        "Proxemic indicators not yet ingested. Run Phase 5:\n\n"
        "```bash\n"
        "# Apply schema migration (one-time)\n"
        "psql -d democratic_resilience -f sql/006_proxemics_fix.sql\n\n"
        "# Single Kreis smoke test\n"
        "python -m csre.ingestion.osm_proxemics --ags 05315 --dry-run\n\n"
        "# Full ingest (use a local Overpass mirror)\n"
        "python -m csre.ingestion.osm_proxemics --pause 15\n"
        "```\n\n"
        "Once data is present, run the κ computation:\n\n"
        "```bash\n"
        "python csre/dss/models/proxemic_diffusion.py --recompute\n"
        "```"
    )


def render_dss_proxemics(run_query):
    """
    Page 6 — Proxemics: spatial opportunity indicators and the κ diffusion modifier.

    Three tabs:
      1. κ Map          — per-Kreis proxemic conductivity choropleth + rankings
      2. Component Analysis — four κ components + raw indicators + correlations
      3. D_eff vs D     — theoretical and synthetic comparison of homogeneous
                          vs proxemic-weighted diffusion
    """
    st.markdown("# 🏙️ Proxemics — Spatial Opportunity & Diffusion Modifier")
    st.markdown(
        "Hall's (1963) proxemics holds that civic interaction depends on physical "
        "co-presence opportunity — the spatial arrangement of gathering venues, "
        "open public space, and mixed land-use that enables accidental encounters. "
        "This page maps three OSM-derived spatial indicators across German Kreise "
        "and shows how they modify the diffusion coefficient **D** in the bistable "
        "reaction-diffusion model."
    )

    with st.expander("📖 Theoretical background"):
        st.markdown("""
        **Why proxemics?**
        Hall identified four distance zones (intimate, personal, social, public)
        governing interaction quality. At the district level the key insight is that
        **socio-petal spaces** — environments that naturally draw people together
        (Marktplätze, mixed-use streets, parks, community halls) — create the
        substrate for civic bridging interactions. **Socio-fugal spaces** (car-dependent
        mono-use suburbs, isolated rural settlements) suppress them.

        **The κ modifier: D_eff(i) = D_base × κ(i)**
        In the bistable reaction-diffusion model, D controls how strongly civic
        dynamics spread between neighbouring Kreise. A Kreis with high civic
        venue density, generous public open space, and a diverse land-use mix
        produces and receives civic signals more readily → higher κ → higher
        effective diffusivity. Rural-isolated or mono-use Kreise have κ < 1,
        suppressing their contribution to regional diffusion.

        **Behavioral sink** (Calhoun, 1962 via Hall): extreme density without
        adequate gathering space produces social pathology. The density optimality
        component uses a tent function peaked at ~1,500 pop/km² to capture this
        non-linear relationship.

        **Formulation:** κ(i) is the weighted geometric mean of four components,
        constrained to [0.2, 1.5]:

        `κ = access^0.35 × space^0.25 × density^0.25 × mix^0.15`

        All components computed from OpenStreetMap via Overpass API (ODbL 1.0).
        """)

    tab1, tab2, tab3 = st.tabs(
        ["🗺️ κ Map", "🔬 Component Analysis", "⚡ D_eff vs D Comparison"]
    )

    # ── shared data ───────────────────────────────────────────────────
    df_kappa = _load_proxemic_kappa(run_query)
    df_raw   = _load_proxemic_indicators(run_query)
    geojson  = _load_kreis_geojson(run_query)
    gp       = _get_calibrated_params(run_query)

    # ═══════════════════════════════════════════════════════════════
    # TAB 1: κ MAP
    # ═══════════════════════════════════════════════════════════════
    with tab1:
        if df_kappa.empty:
            _proxemic_not_ready()
        else:
            # ── Summary metrics ────────────────────────────────────
            st.subheader("📊 κ Distribution")

            k = df_kappa["kappa"].dropna()
            n_enhanced   = int((k > 1.1).sum())
            n_suppressed = int((k < 0.8).sum())
            n_neutral    = len(k) - n_enhanced - n_suppressed

            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Kreise with κ data", len(k))
            c2.metric("Mean κ", f"{k.mean():.3f}",
                      help="Near 1.0 = calibrated baseline")
            c3.metric("Enhanced (κ > 1.1)",   f"{n_enhanced}",
                      delta=f"{n_enhanced/len(k):.0%}",
                      delta_color="normal")
            c4.metric("Suppressed (κ < 0.8)", f"{n_suppressed}",
                      delta=f"{n_suppressed/len(k):.0%}",
                      delta_color="inverse")
            c5.metric("Std κ", f"{k.std():.3f}")

            # ── κ choropleth ───────────────────────────────────────
            st.divider()
            st.subheader("Proxemic Conductivity κ(i) — Germany")
            st.caption(
                "Green Kreise have strong spatial co-presence opportunity "
                "(κ > 1 → civic signals propagate more readily). "
                "Red Kreise are spatially isolated or mono-use "
                "(κ < 1 → diffusion suppressed)."
            )
            fig_kappa = _make_choropleth(
                geojson, df_kappa, "kappa",
                "Proxemic Conductivity κ(i)",
                colorscale="RdYlGn",
                zmin=0.5, zmax=1.4,
                value_label="κ",
                height=540,
            )
            st.plotly_chart(fig_kappa, use_container_width=True)

            # ── Distribution histogram ─────────────────────────────
            st.divider()
            st.subheader("κ Distribution")
            fig_hist = go.Figure()
            fig_hist.add_trace(go.Histogram(
                x=df_kappa["kappa"].dropna(),
                nbinsx=40,
                marker_color="#52B788",
                opacity=0.75,
                name="κ",
            ))
            fig_hist.add_vline(x=1.0, line_dash="dash", line_color="#333",
                               annotation_text="κ = 1 (baseline)",
                               annotation_position="top right")
            fig_hist.add_vline(x=k.mean(), line_dash="dot", line_color="#1B4332",
                               annotation_text=f"mean = {k.mean():.3f}",
                               annotation_position="top left")
            fig_hist.update_layout(
                xaxis_title="κ (proxemic conductivity modifier)",
                yaxis_title="Number of Kreise",
                template="plotly_white",
                height=320,
                showlegend=False,
            )
            st.plotly_chart(fig_hist, use_container_width=True)

            # East / West decomposition
            if "land_ags" in df_kappa.columns:
                df_kappa["region_group"] = df_kappa["land_ags"].apply(
                    lambda x: "East" if str(x) in EAST_AGS else "West"
                )
                ew_k = df_kappa.groupby("region_group")["kappa"].describe()
                st.caption(
                    f"**East** — mean κ = {ew_k.loc['East', 'mean']:.3f}, "
                    f"n = {int(ew_k.loc['East', 'count'])}"
                    f"  ·  "
                    f"**West** — mean κ = {ew_k.loc['West', 'mean']:.3f}, "
                    f"n = {int(ew_k.loc['West', 'count'])}"
                    if "East" in ew_k.index and "West" in ew_k.index else ""
                )

            # ── Top / bottom rankings ─────────────────────────────
            st.divider()
            t_col, b_col = st.columns(2)
            with t_col:
                st.markdown("**Most Enhanced — highest κ**")
                top = df_kappa.nlargest(12, "kappa")[
                    ["ags_code", "kreis_name", "kappa",
                     "kappa_accessibility", "kappa_public_space",
                     "kappa_density", "kappa_mixed_use"]
                ].copy()
                top.columns = ["AGS", "Kreis", "κ",
                                "Access", "Space", "Density", "Mix"]
                st.dataframe(
                    top.style.format({c: "{:.3f}" for c in
                                      ["κ", "Access", "Space", "Density", "Mix"]}),
                    use_container_width=True, hide_index=True,
                )
            with b_col:
                st.markdown("**Most Suppressed — lowest κ**")
                bot = df_kappa.nsmallest(12, "kappa")[
                    ["ags_code", "kreis_name", "kappa",
                     "kappa_accessibility", "kappa_public_space",
                     "kappa_density", "kappa_mixed_use"]
                ].copy()
                bot.columns = ["AGS", "Kreis", "κ",
                                "Access", "Space", "Density", "Mix"]
                st.dataframe(
                    bot.style.format({c: "{:.3f}" for c in
                                      ["κ", "Access", "Space", "Density", "Mix"]}),
                    use_container_width=True, hide_index=True,
                )

    # ═══════════════════════════════════════════════════════════════
    # TAB 2: COMPONENT ANALYSIS
    # ═══════════════════════════════════════════════════════════════
    with tab2:
        if df_kappa.empty and df_raw.empty:
            _proxemic_not_ready()
        else:
            # ── κ component choropleths ────────────────────────────
            st.subheader("Four κ Components")
            st.caption(
                "Each component shows its contribution to the overall κ modifier. "
                "Click a map title for the component description."
            )

            comp_cols = st.columns(2)
            for idx, (col, label, cs, rev, help_txt) in enumerate(_KAPPA_COMPONENTS):
                if df_kappa.empty or col not in df_kappa.columns:
                    continue
                with comp_cols[idx % 2]:
                    with st.expander(label, expanded=True):
                        fig_c = _make_choropleth(
                            geojson,
                            df_kappa[["ags_code", "kreis_name", col]].rename(
                                columns={"kreis_name": "region_name"}
                            ),
                            col, label,
                            colorscale=cs, reverse_scale=rev,
                            zmin=0.5, zmax=1.3,
                            value_label="κ component",
                            height=380,
                        )
                        st.plotly_chart(fig_c, use_container_width=True)
                        st.caption(help_txt)

            # ── Raw OSM indicator maps ─────────────────────────────
            if not df_raw.empty:
                st.divider()
                st.subheader("Raw OSM Indicators")
                raw_cols = st.columns(2)
                for idx, (col, label, cs, rev, help_txt) in enumerate(_RAW_COMPONENTS):
                    if col not in df_raw.columns:
                        continue
                    df_plot = df_raw[["ags_code", "kreis_name", col]].dropna(
                        subset=[col]
                    ).rename(columns={"kreis_name": "region_name"})
                    if df_plot.empty:
                        continue
                    with raw_cols[idx % 2]:
                        with st.expander(label, expanded=True):
                            fig_r = _make_choropleth(
                                geojson, df_plot, col, label,
                                colorscale=cs, reverse_scale=rev,
                                value_label=label, height=380,
                            )
                            st.plotly_chart(fig_r, use_container_width=True)
                            st.caption(help_txt)

            # ── Correlation matrix ─────────────────────────────────
            st.divider()
            st.subheader("Component Correlation Matrix")
            st.caption(
                "Low correlations between components confirm that each "
                "captures a distinct spatial facet — supporting the "
                "formative-construct interpretation of the Bridging Capital dimension."
            )

            corr_cols = [c for c, *_ in _KAPPA_COMPONENTS
                         if not df_kappa.empty and c in df_kappa.columns]
            if len(corr_cols) >= 2:
                corr_df = df_kappa[corr_cols].dropna()
                if len(corr_df) > 5:
                    corr_mat = corr_df.corr()
                    short_labels = ["Access", "Space", "Density", "Mix"][:len(corr_cols)]
                    fig_corr = go.Figure(go.Heatmap(
                        z=corr_mat.values,
                        x=short_labels, y=short_labels,
                        colorscale="RdYlGn",
                        zmid=0, zmin=-1, zmax=1,
                        text=np.round(corr_mat.values, 2),
                        texttemplate="%{text}",
                        colorbar=dict(title="r", thickness=12),
                        hovertemplate="%{x} × %{y}: %{z:.3f}<extra></extra>",
                    ))
                    fig_corr.update_layout(
                        height=350,
                        template="plotly_white",
                        margin=dict(l=60, r=20, t=20, b=60),
                    )
                    st.plotly_chart(fig_corr, use_container_width=True)

            # ── κ vs CEI scatter ───────────────────────────────────
            df_snap = _load_resilience_snapshot(run_query)
            if not df_kappa.empty and not df_snap.empty:
                merged = df_kappa.merge(
                    df_snap[["ags_code", "dri_score", "cei_score"]],
                    on="ags_code", how="inner"
                )
                if not merged.empty and "cei_score" in merged.columns:
                    has_cei = merged["cei_score"].notna().sum() > 10
                    has_dri = merged["dri_score"].notna().sum() > 10
                    if has_cei or has_dri:
                        st.divider()
                        st.subheader("κ vs Resilience Index")
                        score_col = "cei_score" if has_cei else "dri_score"
                        score_label = "CEI Score" if has_cei else "DRI Score"

                        fig_sc = go.Figure()
                        fig_sc.add_trace(go.Scatter(
                            x=merged["kappa"],
                            y=merged[score_col],
                            mode="markers",
                            marker=dict(
                                size=6,
                                color=merged["kappa"],
                                colorscale="RdYlGn",
                                showscale=True,
                                colorbar=dict(title="κ", thickness=12),
                                opacity=0.65,
                            ),
                            text=merged.get("kreis_name", merged["ags_code"]),
                            hovertemplate=(
                                "<b>%{text}</b><br>"
                                "κ = %{x:.3f}<br>"
                                f"{score_label} = " + "%{y:.3f}"
                                "<extra></extra>"
                            ),
                        ))
                        # Trend line
                        valid = merged[["kappa", score_col]].dropna()
                        if len(valid) > 5:
                            z = np.polyfit(valid["kappa"], valid[score_col], 1)
                            x_range = np.linspace(valid["kappa"].min(),
                                                   valid["kappa"].max(), 50)
                            fig_sc.add_trace(go.Scatter(
                                x=x_range, y=np.polyval(z, x_range),
                                mode="lines",
                                line=dict(color="#333", width=2, dash="dash"),
                                name="OLS trend",
                                showlegend=False,
                            ))
                            r_val = np.corrcoef(valid["kappa"],
                                                valid[score_col])[0, 1]
                            st.caption(f"Pearson r = {r_val:.3f}  "
                                       f"(κ vs {score_label}, n = {len(valid)})")

                        fig_sc.update_layout(
                            xaxis_title="κ (proxemic conductivity)",
                            yaxis_title=score_label,
                            template="plotly_white", height=400,
                            showlegend=False,
                        )
                        st.plotly_chart(fig_sc, use_container_width=True)

    # ═══════════════════════════════════════════════════════════════
    # TAB 3: D_eff vs D COMPARISON
    # ═══════════════════════════════════════════════════════════════
    with tab3:
        st.subheader("⚡ Proxemic D_eff vs Homogeneous D")
        st.markdown(
            "The proxemic modifier replaces the scalar diffusion coefficient D with "
            "a per-Kreis vector **D_eff(i) = D_base × κ(i)**. This tab shows "
            "the spatial distribution of effective diffusivity and uses a synthetic "
            "50-node simulation to quantify the model-level difference."
        )

        D_base = float(gp.get("D", 0.05))
        theta_crit = float(gp.get("theta_crit", 0.35))
        theta_r    = float(gp.get("theta_r", 0.05))
        theta_s    = float(gp.get("theta_s", 0.95))
        r_rate     = float(gp.get("r", 1.0))

        # ── Effective D choropleth (if κ data present) ─────────────
        if not df_kappa.empty:
            df_deff = df_kappa[["ags_code", "kreis_name", "kappa"]].copy()
            df_deff["D_eff"] = D_base * df_deff["kappa"]

            st.markdown(f"**Calibrated D_base = {D_base:.4f}**")

            d_col, k_col = st.columns(2)
            with d_col:
                fig_deff = _make_choropleth(
                    geojson, df_deff, "D_eff",
                    "Effective Diffusivity D_eff(i) = D_base × κ(i)",
                    colorscale="Blues",
                    value_label="D_eff",
                    height=420,
                )
                st.plotly_chart(fig_deff, use_container_width=True)
            with k_col:
                d = df_deff["D_eff"].dropna()
                fig_deff_hist = go.Figure()
                fig_deff_hist.add_trace(go.Histogram(
                    x=d, nbinsx=35,
                    marker_color="#3D85C6", opacity=0.75,
                ))
                fig_deff_hist.add_vline(
                    x=D_base, line_dash="dash", line_color="#E63946",
                    annotation_text=f"D_base = {D_base:.4f}",
                    annotation_position="top right",
                )
                fig_deff_hist.update_layout(
                    xaxis_title="D_eff(i)",
                    yaxis_title="Kreise",
                    template="plotly_white", height=320,
                    showlegend=False,
                )
                st.plotly_chart(fig_deff_hist, use_container_width=True)
                st.caption(
                    f"D_eff range: [{d.min():.4f}, {d.max():.4f}]  ·  "
                    f"Mean: {d.mean():.4f}  ·  "
                    f"Enhancement ratio: {d.max()/D_base:.2f}× / "
                    f"{d.min()/D_base:.2f}×"
                )
        else:
            st.info("No κ data yet — run Phase 5 ingestion to see D_eff map.")

        # ── Synthetic simulation comparison ────────────────────────
        st.divider()
        st.subheader("🧪 Synthetic Simulation: Homogeneous D vs Proxemic D_eff")
        st.caption(
            "50-node synthetic Kreis graph. Half nodes initialised below θ_crit "
            "(depletion zone), half above. The proxemic model assigns κ drawn "
            "from the empirical κ distribution (or uniform [0.6, 1.4] if no data). "
            "Both models run for 20 time steps."
        )

        col_params = st.columns(3)
        with col_params[0]:
            sim_D = st.slider("D_base", 0.01, 0.20,
                               float(np.clip(D_base, 0.01, 0.20)),
                               0.005, format="%.3f",
                               key="prox_D")
        with col_params[1]:
            sim_tc = st.slider("θ_crit", 0.20, 0.55,
                                float(np.clip(theta_crit, 0.20, 0.55)),
                                0.01, key="prox_tc")
        with col_params[2]:
            sim_steps = st.slider("Time steps", 5, 40, 20, 5,
                                   key="prox_steps")

        if st.button("▶ Run Synthetic Comparison", type="primary",
                      key="prox_run"):
            with st.spinner("Simulating..."):
                _run_proxemic_simulation(
                    sim_D, sim_tc, theta_r, theta_s, r_rate,
                    sim_steps, df_kappa
                )
        else:
            st.info("Adjust parameters above and press **▶ Run Synthetic Comparison**.")


def _run_proxemic_simulation(D_base, theta_crit, theta_r, theta_s, r,
                              n_steps, df_kappa):
    """
    Lightweight Euler integration comparing homogeneous D vs proxemic D_eff
    on a synthetic 50-node ring graph.  No external DSS imports needed.
    """
    rng = np.random.RandomState(42)
    n = 50

    # ── Ring graph Laplacian ──────────────────────────────────────
    L = np.zeros((n, n))
    for i in range(n):
        L[i, i]           =  2
        L[i, (i + 1) % n] = -1
        L[i, (i - 1) % n] = -1

    # ── Initial state: half above, half below θ_crit ──────────────
    theta0 = np.where(
        np.arange(n) < n // 2,
        theta_crit - 0.10 + rng.normal(0, 0.03, n),   # below
        theta_crit + 0.15 + rng.normal(0, 0.03, n),   # above
    )
    theta0 = np.clip(theta0, 0.02, 0.98)

    # ── κ vector ──────────────────────────────────────────────────
    if not df_kappa.empty and "kappa" in df_kappa.columns:
        k_vals = df_kappa["kappa"].dropna().values
        kappa = rng.choice(k_vals, size=n, replace=True)
    else:
        kappa = rng.uniform(0.6, 1.4, n)

    kappa = np.clip(kappa, 0.2, 1.5)

    # ── Reaction term ─────────────────────────────────────────────
    def reaction(th):
        return r * (th - theta_r) * (theta_s - th) * (th - theta_crit)

    # ── Euler integration ─────────────────────────────────────────
    dt = 0.5
    theta_hom  = theta0.copy()
    theta_prox = theta0.copy()

    mean_hom, mean_prox = [theta0.mean()], [theta0.mean()]
    dep_hom,  dep_prox  = [(theta0 < theta_crit).mean()], \
                           [(theta0 < theta_crit).mean()]

    for _ in range(n_steps):
        # Homogeneous
        dth_hom  = dt * (-D_base * (L @ theta_hom)  + reaction(theta_hom))
        theta_hom  = np.clip(theta_hom  + dth_hom,  0, 1)

        # Proxemic: D_eff(i) = D_base × κ(i)
        dth_prox = dt * (-D_base * kappa * (L @ theta_prox) + reaction(theta_prox))
        theta_prox = np.clip(theta_prox + dth_prox, 0, 1)

        mean_hom.append(theta_hom.mean())
        mean_prox.append(theta_prox.mean())
        dep_hom.append((theta_hom  < theta_crit).mean())
        dep_prox.append((theta_prox < theta_crit).mean())

    steps = np.arange(n_steps + 1)

    # ── Plot 1: mean θ trajectories ───────────────────────────────
    fig1 = go.Figure()
    fig1.add_trace(go.Scatter(
        x=steps, y=mean_hom,
        name="Homogeneous D",
        line=dict(color="#6C757D", width=3),
    ))
    fig1.add_trace(go.Scatter(
        x=steps, y=mean_prox,
        name="Proxemic D_eff",
        line=dict(color="#52B788", width=3, dash="dash"),
    ))
    fig1.add_hline(y=theta_crit, line_dash="dot", line_color="#E63946",
                   annotation_text=f"θ_crit = {theta_crit:.3f}")
    fig1.update_layout(
        title="System-Wide Mean θ: Homogeneous vs Proxemic",
        xaxis_title="Time Step", yaxis_title="Mean θ",
        yaxis=dict(range=[0, 1.05]),
        template="plotly_white", height=380,
        legend=dict(orientation="h", yanchor="bottom",
                    y=1.02, xanchor="center", x=0.5),
    )
    st.plotly_chart(fig1, use_container_width=True)

    # ── Plot 2: depleted fraction ─────────────────────────────────
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(
        x=steps, y=np.array(dep_hom) * 100,
        name="Homogeneous D",
        line=dict(color="#6C757D", width=3),
    ))
    fig2.add_trace(go.Scatter(
        x=steps, y=np.array(dep_prox) * 100,
        name="Proxemic D_eff",
        line=dict(color="#52B788", width=3, dash="dash"),
    ))
    fig2.update_layout(
        title="% Nodes Below θ_crit",
        xaxis_title="Time Step", yaxis_title="% Depleted",
        yaxis=dict(range=[0, 100]),
        template="plotly_white", height=320,
        legend=dict(orientation="h", yanchor="bottom",
                    y=1.02, xanchor="center", x=0.5),
    )
    st.plotly_chart(fig2, use_container_width=True)

    # ── Plot 3: final θ distribution (violin) ─────────────────────
    fig3 = go.Figure()
    fig3.add_trace(go.Violin(
        y=theta_hom, name="Homogeneous D",
        box_visible=True, meanline_visible=True,
        fillcolor="rgba(108,117,125,0.3)",
        line_color="#6C757D",
        points="outliers",
    ))
    fig3.add_trace(go.Violin(
        y=theta_prox, name="Proxemic D_eff",
        box_visible=True, meanline_visible=True,
        fillcolor="rgba(82,183,136,0.3)",
        line_color="#52B788",
        points="outliers",
    ))
    fig3.add_hline(y=theta_crit, line_dash="dot", line_color="#E63946")
    fig3.update_layout(
        title="Final θ Distribution at Last Step",
        yaxis_title="θ", yaxis=dict(range=[0, 1.05]),
        template="plotly_white", height=360,
        legend=dict(orientation="h", yanchor="bottom",
                    y=1.02, xanchor="center", x=0.5),
        violingap=0.3, violinmode="group",
    )
    st.plotly_chart(fig3, use_container_width=True)

    # ── Summary delta metrics ──────────────────────────────────────
    delta_mean = mean_prox[-1] - mean_hom[-1]
    delta_dep  = dep_prox[-1]  - dep_hom[-1]
    kappa_range = f"[{kappa.min():.2f}, {kappa.max():.2f}]"

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Δ Mean θ (proxemic − hom.)",
              f"{delta_mean:+.4f}",
              delta_color="normal")
    c2.metric("Δ Depleted fraction",
              f"{delta_dep:+.1%}",
              delta_color="inverse")
    c3.metric("κ range (synthetic)",  kappa_range)
    c4.metric("Mean κ", f"{kappa.mean():.3f}")

    st.caption(
        "The proxemic model redistributes diffusive coupling: "
        "high-κ Kreise transmit recovery signals more strongly to neighbours, "
        "while low-κ Kreise remain more isolated from regional dynamics. "
        "A positive Δ mean θ indicates that spatial heterogeneity in "
        "civic opportunity accelerates system-wide recovery."
    )


# ═══════════════════════════════════════════════════════════════════════
# PAGE 7: DOCUMENTS
# ═══════════════════════════════════════════════════════════════════════

# Document registry — path relative to project root, with metadata.
# Paths are tried in order; first existing file wins.
_DOCUMENT_REGISTRY = [
    {
        "title": "CSRE Methodology Overview",
        "description": (
            "Concise overview of the CSRE framework: the Aquifer Model, "
            "Civic Elasticity Index, and the bistable reaction-diffusion "
            "model used by the Decision Support System. Includes model "
            "rationale, equations, parameters, and data sources."
        ),
        "paths": ["docs/csre_methodology.html"],
        "icon": "📐",
    },
    {
        "title": "CEI Validation Report",
        "description": (
            "Civic Elasticity Index validation and exploratory data analysis. "
            "Covers indicator coverage, dimension distributions, spatial "
            "patterns, top/bottom Kreise rankings, and data quality checks."
        ),
        "paths": [
            "outputs/cei_validation/cei_report.html",
            "output/cei_validation/cei_report.html",
        ],
        "icon": "✅",
    },
    {
        "title": "CEI Dimension Diagnostics",
        "description": (
            "Detailed diagnostics for each CEI dimension — indicator "
            "availability per Kreis, missing data patterns, and "
            "dimension-level scoring coverage."
        ),
        "paths": [
            "Documents/cei_dimension_diagnostics.md",
            "output/cei_dimension_diagnostics.md",
        ],
        "icon": "🔬",
    },
    {
        "title": "DSS Architecture",
        "description": (
            "Technical documentation of the Decision Support System: "
            "plugin registry, model interface, spatial graph construction, "
            "calibration pipeline, and scenario engine."
        ),
        "paths": ["docs/CSRE_Decision_Support_System.md"],
        "icon": "🏗️",
    },
    {
        "title": "Aquifer Formalization",
        "description": (
            "Mathematical formalization of the Aquifer Model using "
            "Darcy-Richards equations. Maps hydraulic conductivity, "
            "van Genuchten curves, and pressure head onto governance "
            "dynamics."
        ),
        "paths": ["docs/CSRE_Aquifer_Formalization.md"],
        "icon": "📜",
    },
]


def _find_project_root():
    """Walk upward from this file to find the project root (has dashboard.py or run_all.py)."""
    from pathlib import Path
    here = Path(__file__).resolve().parent  # csre/dss/
    for ancestor in [here.parent.parent, here.parent, here]:  # try CSRE/, csre/, csre/dss/
        if (ancestor / "dashboard.py").exists() or (ancestor / "run_all.py").exists():
            return ancestor
    # Fallback: two levels up from csre/dss/
    return here.parent.parent


def _resolve_doc_path(paths: list) -> "Path | None":
    """Return the first existing file path from a list of candidates."""
    from pathlib import Path
    root = _find_project_root()
    for p in paths:
        full = root / p
        if full.exists():
            return full
    return None


def render_dss_documents(run_query):
    """Documents hub — browse and view project documentation inline."""
    st.markdown("# 📄 Documents")
    st.markdown(
        "Reference documentation for the CSRE platform. Select a document "
        "to view it inline, or download the original file."
    )

    from pathlib import Path
    import streamlit.components.v1 as components

    # Build available documents
    available = []
    for doc in _DOCUMENT_REGISTRY:
        resolved = _resolve_doc_path(doc["paths"])
        available.append({**doc, "resolved": resolved})

    found = [d for d in available if d["resolved"] is not None]
    missing = [d for d in available if d["resolved"] is None]

    if not found:
        st.warning(
            "No documents found. Expected locations:\n\n" +
            "\n".join(f"- `{d['paths'][0]}`" for d in available)
        )
        st.info(
            "Generate the CEI report with:\n\n"
            "```bash\npython -m csre.validate_cei --html\n```\n\n"
            "The methodology overview is included in the DSS package under `docs/`."
        )
        return

    # ── Document selector ──────────────────────────────────────
    titles = [f"{d['icon']} {d['title']}" for d in found]
    selected_idx = st.radio(
        "Select document", range(len(found)),
        format_func=lambda i: titles[i],
        horizontal=True if len(found) <= 4 else False,
        key="doc_sel",
    )
    doc = found[selected_idx]
    fpath = doc["resolved"]

    st.caption(doc["description"])

    # ── Render document ────────────────────────────────────────
    suffix = fpath.suffix.lower()

    if suffix == ".html":
        # Read and display inline
        html_content = fpath.read_text(encoding="utf-8", errors="replace")

        # Download button
        col_dl, col_info = st.columns([1, 3])
        with col_dl:
            st.download_button(
                "⬇️ Download HTML",
                data=html_content,
                file_name=fpath.name,
                mime="text/html",
                key=f"dl_{fpath.name}",
            )
        with col_info:
            size_kb = fpath.stat().st_size / 1024
            st.caption(f"`{fpath.name}` · {size_kb:.0f} KB")

        st.divider()

        # Render in iframe component
        components.html(html_content, height=800, scrolling=True)

    elif suffix == ".md":
        md_content = fpath.read_text(encoding="utf-8", errors="replace")

        col_dl, col_info = st.columns([1, 3])
        with col_dl:
            st.download_button(
                "⬇️ Download Markdown",
                data=md_content,
                file_name=fpath.name,
                mime="text/markdown",
                key=f"dl_{fpath.name}",
            )
        with col_info:
            size_kb = fpath.stat().st_size / 1024
            st.caption(f"`{fpath.name}` · {size_kb:.0f} KB")

        st.divider()
        st.markdown(md_content, unsafe_allow_html=True)

    else:
        st.info(f"Preview not available for `{suffix}` files.")
        with open(fpath, "rb") as f:
            st.download_button(
                f"⬇️ Download {fpath.name}",
                data=f.read(),
                file_name=fpath.name,
                key=f"dl_{fpath.name}",
            )

    # ── Show missing docs ──────────────────────────────────────
    if missing:
        with st.expander(f"📋 {len(missing)} document(s) not yet generated"):
            for doc in missing:
                st.markdown(
                    f"**{doc['icon']} {doc['title']}** — `{doc['paths'][0]}`\n\n"
                    f"_{doc['description']}_"
                )
