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

# Display names where the indicator key would mislead (apply_civic_pages: afd label)
IND_LABELS = {"extremist_vote_share": "AfD Second-Vote Share",
              "party_fragmentation": "Party Fragmentation (ENPP)",
              "vdem_liberal_democracy": "V-Dem Liberal Democracy Index (0–1)"}
# apply_civic_pages: vdem scoring - the note on the two ways to score V-Dem
VDEM_NOTE = ("The index uses each indicator's own value on a 0–1 scale: turnout as the share of voters, 1 minus Gini / 100, V-Dem's own value. The rank against Germany's own values is shown for comparison; it shows good and bad years, but turns small changes into large score changes.")  # apply_civic2: own values


def _ind_label(key):
    return IND_LABELS.get(key, key.replace("_", " ").title())


# ─── Database Helpers ─────────────────────────────────────────────────────────
@st.cache_resource
def get_conn():
    conn = psycopg2.connect(**DB_CONFIG)
    # no transaction left open between queries (apply_civic_step3.py)
    conn.set_session(readonly=True, autocommit=True)
    return conn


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
            surface_score, percolation_score, deep_score, layer_weights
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
                                          AND ns.normalization = 'rank'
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
          -- apply_civic_pages: elections - Germany only (the state rows were stacked into the bars)
          AND o.region_id = (SELECT id FROM dri.regions WHERE ags_code = '00')
          AND i.indicator_key IN ('voter_turnout', 'party_fragmentation', 'extremist_vote_share')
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
                                          AND ns.normalization = 'rank'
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
            -- apply_civic_pages: geometry - simplified to ~200 m for the browser
            ST_AsGeoJSON(ST_SimplifyPreserveTopology(r.geom, 0.002), 4) AS geometry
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
                        "AfD Second-Vote Share (%)"],  # apply_civic_pages: afd label
        shared_xaxes=True,
        vertical_spacing=0.1,
    )

    for i, (key, color, row) in enumerate([
        ("voter_turnout", COLORS["success"], 1),          # apply_civic_pages: election colours
        ("party_fragmentation", COLORS["danger"], 2),
        ("extremist_vote_share", COLORS["percolation"], 3),
    ]):
        ind_df = df[df["indicator_key"] == key].sort_values("year")
        if key == "extremist_vote_share":
            ind_df = ind_df[ind_df["year"] >= 2013]   # the AfD was founded in 2013
        if not ind_df.empty:
            fig.add_trace(
                go.Bar(
                    x=ind_df["year"],
                    y=ind_df["value"],
                    name=_ind_label(key),
                    marker_color=color,
                    text=ind_df["value"].round(1),
                    textposition="outside",
                    hovertemplate="%{y:.1f}<extra></extra>",
                ),
                row=row, col=1,
            )
            # room above the bars for the value labels
            fig.update_yaxes(range=[0, float(ind_df["value"].max()) * 1.2], row=row, col=1)

    fig.update_layout(
        height=650,
        template="plotly_white",
        showlegend=False,
    )
    return fig


VDEM_INDICES = [   # (key, display name, colour)  apply_civic_pages: vdem page
    ("vdem_electoral_democracy", "Electoral Democracy", "#1f77b4"),
    ("vdem_liberal_democracy", "Liberal Democracy", "#ff7f0e"),
    ("vdem_participatory_democracy", "Participatory Democracy", "#2ca02c"),
    ("vdem_deliberative_democracy", "Deliberative Democracy", "#d62728"),
    ("vdem_egalitarian_democracy", "Egalitarian Democracy", "#9467bd"),
    ("vdem_press_freedom", "Freedom of Expression and Alternative Information", "#8c564b"),
]


def make_vdem_chart(df_scores, year_range):
    """V-Dem indices for Germany; None when there are no V-Dem rows in the selected years."""
    if df_scores.empty:
        return None
    df = df_scores[df_scores["indicator_key"].str.startswith("vdem_")].copy()
    if df.empty:
        return None
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    df = df[(df["year"] >= year_range[0]) & (df["year"] <= year_range[1])]
    df = df.drop_duplicates(["indicator_key", "year"])
    if df.empty:
        return None

    fig = go.Figure()
    for key, label, colour in VDEM_INDICES:
        d = df[df["indicator_key"] == key].sort_values("year")
        if d.empty:
            continue
        interval = [f" ({lo:.2f}–{hi:.2f})" if pd.notna(lo) and pd.notna(hi) else ""
                    for lo, hi in zip(d["confidence_low"], d["confidence_high"])]
        fig.add_trace(go.Scatter(
            x=d["year"], y=d["raw_value"], customdata=interval,
            mode="lines+markers", name=label,
            line=dict(color=colour, width=2), marker=dict(size=4),
            hovertemplate=f"{label}: %{{y:.2f}}%{{customdata}}<extra></extra>",
        ))

    y0, y1 = int(df["year"].min()), int(df["year"].max())
    fig.update_layout(
        title=f"V-Dem indices — Germany, {y0}–{y1}",
        xaxis_title=None,   # apply_civic_pages: vdem legend
        yaxis_title="Index (0–1)",
        yaxis=dict(range=[0, 1.05]),
        template="plotly_white",
        height=480,
        legend=dict(orientation="h", yanchor="top", y=-0.1, xanchor="center", x=0.5),
        hovermode="x unified",
    )
    return fig


# ─── Layer Drill-Down panels (apply_civic_pages: drilldown) ───────────────
DRILL_TITLES = {"gini_coefficient": "Income inequality: Gini coefficient (0–100)"}
DRILL_UNITS = {"voter_turnout": " %", "extremist_vote_share": " %"}


def _drill_frame(df_scores, layer, year_range):
    """National rows of one layer within the selected years, one row per indicator and date."""
    df = df_scores[df_scores["layer"] == layer].copy()
    if df.empty:
        return df
    df["year"] = pd.to_datetime(df["observed_date"]).dt.year
    df["direction"] = df["direction"].fillna("positive")
    df = df[(df["year"] >= year_range[0]) & (df["year"] <= year_range[1])]
    return df.drop_duplicates(["indicator_key", "observed_date"]).sort_values(["indicator_key", "year"])


def _drill_keys(df, neutral):
    if df.empty:
        return []
    dirs = df.groupby("indicator_key")["direction"].first()
    # V-Dem is not part of the index; it has its own page (apply_civic_pages: vdem page)
    keys = [k for k in dirs.index if (dirs[k] == "neutral") == neutral
            and not k.startswith("vdem_")]          # V-Dem has its own panel below
    order = ["voter_turnout", "extremist_vote_share"]
    return sorted(keys, key=lambda k: (order.index(k) if k in order else len(order), k))


def make_drill_panels(df, keys, value_col, layer):
    """One panel per indicator: 'raw_value' with its unit, or 'normalized_score' (0-1)."""
    keys = [k for k in keys if df.loc[df["indicator_key"] == k, value_col].notna().any()]
    if not keys:
        return None
    score = value_col == "normalized_score"
    spacing = min(0.18, 0.9 / (len(keys) - 1)) if len(keys) > 1 else 0.1
    fig = make_subplots(rows=len(keys), cols=1, vertical_spacing=spacing,
                        subplot_titles=[DRILL_TITLES.get(k, _ind_label(k)) for k in keys])
    for i, k in enumerate(keys, start=1):
        d = df[df["indicator_key"] == k]
        unit = DRILL_UNITS.get(k, "")
        hover = (f"%{{x}}<br>Score: %{{y:.2f}}<br>Value: %{{customdata:.1f}}{unit}<extra></extra>"
                 if score else f"%{{x}}<br>%{{y:.1f}}{unit}<extra></extra>")
        fig.add_trace(go.Scatter(x=d["year"], y=d[value_col], customdata=d["raw_value"],
                                 mode="lines+markers", line=dict(color=COLORS[layer], width=2),
                                 marker=dict(size=5), hovertemplate=hover, showlegend=False),
                      row=i, col=1)
        if score:
            fig.update_yaxes(range=[-0.05, 1.05], row=i, col=1)
    fig.update_layout(height=230 * len(keys) + 60, template="plotly_white", showlegend=False,
                      margin=dict(t=50, b=30))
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

    label = _ind_label(indicator_key)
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
        # apply_civic_pages: footer - only sources with data loaded (nothing from GENESIS yet)
        st.caption("Data: Die Bundeswahlleiterin, Eurostat, V-Dem"
                   + (", INKAR (BBSR), association register (OffeneRegister.de), Freiwilligensurvey, "
                      "Mehr Demokratie e.V." if _HAS_CSRE else "")
                   + "; credits on each page.")  # apply_civic_pages: footer v2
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
        (elections; for Germany also the V-Dem Liberal Democracy Index) down to slow-changing **structural foundations** (inequality,
        education, demographics). **Civic elasticity** — society's capacity to deform under stress
        and reconstitute — is measured across all layers via the Civic Elasticity Index (CEI).
        The **Decision Support System** forecasts how civic capacity evolves under different
        policy scenarios using a bistable reaction-diffusion model.
        """)

        # ── KPI Cards ────────────────────────────────────────────────────
        if not df_ri.empty:
            # apply_civic_pages: overview - one row per year; each layer card
            # shows the year of its latest data within the index window
            latest = df_ri.iloc[-1]
            prev = df_ri.iloc[-2] if len(df_ri) > 1 else latest
            lw = latest.get("layer_weights")
            lw = lw if isinstance(lw, dict) else {}
            src = lw.get("source_year") or {}
            window = lw.get("window_years", 4)
            year = pd.to_datetime(latest["observed_date"]).year
            prev_year = pd.to_datetime(prev["observed_date"]).year

            def _layer_metric(label, key):
                score = latest.get(f"{key}_score")
                if score is None or pd.isna(score):
                    st.metric(label, "Not measured")
                    st.caption("needs ACLED protest data" if key == "surface"
                               else f"no data in the last {window} years")
                else:
                    st.metric(label, f"{score:.1%}")
                    st.caption(f"latest data: {src.get(key, year)}")

            col1, col2, col3, col4 = st.columns(4)

            with col1:
                delta = (latest["overall_score"] - prev["overall_score"]) * 100
                st.metric(
                    f"Overall Resilience {year}",
                    f"{latest['overall_score']:.1%}",
                    f"{delta:+.1f}pp vs {prev_year}" if prev_year != year else None,
                    delta_color="normal",
                )
                st.caption(f"weighted mean of the measured layers, latest value per layer "
                           f"within {window} years")
            with col2:
                _layer_metric("🪨 Deep Aquifer", "deep")
            with col3:
                _layer_metric("💧 Percolation", "percolation")
            with col4:
                _layer_metric("🌊 Surface", "surface")
            st.caption("Germany's percolation layer includes the V-Dem Liberal Democracy Index (Coppedge et al. "
                       "2026, doi:10.23696/vdemds26). National resilience and percolation values are shared "
                       "under CC BY-SA 4.0.")
            try:
                cmp = run_query("SELECT overall_rank, percolation_rank FROM dri.resilience_vdem_compare "
                                "WHERE year = %(y)s", {"y": int(year)})
            except Exception:
                cmp = pd.DataFrame()
            if not cmp.empty and pd.notna(cmp.iloc[0]["overall_rank"]):
                st.caption(f"For comparison, with all indicators ranked against Germany's own values: overall "
                           f"{cmp.iloc[0]['overall_rank']:.1%}, percolation {cmp.iloc[0]['percolation_rank']:.1%} "
                           f"({year}).")
            st.caption(VDEM_NOTE)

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

        # ── Latest Indicator Snapshot (apply_civic_pages: overview scores) ──
        st.divider()
        st.subheader("📋 Latest Indicator Scores")
        st.caption("Germany: the latest value of each indicator in the resilience index and its 0–1 score "
                   "(ranked against Germany's own values over time, except V-Dem Liberal Democracy, which "
                   "enters with its own V-Dem value; 1 = best for resilience).")

        if not df_latest.empty:
            def _fmt_value(v):
                return f"{v:,.2f}" if abs(v) < 10 else f"{v:,.1f}"

            for layer in ["deep", "percolation", "surface"]:
                layer_df = df_latest[df_latest["layer"] == layer]
                if layer_df.empty:
                    continue
                direction = layer_df["direction"].fillna("positive")
                is_vdem = layer_df["indicator_key"].str.startswith("vdem_")
                in_index = layer_df[(direction != "neutral")
                                    & (~is_vdem | (layer_df["indicator_key"] == "vdem_liberal_democracy"))]
                neutral = layer_df[direction == "neutral"]

                st.markdown(f"**{LAYER_LABELS.get(layer, layer)}**")
                for _, row in in_index.iterrows():
                    score = row["normalized_score"]
                    ranked = None
                    if row["indicator_key"] == "vdem_liberal_democracy":   # the index uses its own value
                        ranked, score = score, row["raw_value"]
                    if score is None or pd.isna(score):
                        continue
                    dir_icon = "↓" if row["direction"] == "negative" else "↑"
                    year = pd.to_datetime(row["observed_date"]).year
                    col_a, col_b = st.columns([3, 1])
                    with col_a:
                        st.progress(min(float(score), 1.0),
                                    text=f"{_ind_label(row['indicator_key'])} {dir_icon}")
                    with col_b:
                        st.caption(f"Score: {score:.3f} | Value: {_fmt_value(row['raw_value'])} ({year})"
                                   + (f" | ranked: {ranked:.3f}" if ranked is not None and pd.notna(ranked) else ""))
                for _, row in neutral.iterrows():
                    year = pd.to_datetime(row["observed_date"]).year
                    st.caption(f"{_ind_label(row['indicator_key'])}: {_fmt_value(row['raw_value'])} ({year}), "
                               "neutral, not part of the index")
                if layer == "percolation" and is_vdem.sum() > 1:
                    st.caption("The other five V-Dem indices are shown on the V-Dem page for context.")
                st.markdown("")

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: BUNDESLAND MAP
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🗺️ Bundesland Map":
        st.markdown("# 🗺️ Bundesland Map")
        st.markdown("""
        Choropleth maps of election results and the resilience index
        for the 16 German states.
        """)

        geojson = load_bundesland_geojson()

        # Selector: which indicator to map
        col_sel1, col_sel2 = st.columns(2)
        with col_sel1:
            map_mode = st.selectbox("Map mode", [
                "Resilience Index",
                "Election: Voter Turnout",
                "Election: AfD Second-Vote Share",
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
                    # apply_civic_pages: credits
                    st.caption("Resilience index: own calculation from Bundestag election results, "
                               "Die Bundeswahlleiterin, Wiesbaden (dl-de/by-2-0). Boundaries: © GeoBasis-DE / BKG (2026), dl-de/by-2-0.")

                    # Show layer breakdown
                    st.subheader("Layer Breakdown by State")
                    # apply_civic_pages: bundesland - say which layers are measured per state
                    cols = ["ags_code", "region_name", "overall_score"]
                    names = ["AGS", "State", "Overall"]
                    for key, label in (("deep_score", "Deep"), ("percolation_score", "Percolation"),
                                       ("surface_score", "Surface")):
                        if df_bl[key].notna().any():
                            cols.append(key)
                            names.append(label)
                    if df_bl["deep_score"].isna().all():
                        st.caption("Per state, only the election layer (percolation) is measured; "
                                   "the deep layer has no state-level data yet.")
                    display_df = df_bl[cols].copy()
                    display_df.columns = names
                    display_df = display_df.sort_values("Overall", ascending=False)
                    st.dataframe(display_df, use_container_width=True, hide_index=True)
                else:
                    st.warning("No resilience index data at Bundesland level yet.")
            else:
                st.warning("No resilience data for the states.")

        else:
            # Map election indicators
            indicator_map = {
                "Election: Voter Turnout": "voter_turnout",
                "Election: AfD Second-Vote Share": "extremist_vote_share",
                "Election: Party Fragmentation": "party_fragmentation",
            }
            ind_key = indicator_map.get(map_mode)
            df_bl = load_bundesland_data(indicator_key=ind_key, year=map_year)

            if not df_bl.empty:
                reverse = False
                cscale = "RdYlGn" if ind_key == "voter_turnout" else "Blues"  # apply_civic1: AfD share neutral

                fig = make_choropleth(
                    geojson, df_bl, "raw_value",
                    f"{map_mode} — {map_year}",
                    colorscale=cscale,
                    reverse_scale=reverse,
                    value_label=_ind_label(ind_key),
                )
                st.plotly_chart(fig, use_container_width=True)
                st.caption(f"Bundestag election {map_year}, results by state: "
                           "Die Bundeswahlleiterin, Wiesbaden (dl-de/by-2-0). Boundaries: © GeoBasis-DE / BKG (2026), dl-de/by-2-0.")

                # Table
                display_df = df_bl[["ags_code", "region_name", "raw_value"]].copy()
                display_df.columns = ["AGS", "State", map_mode.split(": ")[1]]
                display_df = display_df.sort_values(display_df.columns[2], ascending=False)
                st.dataframe(display_df, use_container_width=True, hide_index=True)
            else:
                st.warning("No data for this indicator and year.")

        # apply_civic_pages: bundesland - public map service instead of internal views
        st.caption("The Civic Elasticity Index is also published as an OGC Web Map Service: "
                   "[WMS capabilities](https://mapservice.ubec.network/wms/?map=dri&SERVICE=WMS&REQUEST=GetCapabilities)")

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: KREIS MAP
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🔍 Kreis Map":
        st.markdown("# 🔍 Kreis (District) Map")
        st.markdown("""
        Maps of indicators for the 400 German districts (Kreise), on the INKAR 2025
        boundaries (Hanau is shown within the Main-Kinzig-Kreis).
        """)

        kreis_geojson = load_kreis_geojson()
        df_available = load_kreis_indicators_available()

        if kreis_geojson is None:
            st.warning("No data available.")
        elif df_available.empty:
            st.warning("No data available.")
        else:
            # apply_civic_pages: kreismap - only indicators measured per Kreis:
            # the INKAR indicators and the two association indicators (the ce_*
            # INKAR copies and the state-level values copied to every Kreis are left out)
            df_available = df_available[
                df_available["indicator_key"].str.startswith("inkar_")
                | df_available["indicator_key"].isin(["ce_verein_density", "ce_verein_diversity"])]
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

                    name = (ind_row.iloc[0]["name"] if not ind_row.empty and ind_row.iloc[0]["name"]
                            else {"ce_verein_density": "Registered associations per 1,000 inhabitants",
                                  "ce_verein_diversity": "Thematic diversity of associations (Shannon H)"}
                            .get(selected_ind, selected_ind.replace("_", " ").title()))
                    years = pd.to_datetime(df_kreis["observed_date"]).dt.year
                    y0, y1 = int(years.min()), int(years.max())
                    year_txt = str(y1) if y0 == y1 else f"{y0}–{y1}"
                    unit = (name[name.rfind("(") + 1:name.rfind(")")]
                            if name.endswith(")") and "(" in name else "Value")
                    fig = make_choropleth(
                        kreis_geojson, df_kreis, "raw_value",
                        f"{name} — {year_txt}",
                        # no good/bad colours for indicators without a direction
                        colorscale="Blues" if direction == "neutral" else "RdYlGn",
                        reverse_scale=reverse,
                        value_label=unit,
                    )
                    st.plotly_chart(fig, use_container_width=True)
                    source = ("German register of associations, data from OpenCorporates via OffeneRegister.de (Open Knowledge Foundation Deutschland), 2019" if selected_ind.startswith("ce_verein")
                              else "INKAR – Indikatoren und Karten zur Raum- und Stadtentwicklung, BBSR Bonn, 2025")
                    st.caption(f"{source}. Boundaries: © GeoBasis-DE / BKG (2026), dl-de/by-2-0.")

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

        st.caption("The Civic Elasticity Index is also published as an OGC Web Map Service: "
                   "[WMS capabilities](https://mapservice.ubec.network/wms/?map=dri&SERVICE=WMS&REQUEST=GetCapabilities)")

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
            st.warning("No data available.")
        else:
            # Available indicators with state data
            # apply_civic_pages: eastwest - the three election indicators only
            # (ce_voter_turnout_btw is a second turnout series, 2021/2025 only)
            election_indicators = ["voter_turnout", "extremist_vote_share", "party_fragmentation"]
            available = [i for i in election_indicators if i in set(df_ew["indicator_key"])]
            selected = st.selectbox("Indicator", available, format_func=_ind_label)

            fig = make_east_west_chart(df_ew, selected, year_range)
            st.plotly_chart(fig, use_container_width=True)
            st.caption("East and West are unweighted means of the states (each state counts once). "
                       "Berlin is counted as East.")
            st.caption("Bundestag elections, results by state: Die Bundeswahlleiterin, Wiesbaden "
                       "(dl-de/by-2-0).")

            # Show latest values
            st.subheader("Latest Values")
            df_latest_ew = df_ew[df_ew["indicator_key"] == selected]
            if not df_latest_ew.empty:
                latest_year = df_latest_ew["year"].max()
                df_show = df_latest_ew[df_latest_ew["year"] == latest_year][
                    ["region_group", "avg_value"]
                ].copy()
                df_show.columns = ["Region", f"Mean of states, {latest_year}"]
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
        st.markdown("Germany-level indicators in each aquifer layer: the measured values and "
                    "the 0–1 scores that feed the resilience index.")  # apply_civic_pages: drilldown

        tab_deep, tab_perc, tab_surf = st.tabs([
            "🪨 Deep Aquifer", "💧 Percolation", "🌊 Surface"
        ])

        with tab_deep:
            st.markdown("**Deep Aquifer**: structural foundations that change over years or decades.")
            d_deep = _drill_frame(df_scores, "deep", year_range)
            keys = _drill_keys(d_deep, False) + _drill_keys(d_deep, True)
            fig = make_drill_panels(d_deep, keys, "raw_value", "deep") if keys else None
            if fig is None:
                st.info("No data for the selected years.")
            else:
                st.plotly_chart(fig, use_container_width=True)
                fig = make_drill_panels(d_deep, _drill_keys(d_deep, False), "normalized_score", "deep")
                if fig is not None:
                    st.subheader("Score (0 = worst, 1 = best for resilience)")
                    st.plotly_chart(fig, use_container_width=True)
                    st.caption("Rank 0–1 among Germany's own values in all years with data; 1 = best year "
                               "(for inequality, lower is better). For comparison: the index uses 1 minus Gini / 100.")
                if "gini_coefficient" in keys:
                    st.caption("Source: Eurostat, ilc_di12 (EU-SILC), © European Union, CC BY 4.0; scores: own calculation.")
            st.caption("Deep-layer indicators by Kreis (INKAR) are on the Kreis Map.")

        with tab_perc:
            st.markdown("**Percolation Layer**: medium-term institutional dynamics, measured here "
                        "by Bundestag election results and the V-Dem Liberal Democracy Index.")
            d_perc = _drill_frame(df_scores, "percolation", year_range)
            fig = make_drill_panels(d_perc, _drill_keys(d_perc, False), "normalized_score", "percolation")
            if fig is None:
                st.info("No data for the selected years.")
            else:
                st.plotly_chart(fig, use_container_width=True)
                st.caption("Rank 0–1 among Germany's own values since 1990; 1 = best year. For comparison: the index "
                           "uses turnout as the share of voters, with the latest value within 4 years.")
            d_lib = d_perc[d_perc["indicator_key"] == "vdem_liberal_democracy"]
            if not d_lib.empty:
                st.subheader("V-Dem Liberal Democracy: two ways to score")
                fig_lib = go.Figure()
                fig_lib.add_trace(go.Scatter(
                    x=d_lib["year"], y=d_lib["raw_value"], mode="lines+markers",
                    name="V-Dem value (used in the index)", line=dict(color=COLORS["percolation"], width=2),
                    hovertemplate="%{x}: %{y:.3f}<extra>V-Dem value</extra>"))
                fig_lib.add_trace(go.Scatter(
                    x=d_lib["year"], y=d_lib["normalized_score"], mode="lines+markers",
                    name="Rank against Germany since 1990 (comparison)",
                    line=dict(color="#888888", width=2, dash="dot"),
                    hovertemplate="%{x}: %{y:.3f}<extra>rank score</extra>"))
                fig_lib.update_layout(height=340, template="plotly_white",
                                      yaxis=dict(range=[-0.05, 1.05], title="0–1"),
                                      legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0),
                                      margin=dict(t=30, b=30))
                st.plotly_chart(fig_lib, use_container_width=True)
                st.caption(VDEM_NOTE)
            fig = make_drill_panels(d_perc, _drill_keys(d_perc, True), "raw_value", "percolation")
            if fig is not None:
                st.subheader("Neutral, not part of the index")
                st.plotly_chart(fig, use_container_width=True)
            if not d_perc.empty:
                st.caption("Bundestag elections, Germany: Die Bundeswahlleiterin, Wiesbaden (dl-de/by-2-0).")
                st.caption("V-Dem Liberal Democracy Index: Coppedge et al. 2026, V-Dem Country-Year Dataset v16, doi:10.23696/vdemds26 (CC BY-SA 4.0). Percolation scores for Germany include V-Dem data "
                           "and are shared under CC BY-SA 4.0.")

        with tab_surf:
            st.markdown("**Surface Layer**: fast-moving signals such as protests, demonstrations "
                        "and political events.")
            d_surf = _drill_frame(df_scores, "surface", year_range)
            fig = make_drill_panels(d_surf, _drill_keys(d_surf, False), "normalized_score", "surface")
            if fig is not None:
                st.plotly_chart(fig, use_container_width=True)
            else:
                st.info("Not measured yet. This layer needs protest and event data (ACLED). "
                        "The resilience index currently uses the deep and percolation layers.")

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: ELECTION DYNAMICS
    # ══════════════════════════════════════════════════════════════════════
    elif page == "🗳️ Election Dynamics":
        st.markdown("# 🗳️ Bundestag Election Dynamics")
        st.markdown("Turnout, party system fragmentation and the AfD second-vote share "
                    "in Bundestag elections.")

        df_elections = load_election_data()
        fig = make_election_chart(df_elections, year_range)
        st.plotly_chart(fig, use_container_width=True)
        if not df_elections.empty:
            st.caption("Germany, second votes. The AfD was founded in 2013. Party fragmentation: "
                       "effective number of parties (Laakso–Taagepera) from second votes, computed "
                       "from the main parties with all others counted as one, so it is slightly low. "
                       "2021: result of 26 September 2021; after the partial repeat election in "
                       "Berlin (11 February 2024) the official national turnout is 76.4 %.")
            st.caption("Bundestag elections: Die Bundeswahlleiterin, Wiesbaden (dl-de/by-2-0).")

        # ── Key takeaways (apply_civic_pages: elections) ─────────────────
        if not df_elections.empty:
            st.divider()
            st.subheader("📊 Key Observations")

            df_e = df_elections.copy()
            df_e["year"] = pd.to_datetime(df_e["observed_date"]).dt.year
            years = sorted(df_e["year"].unique())
            latest_year = years[-1]
            prev_year = years[-2] if len(years) > 1 else None

            c1, c2, c3 = st.columns(3)

            for key, col, label, fmt, digits, unit, colour in [
                ("voter_turnout", c1, "Turnout", "{:.1f}%", 1, " pp", "normal"),
                ("party_fragmentation", c2, "ENPP", "{:.2f}", 2, "", "off"),
                ("extremist_vote_share", c3, "AfD Share", "{:.1f}%", 1, " pp", "off"),
            ]:
                now = df_e[(df_e["indicator_key"] == key) & (df_e["year"] == latest_year)]
                if now.empty:
                    continue
                val = float(now.iloc[0]["value"])
                before = df_e[(df_e["indicator_key"] == key) & (df_e["year"] == prev_year)]
                delta = (f"{val - float(before.iloc[0]['value']):+.{digits}f}{unit} vs {prev_year}"
                         if not before.empty else None)
                with col:
                    st.metric(f"{label} ({latest_year})", fmt.format(val), delta, delta_color=colour)

    # ══════════════════════════════════════════════════════════════════════
    # PAGE: V-DEM INDICES
    # ══════════════════════════════════════════════════════════════════════
    elif page == "📈 V-Dem Indices":
        st.markdown("# 📈 V-Dem Democracy Indices")
        st.markdown("""
        Five democracy indices and one component index from the
        [Varieties of Democracy (V-Dem)](https://v-dem.net/) dataset for Germany,
        from 0 (low) to 1 (high). Liberal Democracy is part of the percolation layer of Germany's
        resilience index, with its own V-Dem value; the other five are shown for context. The Overview
        and the Layer Drill-Down also show the result with V-Dem ranked against Germany's own values
        since 1990.
        """)

        # apply_civic_pages: vdem page - message without data; chart, interval, credit with data
        has_vdem = (not df_scores.empty
                    and bool(df_scores["indicator_key"].str.startswith("vdem_").any()))
        if not has_vdem:
            st.info("V-Dem data is not loaded yet.")  # apply_civic_pages: vdem in index
        else:
            fig = make_vdem_chart(df_scores, year_range)
            if fig is None:
                st.info("No data for the selected years.")
            else:
                st.plotly_chart(fig, use_container_width=True)
                st.caption("Hover: the index value and, in brackets, V-Dem's uncertainty interval.")
                st.caption("Data: Coppedge et al. 2026, V-Dem Country-Year Dataset v16, Varieties of Democracy (V-Dem) Project, doi:10.23696/vdemds26; Pemstein et al. 2026, The V-Dem Measurement Model, V-Dem Working Paper 21 (11th ed.). Licence CC BY-SA 4.0; this chart is shared under CC BY-SA 4.0.")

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
            | **Freedom of Expression and Alternative Information** | Media independence, access to alternative information |

            Liberal, participatory, deliberative and egalitarian democracy each build on the
            electoral democracy index.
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
