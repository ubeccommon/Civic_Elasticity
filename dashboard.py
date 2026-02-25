"""
Democratic Resilience Index — Streamlit Dashboard
The Aquifer Model: Surface → Percolation → Deep

Run with: streamlit run dashboard.py
"""
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import psycopg2
from psycopg2.extras import RealDictCursor
from config.settings import DB_CONFIG

# CSRE — Civic Elasticity pages (optional; gracefully skipped if not installed)
try:
    from csre.dashboard_pages import (
        render_elasticity_map,
        render_elasticity_trends,
        render_resilience_vs_elasticity,
        render_elasticity_indicators,
    )
    _HAS_CSRE = True
except ImportError:
    _HAS_CSRE = False

# DSS — Decision Support System pages (optional)
try:
    from csre.dss.dashboard_pages import (
        render_dss_scenarios,
        render_dss_forecast_map,
        render_dss_wave_analysis,
        render_dss_sensitivity,
        render_dss_kreis_drilldown,
        render_dss_documents,
    )
    _HAS_DSS = True
except ImportError:
    _HAS_DSS = False

# EDA — Phase 2 Workstream results (optional; requires migration 007 + load_eda_results.py)
try:
    from eda_dashboard_pages import (
        render_eda_overview,
        render_eda_crisis,
        render_eda_recovery,
        render_eda_phase3,
    )
    _HAS_EDA = True
except ImportError:
    _HAS_EDA = False






# ─── Page Config ──────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Democratic Resilience Index — Germany",
    page_icon="🏛️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─── Color Palette ────────────────────────────────────────────────────────────
COLORS = {
    "surface":     "#E07A5F",  # terracotta
    "percolation": "#3D85C6",  # blue
    "deep":        "#2D6A4F",  # forest green
    "overall":     "#1B1B2F",  # dark navy
    "bg_light":    "#F4F1EA",  # warm paper
    "accent":      "#F2CC8F",  # gold
    "danger":      "#E63946",  # red alert
    "success":     "#52B788",  # green
    "neutral":     "#6C757D",  # grey
    "elasticity":  "#8E44AD",  # purple
}

LAYER_LABELS = {
    "surface": "🌊 Surface — Fast Signals",
    "percolation": "💧 Percolation — Medium Dynamics",
    "deep": "🪨 Deep Aquifer — Structural Foundations",
    "elasticity": "🔄 Elasticity — Civic Regeneration",
}

# ─── Database Helpers ─────────────────────────────────────────────────────────
@st.cache_resource
def get_conn():
    return psycopg2.connect(**DB_CONFIG)


def run_query(sql, params=None):
    """Run a SQL query and return a DataFrame."""
    conn = get_conn()
    try:
        return pd.read_sql(sql, conn, params=params)
    except Exception:
        # Reconnect on stale connection
        conn = psycopg2.connect(**DB_CONFIG)
        return pd.read_sql(sql, conn, params=params)


# ─── Data Loading ─────────────────────────────────────────────────────────────
@st.cache_data(ttl=300)
def load_resilience_index():
    return run_query("""
        SELECT
            observed_date, overall_score,
            surface_score, percolation_score, deep_score
        FROM dri.resilience_index
        WHERE region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
        ORDER BY observed_date
    """)


@st.cache_data(ttl=300)
def load_layer_indices():
    return run_query("""
        SELECT
            li.observed_date, li.layer, li.composite_score,
            li.num_indicators, li.method
        FROM dri.layer_indices li
        WHERE li.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
        ORDER BY li.observed_date
    """)


@st.cache_data(ttl=300)
def load_indicator_scores():
    return run_query("""
        SELECT
            o.observed_date,
            i.indicator_key,
            i.layer,
            i.name AS indicator_name,
            i.direction,
            o.value AS raw_value,
            ns.score AS normalized_score,
            o.confidence_low,
            o.confidence_high
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
        WHERE o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
        ORDER BY i.layer, i.indicator_key, o.observed_date
    """)


@st.cache_data(ttl=300)
def load_election_data():
    return run_query("""
        SELECT
            o.observed_date,
            i.indicator_key,
            o.value
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        WHERE i.source_id = (SELECT id FROM dri.data_sources WHERE source_key = 'bundeswahlleiter')
        ORDER BY o.observed_date, i.indicator_key
    """)


@st.cache_data(ttl=300)
def load_indicator_inventory():
    return run_query("""
        SELECT
            i.layer,
            i.indicator_key,
            i.name,
            i.direction,
            ds.source_key AS source,
            COUNT(o.id) AS observations,
            MIN(o.observed_date) AS earliest,
            MAX(o.observed_date) AS latest
        FROM dri.indicators i
        LEFT JOIN dri.data_sources ds ON ds.id = i.source_id
        LEFT JOIN dri.observations o ON o.indicator_id = i.id
        GROUP BY i.layer, i.indicator_key, i.name, i.direction, ds.source_key
        ORDER BY i.layer, i.indicator_key
    """)


@st.cache_data(ttl=300)
def load_latest_scores():
    """Get the most recent normalized score for each indicator."""
    return run_query("""
        SELECT DISTINCT ON (i.indicator_key)
            i.indicator_key,
            i.layer,
            i.name,
            i.direction,
            o.value AS raw_value,
            ns.score AS normalized_score,
            o.observed_date
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
        WHERE o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
          AND ns.score IS NOT NULL
        ORDER BY i.indicator_key, o.observed_date DESC
    """)


@st.cache_data(ttl=300)
def load_bundesland_geojson():
    """Load Bundesland geometries as GeoJSON for Plotly choropleth."""
    import json as _json
    df = run_query("""
        SELECT
            r.ags_code,
            r.name,
            ST_AsGeoJSON(r.geom) AS geometry
        FROM dri.regions r
        WHERE r.level = 'land' AND r.geom IS NOT NULL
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
def load_bundesland_data(indicator_key: str = None, year: int = None):
    """Load Bundesland-level data for a specific indicator/year."""
    sql = """
        SELECT
            r.ags_code,
            r.name AS region_name,
            i.indicator_key,
            i.layer,
            o.observed_date,
            EXTRACT(YEAR FROM o.observed_date)::int AS year,
            o.value AS raw_value,
            ns.score AS normalized_score
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        JOIN dri.regions r ON r.id = o.region_id
        LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
        WHERE r.level = 'land'
    """
    params = {}
    if indicator_key:
        sql += " AND i.indicator_key = %(indicator_key)s"
        params["indicator_key"] = indicator_key
    if year:
        sql += " AND EXTRACT(YEAR FROM o.observed_date) = %(year)s"
        params["year"] = year
    sql += " ORDER BY r.ags_code, o.observed_date"
    return run_query(sql, params if params else None)


@st.cache_data(ttl=300)
def load_bundesland_resilience():
    """Load resilience indices for all Bundesländer."""
    return run_query("""
        SELECT
            r.ags_code,
            r.name AS region_name,
            ri.observed_date,
            EXTRACT(YEAR FROM ri.observed_date)::int AS year,
            ri.overall_score,
            ri.surface_score,
            ri.percolation_score,
            ri.deep_score
        FROM dri.resilience_index ri
        JOIN dri.regions r ON r.id = ri.region_id
        WHERE r.level = 'land'
        ORDER BY r.ags_code, ri.observed_date
    """)


@st.cache_data(ttl=300)
def load_east_west():
    """Load East-West comparison data."""
    return run_query("""
        SELECT
            CASE
                WHEN r.ags_code IN ('11','12','13','14','15','16') THEN 'East'
                ELSE 'West'
            END AS region_group,
            i.indicator_key,
            i.layer,
            o.observed_date,
            EXTRACT(YEAR FROM o.observed_date)::int AS year,
            AVG(o.value) AS avg_value,
            AVG(ns.score) AS avg_score
        FROM dri.observations o
        JOIN dri.regions r ON r.id = o.region_id
        JOIN dri.indicators i ON i.id = o.indicator_id
        LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
        WHERE r.level = 'land'
        GROUP BY
            CASE WHEN r.ags_code IN ('11','12','13','14','15','16') THEN 'East' ELSE 'West' END,
            i.indicator_key, i.layer, o.observed_date
        ORDER BY o.observed_date
    """)


@st.cache_data(ttl=300)
def load_kreis_geojson():
    """Load Kreis geometries as GeoJSON for Plotly choropleth."""
    import json as _json
    df = run_query("""
        SELECT r.ags_code, r.name, ST_AsGeoJSON(r.geom) AS geometry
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
def load_kreis_indicator_latest(indicator_key: str):
    """Load latest value for a specific indicator across all Kreise."""
    return run_query("""
        SELECT DISTINCT ON (r.ags_code)
            r.ags_code,
            r.name AS region_name,
            r.parent_ags,
            o.value AS raw_value,
            ns.score AS normalized_score,
            o.observed_date
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        JOIN dri.regions r ON r.id = o.region_id
        LEFT JOIN dri.normalized_scores ns ON ns.observation_id = o.id
        WHERE r.level = 'kreis'
          AND i.indicator_key = %(indicator_key)s
        ORDER BY r.ags_code, o.observed_date DESC
    """, {"indicator_key": indicator_key})


@st.cache_data(ttl=300)
def load_kreis_indicators_available():
    """List indicators that have Kreis-level data."""
    return run_query("""
        SELECT DISTINCT i.indicator_key, i.name, i.layer, i.direction,
            COUNT(DISTINCT r.ags_code) AS n_kreise
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        JOIN dri.regions r ON r.id = o.region_id
        WHERE r.level = 'kreis'
        GROUP BY i.indicator_key, i.name, i.layer, i.direction
        ORDER BY i.layer, i.indicator_key
    """)


# ─── Visualization Builders ──────────────────────────────────────────────────

def make_aquifer_chart(df_ri, year_range):
    """Create the main aquifer cross-section chart."""
    df = df_ri.copy()
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    df = df[(df["year"] >= year_range[0]) & (df["year"] <= year_range[1])]

    if df.empty:
        return go.Figure()

    fig = go.Figure()

    # Deep aquifer (bottom)
    if "deep_score" in df.columns and df["deep_score"].notna().any():
        fig.add_trace(go.Scatter(
            x=df["year"], y=df["deep_score"],
            mode="lines+markers",
            name="🪨 Deep Aquifer",
            line=dict(color=COLORS["deep"], width=3),
            marker=dict(size=6),
            fill="tozeroy",
            fillcolor=f"rgba(45,106,79,0.15)",
            hovertemplate="Deep: %{y:.3f}<extra></extra>",
        ))

    # Percolation (middle)
    if "percolation_score" in df.columns and df["percolation_score"].notna().any():
        fig.add_trace(go.Scatter(
            x=df["year"], y=df["percolation_score"],
            mode="lines+markers",
            name="💧 Percolation",
            line=dict(color=COLORS["percolation"], width=3),
            marker=dict(size=6),
            fill="tozeroy",
            fillcolor=f"rgba(61,133,198,0.15)",
            hovertemplate="Percolation: %{y:.3f}<extra></extra>",
        ))

    # Surface (top)
    if "surface_score" in df.columns and df["surface_score"].notna().any():
        fig.add_trace(go.Scatter(
            x=df["year"], y=df["surface_score"],
            mode="lines+markers",
            name="🌊 Surface",
            line=dict(color=COLORS["surface"], width=3),
            marker=dict(size=6),
            fill="tozeroy",
            fillcolor=f"rgba(224,122,95,0.15)",
            hovertemplate="Surface: %{y:.3f}<extra></extra>",
        ))

    # Overall resilience (overlay)
    fig.add_trace(go.Scatter(
        x=df["year"], y=df["overall_score"],
        mode="lines+markers",
        name="⬛ Overall Resilience",
        line=dict(color=COLORS["overall"], width=4, dash="dot"),
        marker=dict(size=8, symbol="diamond"),
        hovertemplate="Overall: %{y:.3f}<extra></extra>",
    ))

    fig.update_layout(
        title=dict(text="Democratic Resilience Index — Aquifer Model", font=dict(size=20)),
        xaxis_title="Year",
        yaxis_title="Resilience Score (0–1)",
        yaxis=dict(range=[0, 1.05]),
        template="plotly_white",
        height=500,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        hovermode="x unified",
    )

    return fig


def make_layer_gauge(score, label, color, subtitle=""):
    """Create a gauge chart for a layer score."""
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=score * 100 if score and not pd.isna(score) else 0,
        number=dict(suffix="%", font=dict(size=28)),
        title=dict(text=f"{label}<br><span style='font-size:11px;color:#888'>{subtitle}</span>",
                   font=dict(size=14)),
        gauge=dict(
            axis=dict(range=[0, 100], tickwidth=1),
            bar=dict(color=color),
            bgcolor="white",
            borderwidth=2,
            bordercolor="#ddd",
            steps=[
                dict(range=[0, 30], color="#FFEBEE"),
                dict(range=[30, 60], color="#FFF8E1"),
                dict(range=[60, 100], color="#E8F5E9"),
            ],
            threshold=dict(
                line=dict(color=COLORS["danger"], width=3),
                thickness=0.75,
                value=30,
            ),
        ),
    ))
    fig.update_layout(
        height=200,
        margin=dict(l=20, r=20, t=60, b=10),
    )
    return fig


def make_indicator_sparklines(df_scores, layer, year_range):
    """Create small multiples for indicators in a layer."""
    df = df_scores.copy()
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    df = df[(df["layer"] == layer) & (df["year"] >= year_range[0]) & (df["year"] <= year_range[1])]

    if df.empty:
        return None

    indicators = df["indicator_key"].unique()
    n_cols = min(3, len(indicators))
    n_rows = (len(indicators) + n_cols - 1) // n_cols

    fig = make_subplots(
        rows=n_rows, cols=n_cols,
        subplot_titles=[k.replace("_", " ").title() for k in indicators],
        vertical_spacing=0.12,
        horizontal_spacing=0.08,
    )

    for idx, ind_key in enumerate(indicators):
        row = idx // n_cols + 1
        col = idx % n_cols + 1
        ind_df = df[df["indicator_key"] == ind_key].sort_values("year")

        if ind_df["normalized_score"].notna().any():
            fig.add_trace(
                go.Scatter(
                    x=ind_df["year"],
                    y=ind_df["normalized_score"],
                    mode="lines+markers",
                    line=dict(color=COLORS[layer], width=2),
                    marker=dict(size=4),
                    name=ind_key,
                    showlegend=False,
                    hovertemplate=f"{ind_key}<br>Score: %{{y:.3f}}<br>Raw: %{{customdata:.2f}}<extra></extra>",
                    customdata=ind_df["raw_value"],
                ),
                row=row, col=col,
            )
            fig.update_yaxes(range=[0, 1.05], row=row, col=col)

    fig.update_layout(
        height=280 * n_rows,
        template="plotly_white",
        showlegend=False,
    )
    return fig


def make_election_chart(df_elections, year_range):
    """Create the election dynamics chart."""
    df = df_elections.copy()
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    df = df[(df["year"] >= year_range[0]) & (df["year"] <= year_range[1])]

    if df.empty:
        return go.Figure()

    fig = make_subplots(
        rows=3, cols=1,
        subplot_titles=["Voter Turnout (%)", "Party Fragmentation (ENPP)",
                        "Extremist Vote Share (%)"],
        shared_xaxes=True,
        vertical_spacing=0.1,
    )

    for i, (key, color, row) in enumerate([
        ("voter_turnout", COLORS["success"], 1),
        ("party_fragmentation", COLORS["percolation"], 2),
        ("extremist_vote_share", COLORS["danger"], 3),
    ]):
        ind_df = df[df["indicator_key"] == key].sort_values("year")
        if not ind_df.empty:
            fig.add_trace(
                go.Bar(
                    x=ind_df["year"],
                    y=ind_df["value"],
                    name=key.replace("_", " ").title(),
                    marker_color=color,
                    text=ind_df["value"].round(1),
                    textposition="outside",
                    hovertemplate="%{y:.1f}<extra></extra>",
                ),
                row=row, col=1,
            )

    fig.update_layout(
        height=650,
        template="plotly_white",
        showlegend=False,
    )
    return fig


def make_vdem_chart(df_scores, year_range):
    """Create V-Dem democracy indices comparison."""
    df = df_scores.copy()
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    df = df[
        (df["indicator_key"].str.startswith("vdem_")) &
        (df["year"] >= year_range[0]) &
        (df["year"] <= year_range[1])
    ]

    if df.empty:
        return go.Figure()

    vdem_colors = {
        "vdem_electoral_democracy": "#1f77b4",
        "vdem_liberal_democracy": "#ff7f0e",
        "vdem_participatory_democracy": "#2ca02c",
        "vdem_deliberative_democracy": "#d62728",
        "vdem_egalitarian_democracy": "#9467bd",
        "vdem_press_freedom": "#8c564b",
    }

    fig = go.Figure()
    for ind_key in df["indicator_key"].unique():
        ind_df = df[df["indicator_key"] == ind_key].sort_values("year")
        label = ind_key.replace("vdem_", "").replace("_", " ").title()

        fig.add_trace(go.Scatter(
            x=ind_df["year"],
            y=ind_df["raw_value"],
            mode="lines+markers",
            name=label,
            line=dict(color=vdem_colors.get(ind_key, "#333"), width=2),
            marker=dict(size=4),
            hovertemplate=f"{label}: %{{y:.3f}}<extra></extra>",
        ))

    fig.update_layout(
        title="V-Dem Democracy Indices — Germany",
        xaxis_title="Year",
        yaxis_title="Index Value (0–1)",
        yaxis=dict(range=[0, 1.05]),
        template="plotly_white",
        height=450,
        legend=dict(orientation="h", yanchor="bottom", y=-0.25, xanchor="center", x=0.5),
        hovermode="x unified",
    )
    return fig


def make_deep_aquifer_chart(df_scores, year_range):
    """Chart for deep aquifer structural indicators."""
    df = df_scores.copy()
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    deep_indicators = ["gini_coefficient", "unemployment_rate", "education_tertiary_share"]
    df = df[
        (df["indicator_key"].isin(deep_indicators)) &
        (df["year"] >= year_range[0]) &
        (df["year"] <= year_range[1])
    ]

    if df.empty:
        return go.Figure()

    fig = make_subplots(
        rows=len(deep_indicators), cols=1,
        subplot_titles=[k.replace("_", " ").title() for k in deep_indicators
                        if k in df["indicator_key"].values],
        shared_xaxes=True,
        vertical_spacing=0.1,
    )

    deep_colors = {
        "gini_coefficient": "#E07A5F",
        "unemployment_rate": "#E63946",
        "education_tertiary_share": "#52B788",
    }

    row = 1
    for ind_key in deep_indicators:
        ind_df = df[df["indicator_key"] == ind_key].sort_values("year")
        if not ind_df.empty:
            fig.add_trace(
                go.Scatter(
                    x=ind_df["year"],
                    y=ind_df["raw_value"],
                    mode="lines+markers",
                    name=ind_key.replace("_", " ").title(),
                    line=dict(color=deep_colors.get(ind_key, COLORS["deep"]), width=2),
                    marker=dict(size=5),
                ),
                row=row, col=1,
            )
            row += 1

    fig.update_layout(
        height=200 * len(deep_indicators) + 100,
        template="plotly_white",
        showlegend=False,
    )
    return fig


def make_choropleth(geojson, df_values, value_col, title, colorscale="RdYlGn",
                    reverse_scale=False, value_label="Score"):
    """Create a Plotly choropleth map of Bundesländer."""
    if geojson is None or df_values.empty:
        fig = go.Figure()
        fig.add_annotation(text="No geometry data available. Run: python3 run_all.py --source geo",
                          showarrow=False, font=dict(size=16))
        return fig

    fig = go.Figure(go.Choropleth(
        geojson=geojson,
        locations=df_values["ags_code"],
        z=df_values[value_col],
        featureidkey="id",
        colorscale=colorscale,
        reversescale=reverse_scale,
        colorbar=dict(title=value_label, thickness=15, len=0.7),
        text=df_values["region_name"],
        hovertemplate="<b>%{text}</b><br>" + value_label + ": %{z:.2f}<extra></extra>",
        marker_line_color="white",
        marker_line_width=1,
    ))

    fig.update_geos(
        fitbounds="locations",
        visible=False,
        projection_type="mercator",
    )
    fig.update_layout(
        title=dict(text=title, font=dict(size=18)),
        height=550,
        margin=dict(l=0, r=0, t=50, b=0),
        template="plotly_white",
    )
    return fig


def make_east_west_chart(df_ew, indicator_key, year_range):
    """East vs West comparison for a given indicator."""
    df = df_ew.copy()
    df = df[
        (df["indicator_key"] == indicator_key) &
        (df["year"] >= year_range[0]) &
        (df["year"] <= year_range[1])
    ].sort_values("year")

    if df.empty:
        return go.Figure()

    fig = go.Figure()
    for group, color in [("West", "#3D85C6"), ("East", "#E07A5F")]:
        gdf = df[df["region_group"] == group]
        fig.add_trace(go.Scatter(
            x=gdf["year"], y=gdf["avg_value"],
            mode="lines+markers",
            name=group,
            line=dict(color=color, width=3),
            marker=dict(size=6),
        ))

    label = indicator_key.replace("_", " ").title()
    fig.update_layout(
        title=f"East vs West — {label}",
        xaxis_title="Year", yaxis_title=label,
        template="plotly_white", height=380,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
    )
    return fig


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN DASHBOARD
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    # ── Sidebar ───────────────────────────────────────────────────────────
    with st.sidebar:
        st.image("https://upload.wikimedia.org/wikipedia/en/b/ba/Flag_of_Germany.svg", width=60)
        st.title("🏛️ CSRE Germany")
        st.caption("Civic Society Resilience & Elasticity\nAquifer Model · Decision Support")

        st.divider()

        # Year range filter
        st.subheader("📅 Time Range")
        year_range = st.slider(
            "Select years",
            min_value=1990,
            max_value=2025,
            value=(1990, 2025),
            step=1,
        )

        st.divider()

        # Navigation
        st.subheader("📊 Views")

        pages = ["🌍 Overview", "🗺️ Bundesland Map", "🔍 Kreis Map",
                 "🧱 East vs West",
                 "🏗️ Layer Drill-Down", "🗳️ Election Dynamics",
                 "📈 V-Dem Indices"]
        if _HAS_CSRE:
            pages += ["📊 Elasticity Map", "📈 Elasticity Trends",
                      "🔬 Resilience vs Elasticity",
                      "🔎 Indicator Explorer"]
        if _HAS_EDA:
            pages += ["📐 EDA: Typology", "⚡ EDA: Crisis Response",
                      "📈 EDA: Recovery", "🎯 EDA: Phase 3 / QCA"]
        if _HAS_DSS:
            pages += ["🔮 Scenario Comparison", "🗺️ Forecast Map",
                      "🌊 Wave Analysis", "🔧 Sensitivity Explorer",
                      "🔍 Kreis Drill-Down", "📄 Documents"]
        pages.append("🔬 Data Inventory")

        page = st.radio(
            "Navigate to",
            pages,
            label_visibility="collapsed",
        )

        st.divider()
        st.caption("Data: GENESIS, Eurostat, V-Dem, Bundeswahlleiter"
                   + (", INKAR" if _HAS_CSRE else ""))
        st.caption("Model: Aquifer (Surface → Percolation → Deep)"
                   + (" + Elasticity" if _HAS_CSRE else ""))
        st.caption("EDA: " + ("WS-A–E loaded" if _HAS_EDA else "run load_eda_results.py"))
        st.caption("Spatial: PostGIS + QGIS/MapServer ready")

    # ── Load data ─────────────────────────────────────────────────────────
    df_ri = load_resilience_index()
    df_scores = load_indicator_scores()
    df_latest = load_latest_scores()

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: OVERVIEW
    # ══════════════════════════════════════════════════════════════════════
    if page == "🌍 Overview":
        st.markdown("""
        # 🌍 CSRE — Civic Society Resilience & Elasticity
        ### The Aquifer Model
        
        The CSRE platform measures democratic resilience and civic elasticity across ~400 German
        districts (Kreise). Resilience is modeled like groundwater through the **Aquifer Model**:
        fast-moving **surface signals** (protests, events) percolate through **institutional dynamics**
        (elections, press freedom) down to slow-changing **structural foundations** (inequality,
        education, demographics). **Civic elasticity** — society's capacity to deform under stress
        and reconstitute — is measured across all layers via the Civic Elasticity Index (CEI).
        The **Decision Support System** forecasts how civic capacity evolves under different
        policy scenarios using a bistable reaction-diffusion model.
        """)

        # ── KPI Cards ────────────────────────────────────────────────────
        if not df_ri.empty:
            latest = df_ri.iloc[-1]
            prev = df_ri.iloc[-2] if len(df_ri) > 1 else latest

            col1, col2, col3, col4 = st.columns(4)

            with col1:
                delta = (latest["overall_score"] - prev["overall_score"]) * 100
                st.metric(
                    "Overall Resilience",
                    f"{latest['overall_score']:.1%}",
                    f"{delta:+.1f}pp",
                    delta_color="normal",
                )
            with col2:
                score = latest.get("deep_score")
                st.metric("🪨 Deep Aquifer",
                          f"{score:.1%}" if score and not pd.isna(score) else "—")
            with col3:
                score = latest.get("percolation_score")
                st.metric("💧 Percolation",
                          f"{score:.1%}" if score and not pd.isna(score) else "—")
            with col4:
                score = latest.get("surface_score")
                st.metric("🌊 Surface",
                          f"{score:.1%}" if score and not pd.isna(score) else "No data yet")

        st.divider()

        # ── Main Aquifer Chart ────────────────────────────────────────────
        fig_aquifer = make_aquifer_chart(df_ri, year_range)
        st.plotly_chart(fig_aquifer, use_container_width=True)

        # ── Layer Gauges ──────────────────────────────────────────────────
        st.subheader("Layer Health — Current Status")

        if not df_ri.empty:
            latest = df_ri.iloc[-1]
            year_label = pd.to_datetime(latest["observed_date"]).year

            g1, g2, g3 = st.columns(3)
            with g1:
                st.plotly_chart(
                    make_layer_gauge(
                        latest.get("deep_score"),
                        "🪨 Deep Aquifer",
                        COLORS["deep"],
                        f"Structural foundations ({year_label})",
                    ),
                    use_container_width=True,
                )
            with g2:
                st.plotly_chart(
                    make_layer_gauge(
                        latest.get("percolation_score"),
                        "💧 Percolation",
                        COLORS["percolation"],
                        f"Institutional dynamics ({year_label})",
                    ),
                    use_container_width=True,
                )
            with g3:
                st.plotly_chart(
                    make_layer_gauge(
                        latest.get("surface_score"),
                        "🌊 Surface",
                        COLORS["surface"],
                        "Fast signals (awaiting ACLED)",
                    ),
                    use_container_width=True,
                )

        # ── Latest Indicator Snapshot ─────────────────────────────────────
        st.divider()
        st.subheader("📋 Latest Indicator Scores")

        if not df_latest.empty:
            for layer in ["deep", "percolation", "surface"]:
                layer_df = df_latest[df_latest["layer"] == layer]
                if layer_df.empty:
                    continue

                st.markdown(f"**{LAYER_LABELS.get(layer, layer)}**")

                for _, row in layer_df.iterrows():
                    score = row["normalized_score"]
                    raw = row["raw_value"]
                    direction = row["direction"]
                    name = row["indicator_key"].replace("_", " ").title()

                    if score is not None and not pd.isna(score):
                        bar_color = (COLORS["success"] if score > 0.6
                                     else COLORS["accent"] if score > 0.3
                                     else COLORS["danger"])
                        dir_icon = {"positive": "↑", "negative": "↓", "neutral": "↔"}.get(direction, "")

                        col_a, col_b = st.columns([3, 1])
                        with col_a:
                            st.progress(min(score, 1.0), text=f"{name} {dir_icon}")
                        with col_b:
                            st.caption(f"Score: {score:.3f} | Raw: {raw:,.1f}")

                st.markdown("")

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: BUNDESLAND MAP
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🗺️ Bundesland Map":
        st.markdown("# 🗺️ Bundesland Map")
        st.markdown("""
        Choropleth maps showing indicator values and resilience scores
        across all 16 German states. PostGIS geometries also available
        for QGIS/MapServer via the `dri.v_bundesland_*` views.
        """)

        geojson = load_bundesland_geojson()

        # Selector: which indicator to map
        col_sel1, col_sel2 = st.columns(2)
        with col_sel1:
            map_mode = st.selectbox("Map mode", [
                "Resilience Index",
                "Election: Voter Turnout",
                "Election: Extremist Vote Share",
                "Election: Party Fragmentation",
            ])
        with col_sel2:
            map_year = st.selectbox("Year", [2025, 2021, 2017], index=0)

        # Load data based on selection
        if map_mode == "Resilience Index":
            df_bl = load_bundesland_resilience()
            if not df_bl.empty:
                df_bl = df_bl[df_bl["year"] == map_year]
                if df_bl.empty:
                    # Fall back to nearest year
                    df_bl = load_bundesland_resilience()
                    available = sorted(df_bl["year"].unique())
                    nearest = min(available, key=lambda y: abs(y - map_year)) if available else None
                    if nearest:
                        df_bl = df_bl[df_bl["year"] == nearest]
                        st.info(f"No data for {map_year}, showing {nearest}")

                if not df_bl.empty:
                    fig = make_choropleth(
                        geojson, df_bl, "overall_score",
                        f"Overall Resilience Index — {map_year}",
                        colorscale="RdYlGn", value_label="Score (0–1)",
                    )
                    st.plotly_chart(fig, use_container_width=True)

                    # Show layer breakdown
                    st.subheader("Layer Breakdown by State")
                    display_df = df_bl[["ags_code", "region_name", "overall_score",
                                        "deep_score", "percolation_score"]].copy()
                    display_df.columns = ["AGS", "State", "Overall", "Deep", "Percolation"]
                    display_df = display_df.sort_values("Overall", ascending=False)
                    st.dataframe(display_df, use_container_width=True, hide_index=True)
                else:
                    st.warning("No resilience index data at Bundesland level yet.")
            else:
                st.warning("No Bundesland resilience data. Run the pipeline with state-level sources.")

        else:
            # Map election indicators
            indicator_map = {
                "Election: Voter Turnout": "voter_turnout",
                "Election: Extremist Vote Share": "extremist_vote_share",
                "Election: Party Fragmentation": "party_fragmentation",
            }
            ind_key = indicator_map.get(map_mode)
            df_bl = load_bundesland_data(indicator_key=ind_key, year=map_year)

            if not df_bl.empty:
                reverse = ind_key == "extremist_vote_share"
                cscale = "RdYlGn" if not reverse else "RdYlGn"

                fig = make_choropleth(
                    geojson, df_bl, "raw_value",
                    f"{map_mode} — {map_year}",
                    colorscale=cscale,
                    reverse_scale=reverse,
                    value_label=ind_key.replace("_", " ").title(),
                )
                st.plotly_chart(fig, use_container_width=True)

                # Table
                display_df = df_bl[["ags_code", "region_name", "raw_value"]].copy()
                display_df.columns = ["AGS", "State", map_mode.split(": ")[1]]
                display_df = display_df.sort_values(display_df.columns[2], ascending=False)
                st.dataframe(display_df, use_container_width=True, hide_index=True)
            else:
                st.warning(f"No Bundesland data for {ind_key} in {map_year}. "
                           "Run: `python3 run_all.py --source elections_states`")

        # PostGIS info box
        with st.expander("🔗 Connect with GIS Software"):
            st.markdown(f"""
            **PostGIS Views for QGIS / MapServer / GeoServer:**
            
            Connect to the `democratic_resilience` database and use these views:
            
            | View | Description |
            |------|------------|
            | `dri.v_bundesland_resilience` | Latest resilience + geometry |
            | `dri.v_bundesland_resilience_ts` | Full time series + geometry |
            | `dri.v_bundesland_indicators` | All indicators + geometry |
            | `dri.v_bundesland_elections` | Election data + geometry |
            | `dri.v_bundesland_layers` | Layer composites + geometry |
            | `dri.v_regions_overview` | Region summary + geometry |
            | `dri.v_events_map` | Point events (ACLED) |
            
            **QGIS:** Layer → Add PostGIS Layer → New Connection → select view  
            **MapServer:** Use `CONNECTIONTYPE POSTGIS` with view name as `DATA`
            """)

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: KREIS MAP
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🔍 Kreis Map":
        st.markdown("# 🔍 Kreis (District) Map")
        st.markdown("""
        Choropleth maps at district level (~400 Kreise). Data from INKAR (BBSR)
        and Regionalstatistik. PostGIS geometries available via `dri.v_kreis_*` views.
        """)

        kreis_geojson = load_kreis_geojson()
        df_available = load_kreis_indicators_available()

        if kreis_geojson is None:
            st.warning("No Kreis geometries loaded. Run: `python3 run_all.py --source geo_kreise`")
        elif df_available.empty:
            st.warning("No Kreis-level data yet. Run: `python3 run_all.py --source inkar`")
        else:
            # Indicator selector
            ind_options = df_available["indicator_key"].tolist()
            ind_labels = {row["indicator_key"]: f"{row['name']} ({row['n_kreise']} Kreise)"
                          for _, row in df_available.iterrows()}

            selected_ind = st.selectbox(
                "Indicator",
                ind_options,
                format_func=lambda x: ind_labels.get(x, x),
            )

            if selected_ind:
                df_kreis = load_kreis_indicator_latest(selected_ind)

                if not df_kreis.empty:
                    # Determine color scale direction
                    ind_row = df_available[df_available["indicator_key"] == selected_ind]
                    direction = ind_row.iloc[0]["direction"] if not ind_row.empty else "neutral"
                    reverse = direction == "negative"

                    label = selected_ind.replace("_", " ").title()
                    fig = make_choropleth(
                        kreis_geojson, df_kreis, "raw_value",
                        f"{label} — Latest by Kreis",
                        colorscale="RdYlGn",
                        reverse_scale=reverse,
                        value_label=label,
                    )
                    st.plotly_chart(fig, use_container_width=True)

                    # Stats
                    st.subheader("📊 Distribution")
                    c1, c2, c3, c4 = st.columns(4)
                    vals = df_kreis["raw_value"]
                    with c1:
                        st.metric("Min", f"{vals.min():.1f}")
                    with c2:
                        st.metric("Median", f"{vals.median():.1f}")
                    with c3:
                        st.metric("Mean", f"{vals.mean():.1f}")
                    with c4:
                        st.metric("Max", f"{vals.max():.1f}")

                    # Top/bottom Kreise
                    col_top, col_bot = st.columns(2)
                    with col_top:
                        st.markdown("**Top 10 (highest)**")
                        top = df_kreis.nlargest(10, "raw_value")[
                            ["ags_code", "region_name", "raw_value"]].copy()
                        top.columns = ["AGS", "Kreis", "Value"]
                        st.dataframe(top, use_container_width=True, hide_index=True)
                    with col_bot:
                        st.markdown("**Bottom 10 (lowest)**")
                        bot = df_kreis.nsmallest(10, "raw_value")[
                            ["ags_code", "region_name", "raw_value"]].copy()
                        bot.columns = ["AGS", "Kreis", "Value"]
                        st.dataframe(bot, use_container_width=True, hide_index=True)
                else:
                    st.info("No data available for this indicator.")

        # GIS info
        with st.expander("🔗 Kreis PostGIS Views"):
            st.markdown("""
            | View | Description |
            |------|------------|
            | `dri.v_kreis_resilience` | Latest resilience + geometry |
            | `dri.v_kreis_indicators_latest` | Latest indicator values + geometry |
            | `dri.v_kreis_timeseries` | Full time series |
            | `dri.v_kreis_layers` | Layer composites |
            | `dri.v_kreis_overview` | Summary for QGIS |
            | `dri.mv_kreis_snapshot` | Wide-format materialized view |
            """)

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: EAST VS WEST
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🧱 East vs West":
        st.markdown("# 🧱 East vs West — Die Mauer im Kopf")
        st.markdown("""
        Comparing democratic resilience indicators between the former
        East German states (Berlin, Brandenburg, Mecklenburg-Vorpommern,
        Sachsen, Sachsen-Anhalt, Thüringen) and West German states.
        """)

        df_ew = load_east_west()

        if df_ew.empty:
            st.warning("No Bundesland-level data yet. Run: `python3 run_all.py`")
        else:
            # Available indicators with state data
            available = sorted(df_ew["indicator_key"].unique())
            selected = st.selectbox("Indicator", available,
                                    format_func=lambda x: x.replace("_", " ").title())

            fig = make_east_west_chart(df_ew, selected, year_range)
            st.plotly_chart(fig, use_container_width=True)

            # Show latest values
            st.subheader("Latest Values")
            df_latest_ew = df_ew[df_ew["indicator_key"] == selected]
            if not df_latest_ew.empty:
                latest_year = df_latest_ew["year"].max()
                df_show = df_latest_ew[df_latest_ew["year"] == latest_year][
                    ["region_group", "avg_value", "avg_score"]
                ].copy()
                df_show.columns = ["Region", "Avg Value", "Avg Score"]
                st.dataframe(df_show, use_container_width=True, hide_index=True)

            # Multi-indicator comparison
            st.divider()
            st.subheader("Multi-Indicator Comparison")

            election_indicators = ["voter_turnout", "extremist_vote_share", "party_fragmentation"]
            available_elections = [i for i in election_indicators if i in available]

            if available_elections:
                cols = st.columns(len(available_elections))
                for i, ind in enumerate(available_elections):
                    with cols[i]:
                        fig = make_east_west_chart(df_ew, ind, year_range)
                        fig.update_layout(height=300, title=dict(font=dict(size=14)))
                        st.plotly_chart(fig, use_container_width=True)

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: LAYER DRILL-DOWN
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🏗️ Layer Drill-Down":
        st.markdown("# 🏗️ Layer Drill-Down")
        st.markdown("Explore individual indicators within each aquifer layer.")

        tab_deep, tab_perc, tab_surf = st.tabs([
            "🪨 Deep Aquifer", "💧 Percolation", "🌊 Surface"
        ])

        with tab_deep:
            st.markdown("""
            **Deep Aquifer** — Structural foundations that change over years or decades:
            inequality, demographics, education, employment.
            """)
            fig = make_deep_aquifer_chart(df_scores, year_range)
            st.plotly_chart(fig, use_container_width=True)

            st.subheader("Normalized Scores (0 = worst, 1 = best for resilience)")
            sparklines = make_indicator_sparklines(df_scores, "deep", year_range)
            if sparklines:
                st.plotly_chart(sparklines, use_container_width=True)

        with tab_perc:
            st.markdown("""
            **Percolation Layer** — Medium-term institutional dynamics: election patterns,
            party system health, democracy quality indices.
            """)
            sparklines = make_indicator_sparklines(df_scores, "percolation", year_range)
            if sparklines:
                st.plotly_chart(sparklines, use_container_width=True)
            else:
                st.info("No percolation data for the selected range.")

        with tab_surf:
            st.markdown("""
            **Surface Layer** — Fast-moving signals: protests, demonstrations,
            political events (daily/weekly).
            """)
            sparklines = make_indicator_sparklines(df_scores, "surface", year_range)
            if sparklines:
                st.plotly_chart(sparklines, use_container_width=True)
            else:
                st.warning("⏳ Surface layer data not yet available (ACLED API access pending).")

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: ELECTION DYNAMICS
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🗳️ Election Dynamics":
        st.markdown("# 🗳️ Bundestag Election Dynamics")
        st.markdown("Voter engagement, party system fragmentation, and extremist vote trends.")

        df_elections = load_election_data()
        fig = make_election_chart(df_elections, year_range)
        st.plotly_chart(fig, use_container_width=True)

        # ── Key takeaways ─────────────────────────────────────────────────
        if not df_elections.empty:
            st.divider()
            st.subheader("📊 Key Observations")

            latest_year = pd.to_datetime(df_elections["observed_date"]).dt.year.max()
            latest = df_elections[
                pd.to_datetime(df_elections["observed_date"]).dt.year == latest_year
            ]

            c1, c2, c3 = st.columns(3)

            for key, col, label, fmt in [
                ("voter_turnout", c1, "Turnout", "{:.1f}%"),
                ("party_fragmentation", c2, "ENPP", "{:.2f}"),
                ("extremist_vote_share", c3, "Extremist Share", "{:.1f}%"),
            ]:
                row = latest[latest["indicator_key"] == key]
                if not row.empty:
                    val = row.iloc[0]["value"]
                    with col:
                        st.metric(f"{label} ({latest_year})", fmt.format(val))

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: V-DEM INDICES
    # ══════════════════════════════════════════════════════════════════════
    elif page == "📈 V-Dem Indices":
        st.markdown("# 📈 V-Dem Democracy Indices")
        st.markdown("""
        The [Varieties of Democracy (V-Dem)](https://v-dem.net/) project provides
        six composite indices measuring different dimensions of democratic quality.
        All indices range from 0 (least democratic) to 1 (most democratic).
        """)

        fig = make_vdem_chart(df_scores, year_range)
        st.plotly_chart(fig, use_container_width=True)

        # ── Dimension descriptions ────────────────────────────────────────
        with st.expander("📖 Index Descriptions"):
            st.markdown("""
            | Index | Measures |
            |-------|----------|
            | **Electoral** | Free, fair, competitive elections with universal suffrage |
            | **Liberal** | Rule of law, individual rights, constraints on executive |
            | **Participatory** | Civil society engagement, direct democracy mechanisms |
            | **Deliberative** | Reasoned public debate, justified policy positions |
            | **Egalitarian** | Equal access to power across social groups |
            | **Press Freedom** | Media independence, access to alternative information |
            """)

    # ══════════════════════════════════════════════════════════════════════
    # PAGES: CIVIC ELASTICITY (CSRE)
    # ══════════════════════════════════════════════════════════════════════
    elif _HAS_CSRE and page == "📊 Elasticity Map":
        render_elasticity_map(run_query, make_choropleth, load_kreis_geojson)

    elif _HAS_CSRE and page == "📈 Elasticity Trends":
        render_elasticity_trends(run_query)

    elif _HAS_CSRE and page == "🔬 Resilience vs Elasticity":
        render_resilience_vs_elasticity(run_query)

    elif _HAS_CSRE and page == "🔎 Indicator Explorer":
        render_elasticity_indicators(run_query, make_choropleth, load_kreis_geojson)

    # ══════════════════════════════════════════════════════════════════════
    # PAGES: EDA WORKSTREAM RESULTS (Phase 2)
    # ══════════════════════════════════════════════════════════════════════
    elif _HAS_EDA and page == "📐 EDA: Typology":
        render_eda_overview(run_query)

    elif _HAS_EDA and page == "⚡ EDA: Crisis Response":
        render_eda_crisis(run_query)

    elif _HAS_EDA and page == "📈 EDA: Recovery":
        render_eda_recovery(run_query)

    elif _HAS_EDA and page == "🎯 EDA: Phase 3 / QCA":
        render_eda_phase3(run_query)

    # ══════════════════════════════════════════════════════════════════════
    # PAGES: DSS — Decision Support System
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🔮 Scenario Comparison":
        render_dss_scenarios(run_query)

    elif page == "🗺️ Forecast Map":
        render_dss_forecast_map(run_query)

    elif page == "🌊 Wave Analysis":
        render_dss_wave_analysis(run_query)

    elif page == "🔧 Sensitivity Explorer":
        render_dss_sensitivity(run_query)

    elif page == "🔍 Kreis Drill-Down":
        render_dss_kreis_drilldown(run_query)

    elif page == "📄 Documents":
        render_dss_documents(run_query)

    elif page == "🔬 Data Inventory":
        st.markdown("# 🔬 Data Inventory")
        st.markdown("Complete overview of all indicators and data sources in the system.")

        df_inv = load_indicator_inventory()
        if not df_inv.empty:
            # Summary stats
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                st.metric("Indicators", len(df_inv))
            with c2:
                st.metric("Total Observations", f"{df_inv['observations'].sum():,}")
            with c3:
                st.metric("Data Sources", df_inv["source"].nunique())
            with c4:
                st.metric("Layers Active", df_inv[df_inv["observations"] > 0]["layer"].nunique())

            st.divider()

            # By layer
            for layer in ["deep", "percolation", "surface", "elasticity"]:
                layer_df = df_inv[df_inv["layer"] == layer]
                if layer_df.empty:
                    continue

                st.markdown(f"### {LAYER_LABELS.get(layer, layer)}")

                display_df = layer_df[[
                    "indicator_key", "name", "source", "direction",
                    "observations", "earliest", "latest"
                ]].copy()
                display_df.columns = [
                    "Key", "Name", "Source", "Direction",
                    "Obs.", "Earliest", "Latest"
                ]
                st.dataframe(display_df, use_container_width=True, hide_index=True)

        # ── Ingestion log ─────────────────────────────────────────────────
        st.divider()
        st.subheader("🔄 Recent Ingestion Activity")
        df_log = run_query("""
            SELECT source_key, indicator_key, status, rows_inserted,
                   started_at, completed_at, error_message
            FROM dri.ingestion_log
            ORDER BY started_at DESC
            LIMIT 15
        """)
        if not df_log.empty:
            st.dataframe(df_log, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
