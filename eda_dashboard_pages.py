"""
CSRE EDA Dashboard Pages
========================

Four Streamlit page renderers exposing EDA Workstream A-E results.
Plug into dashboard.py via the existing run_query / page routing pattern.

Pages:
  eda_overview       — system-level CEI map + quadrant typology (WS-A/C)
  eda_crisis         — crisis heatmap + buffer/cascade explorer (WS-B)
  eda_recovery       — turnout recovery × CEI quartile (WS-D)
  eda_phase3         — Phase 3 candidate ranking + QCA fuzzy scores (WS-D/E)

Integration in dashboard.py:
    from eda_dashboard_pages import (
        render_eda_overview, render_eda_crisis,
        render_eda_recovery, render_eda_phase3
    )
"""

import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots

EAST_AGS = {"12","13","14","15","16"}
QUADRANT_COLORS = {
    "High-CEI/High-DRI":  "#2ecc71",   # green
    "High-CEI/Low-DRI":   "#3498db",   # blue (civic compensators)
    "Low-CEI/High-DRI":   "#f39c12",   # amber
    "Low-CEI/Low-DRI":    "#e74c3c",   # red (doubly vulnerable)
}
CRISIS_COLORS = {
    "BUFFER":   "#27ae60",
    "MODERATE": "#f39c12",
    "CASCADE":  "#c0392b",
}
CRISIS_LABELS = {
    "gfc":       "GFC 2008-09",
    "migration": "Migration 2015-16",
    "covid":     "COVID 2020-21",
    "energy":    "Energy 2022-23",
}


# ── Shared loaders ────────────────────────────────────────────

@st.cache_data(ttl=300)
def _load_kreis_profile(_rq):
    return _rq("""
        SELECT p.*
        FROM dri.v_eda_kreis_profile p
    """)

@st.cache_data(ttl=300)
def _load_crisis_heatmap(_rq):
    return _rq("SELECT * FROM dri.v_eda_crisis_heatmap ORDER BY ags_code")

@st.cache_data(ttl=300)
def _load_yearly_cei(_rq):
    return _rq("""
        SELECT y.ags_code, y.year, y.cei_score,
               r.name AS kreis_name,
               LEFT(y.ags_code, 2) AS land_ags
        FROM dri.eda_yearly_cei y
        JOIN dri.regions r ON r.ags_code = y.ags_code
        ORDER BY y.ags_code, y.year
    """)

@st.cache_data(ttl=300)
def _load_recovery(_rq):
    return _rq("""
        SELECT rc.*, r.name AS kreis_name,
               LEFT(rc.ags_code,2) AS land_ags
        FROM dri.eda_recovery rc
        JOIN dri.regions r ON r.ags_code = rc.ags_code
        ORDER BY rc.crisis, rc.ags_code
    """)

@st.cache_data(ttl=300)
def _load_candidates(_rq):
    return _rq("""
        SELECT p.ags_code, p.candidate_score,
               p.pre_cei_rank, p.recovery_rank, p.cei_rank,
               p.ws_a_flag, p.ws_b_flag, p.ws_c_flag, p.ws_d_flag,
               p.ws_count, p.recovery_crisis, p.delta_turnout,
               p.priority_label, p.east_flag,
               r.name AS kreis_name,
               LEFT(r.ags_code, 2) AS land_ags,
               t.quadrant, t.cei_cv, t.n_buffer_crises, t.n_cascade_crises,
               t.fuzzy_nr, t.fuzzy_struct, t.qca_solution_t1
        FROM dri.eda_phase3_candidates p
        JOIN dri.regions r ON r.ags_code = p.ags_code
        LEFT JOIN dri.eda_typology t ON t.ags_code = p.ags_code
        ORDER BY p.candidate_score DESC
    """)


# ══════════════════════════════════════════════════════════════
# PAGE 1: EDA Overview — CEI map + typology
# ══════════════════════════════════════════════════════════════

def render_eda_overview(run_query):
    st.header("🗺️ EDA Overview — Civic Elasticity Typology")
    st.caption("Workstreams A & C: Spatial patterns and CEI-DRI cross-layer classification")

    df = pd.DataFrame(_load_kreis_profile(run_query))
    if df.empty:
        st.warning("No EDA typology data found. Run `python3 load_eda_results.py` first.")
        return

    df["east"] = df["east_flag"].fillna(False)
    df["region"] = df["east"].map({True: "East", False: "West"})

    # ── Metrics row
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Kreise", len(df))
    comp = (df["quadrant"]=="High-CEI/Low-DRI").sum()
    vuln = (df["quadrant"]=="Low-CEI/Low-DRI").sum()
    col2.metric("Civic Compensators", comp, help="High-CEI / Low-DRI quadrant")
    col3.metric("Doubly Vulnerable", vuln, help="Low-CEI / Low-DRI quadrant")
    col4.metric("East Kreise", int(df["east"].sum()))

    st.divider()

    # ── Quadrant scatter
    st.subheader("CEI × DRI Quadrant Map")
    fig = px.scatter(
        df, x="dri_score", y="cei_score",
        color="quadrant",
        color_discrete_map=QUADRANT_COLORS,
        symbol="region",
        hover_data={"kreis_name": True, "ags_code": True,
                    "dri_score": ":.3f", "cei_score": ":.3f",
                    "phase3_score": ":.3f"},
        labels={"dri_score": "DRI (structural deep layer)",
                "cei_score": "CEI (civic elasticity)",
                "quadrant": "Quadrant"},
        title="CEI vs DRI — Quadrant Classification (N=400 Kreise)",
    )
    # Median lines
    fig.add_hline(y=df["cei_score"].median(), line_dash="dash",
                  line_color="gray", opacity=0.5)
    fig.add_vline(x=df["dri_score"].median(), line_dash="dash",
                  line_color="gray", opacity=0.5)
    fig.update_layout(height=500)
    st.plotly_chart(fig, use_container_width=True)

    # ── Quadrant breakdown table
    st.subheader("Quadrant Breakdown")
    quad_stats = (df.groupby(["quadrant","region"])
                  .agg(n=("ags_code","count"),
                       mean_cei=("cei_score","mean"),
                       mean_dri=("dri_score","mean"),
                       mean_volatility=("cei_volatility","mean"))
                  .reset_index())
    quad_stats.columns = ["Quadrant","Region","N","Mean CEI","Mean DRI","Mean Volatility"]
    for col in ["Mean CEI","Mean DRI","Mean Volatility"]:
        quad_stats[col] = quad_stats[col].round(3)
    st.dataframe(quad_stats, use_container_width=True, hide_index=True)

    # ── CEI volatility
    st.subheader("CEI Volatility (Coefficient of Variation, 1996-2024)")
    vol_df = df.dropna(subset=["cei_volatility"])
    fig2 = px.histogram(vol_df, x="cei_volatility", color="region",
                         barmode="overlay", nbins=40,
                         color_discrete_map={"East":"#e74c3c","West":"#3498db"},
                         labels={"cei_volatility":"CV (std/mean CEI)","count":"Kreise"},
                         title="CEI Volatility Distribution — East vs West")
    east_mean = vol_df[vol_df["east"]]["cei_volatility"].mean()
    west_mean = vol_df[~vol_df["east"]]["cei_volatility"].mean()
    fig2.add_annotation(
        x=0.7, y=0.95, xref="paper", yref="paper",
        text=f"East mean CV={east_mean:.3f}<br>West mean CV={west_mean:.3f}",
        showarrow=False, bgcolor="white", bordercolor="gray"
    )
    st.plotly_chart(fig2, use_container_width=True)

    # ── Top/bottom tables
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("**Top 10 Civic Compensators (High-CEI / Low-DRI)**")
        comp_df = (df[df["quadrant"]=="High-CEI/Low-DRI"]
                   .nlargest(10,"cei_score")
                   [["ags_code","kreis_name","cei_score","dri_score","region"]])
        comp_df.columns = ["AGS","Kreis","CEI","DRI","Region"]
        st.dataframe(comp_df.round(3), hide_index=True, use_container_width=True)
    with col_b:
        st.markdown("**Top 10 Doubly Vulnerable (Low-CEI / Low-DRI)**")
        vuln_df = (df[df["quadrant"]=="Low-CEI/Low-DRI"]
                   .nsmallest(10,"cei_score")
                   [["ags_code","kreis_name","cei_score","dri_score","region"]])
        vuln_df.columns = ["AGS","Kreis","CEI","DRI","Region"]
        st.dataframe(vuln_df.round(3), hide_index=True, use_container_width=True)


# ══════════════════════════════════════════════════════════════
# PAGE 2: Crisis Response — heatmap + time series
# ══════════════════════════════════════════════════════════════

def render_eda_crisis(run_query):
    st.header("⚡ Crisis Response Analysis")
    st.caption("Workstream B: Buffer / Cascade classification across four crisis episodes")

    hm = pd.DataFrame(_load_crisis_heatmap(run_query))
    yearly = pd.DataFrame(_load_yearly_cei(run_query))

    if hm.empty:
        st.warning("No crisis response data. Run `python3 load_eda_results.py` first.")
        return

    hm["region"] = hm["land_ags"].isin(EAST_AGS).map({True:"East",False:"West"})

    # ── Metrics
    col1, col2, col3, col4 = st.columns(4)
    consistent_buf = (hm["n_buffer"] >= 3).sum()
    consistent_cas = (hm["n_cascade"] >= 3).sum()
    col1.metric("Consistent Buffers (3+ crises)", consistent_buf)
    col2.metric("Consistent Cascades (3+ crises)", consistent_cas)
    col3.metric("System resilience ratio", f"{consistent_buf}:{consistent_cas}")
    col4.metric("Kreise with full coverage",
                int((hm[["gfc","migration","covid","energy"]].notna().all(axis=1)).sum()))

    st.divider()

    # ── Crisis heatmap
    st.subheader("Crisis Response Heatmap")
    crises = ["gfc","migration","covid","energy"]
    labels = [CRISIS_LABELS[c] for c in crises]

    # Build numeric matrix: BUFFER=1, MODERATE=0, CASCADE=-1
    enc = {"BUFFER":1,"MODERATE":0,"CASCADE":-1}
    matrix = hm[crises].applymap(lambda x: enc.get(x, np.nan) if x else np.nan)

    # Sort by total buffer count
    hm_sorted = hm.assign(**{c: matrix[c] for c in crises}).sort_values(
        "n_buffer", ascending=False)

    # Show summary bar chart by crisis
    crisis_summary = []
    for c in crises:
        col = hm[c].dropna()
        for cls, color in CRISIS_COLORS.items():
            crisis_summary.append({
                "Crisis": CRISIS_LABELS[c],
                "Classification": cls,
                "N": (col == cls).sum(),
            })
    sum_df = pd.DataFrame(crisis_summary)
    fig = px.bar(sum_df, x="Crisis", y="N", color="Classification",
                 color_discrete_map=CRISIS_COLORS,
                 title="Crisis Response Distribution by Episode",
                 labels={"N":"Number of Kreise"})
    st.plotly_chart(fig, use_container_width=True)

    # ── Consistent buffers / cascades
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown(f"**Consistent Buffers (≥3 crises)** — N={consistent_buf}")
        buf_df = hm[hm["n_buffer"]>=3][["ags_code","kreis_name","n_buffer","n_cascade","region"]].copy()
        buf_df.columns = ["AGS","Kreis","Buffers","Cascades","Region"]
        buf_df = buf_df.sort_values("Buffers", ascending=False)
        st.dataframe(buf_df.head(15), hide_index=True, use_container_width=True)
    with col_b:
        st.markdown(f"**Consistent Cascades (≥3 crises)** — N={consistent_cas}")
        cas_df = hm[hm["n_cascade"]>=3][["ags_code","kreis_name","n_buffer","n_cascade","region"]].copy()
        cas_df.columns = ["AGS","Kreis","Buffers","Cascades","Region"]
        cas_df = cas_df.sort_values("Cascades", ascending=False)
        st.dataframe(cas_df.head(15), hide_index=True, use_container_width=True)

    # ── Time series explorer
    st.divider()
    st.subheader("CEI Trajectory Explorer")
    if not yearly.empty:
        selected = st.multiselect(
            "Select Kreise to compare",
            options=sorted(yearly["kreis_name"].unique()),
            default=["Kassel, documenta-Stadt","Vorpommern-Rügen","Flensburg, Stadt"]
                    if all(k in yearly["kreis_name"].values
                           for k in ["Kassel, documenta-Stadt","Vorpommern-Rügen","Flensburg, Stadt"])
                    else yearly["kreis_name"].unique()[:3].tolist()
        )
        if selected:
            traj = yearly[yearly["kreis_name"].isin(selected)]
            fig2 = px.line(traj, x="year", y="cei_score", color="kreis_name",
                           markers=True,
                           title="CEI Trajectories (rank-normalised, annual)",
                           labels={"cei_score":"CEI","year":"Year","kreis_name":"Kreis"})
            # Crisis shading
            for crisis, (y0, y1) in [("GFC",(2008,2009)),("Migration",(2015,2016)),
                                      ("COVID",(2020,2021)),("Energy",(2022,2023))]:
                fig2.add_vrect(x0=y0-0.5, x1=y1+0.5, fillcolor="gray",
                               opacity=0.1, line_width=0,
                               annotation_text=crisis, annotation_position="top left")
            fig2.update_layout(height=400)
            st.plotly_chart(fig2, use_container_width=True)

    # ── East/West crisis comparison
    st.subheader("East vs West Crisis Response")
    ew_data = []
    for c in crises:
        col = hm[[c,"region"]].dropna(subset=[c])
        for region in ["East","West"]:
            sub = col[col["region"]==region][c]
            ew_data.append({
                "Crisis": CRISIS_LABELS[c], "Region": region,
                "Buffer %": (sub=="BUFFER").mean()*100,
                "Cascade %": (sub=="CASCADE").mean()*100,
            })
    ew_df = pd.DataFrame(ew_data)
    fig3 = px.bar(ew_df, x="Crisis", y="Buffer %", color="Region",
                  barmode="group",
                  color_discrete_map={"East":"#e74c3c","West":"#3498db"},
                  title="Buffer Rate (%) by Crisis and Region")
    st.plotly_chart(fig3, use_container_width=True)


# ══════════════════════════════════════════════════════════════
# PAGE 3: Recovery Analysis
# ══════════════════════════════════════════════════════════════

def render_eda_recovery(run_query):
    st.header("📈 Turnout Recovery Analysis")
    st.caption("Workstream D: Pre-crisis CEI as predictor of post-crisis voter turnout recovery")

    rec = pd.DataFrame(_load_recovery(run_query))
    if rec.empty:
        st.warning("No recovery data. Run `python3 load_eda_results.py` first.")
        return

    rec["region"] = rec["land_ags"].isin(EAST_AGS).map({True:"East",False:"West"})

    # ── Crisis selector
    available_crises = sorted(rec["crisis"].unique())
    crisis_sel = st.selectbox(
        "Crisis episode",
        options=available_crises,
        format_func=lambda x: CRISIS_LABELS.get(x, x)
    )

    sub = rec[rec["crisis"]==crisis_sel].copy()

    # ── Metrics
    col1, col2, col3 = st.columns(3)
    col1.metric("Kreise with data", len(sub))
    col2.metric("System Δ turnout", f"{sub['delta_turnout'].mean():+.2f}%")
    r_val = sub[["pre_cei","delta_turnout"]].dropna()
    if len(r_val) > 10:
        from scipy.stats import pearsonr
        r, p = pearsonr(r_val["pre_cei"], r_val["delta_turnout"])
        col3.metric("r(pre-CEI, Δturnout)", f"{r:.3f}",
                    delta=f"p={p:.3f}", delta_color="off")

    st.divider()

    # ── Scatter: pre-CEI vs recovery
    fig = px.scatter(
        sub.dropna(subset=["pre_cei","delta_turnout"]),
        x="pre_cei", y="delta_turnout",
        color="region",
        color_discrete_map={"East":"#e74c3c","West":"#3498db"},
        hover_data={"kreis_name":True, "ags_code":True,
                    "pre_cei":":.3f", "delta_turnout":":.2f",
                    "cei_quartile":True},
        labels={"pre_cei":"Pre-crisis CEI","delta_turnout":"Δ Turnout (pct pts)"},
        title=f"Pre-Crisis CEI vs Turnout Recovery — {CRISIS_LABELS.get(crisis_sel,crisis_sel)}",
        trendline="ols",
    )
    fig.add_hline(y=0, line_dash="dash", line_color="gray", opacity=0.5)
    st.plotly_chart(fig, use_container_width=True)

    # ── Quartile breakdown
    st.subheader("Recovery by CEI Quartile")
    q_stats = (sub.dropna(subset=["cei_quartile","delta_turnout"])
               .groupby("cei_quartile")
               .agg(n=("ags_code","count"),
                    mean_pre_cei=("pre_cei","mean"),
                    mean_delta=("delta_turnout","mean"),
                    std_delta=("delta_turnout","std"))
               .reset_index())
    q_stats.columns = ["Quartile","N","Mean Pre-CEI","Mean Δ Turnout","Std Δ Turnout"]
    q_stats["Quartile"] = q_stats["Quartile"].map({
        1:"Q1 (low CEI)",2:"Q2",3:"Q3",4:"Q4 (high CEI)"})

    fig2 = px.bar(q_stats, x="Quartile", y="Mean Δ Turnout",
                  error_y="Std Δ Turnout",
                  color="Mean Δ Turnout",
                  color_continuous_scale=["#e74c3c","#f39c12","#2ecc71"],
                  title="Mean Turnout Change by Pre-Crisis CEI Quartile")
    fig2.add_hline(y=0, line_dash="dash", line_color="gray")
    st.plotly_chart(fig2, use_container_width=True)
    st.dataframe(q_stats.round(3), hide_index=True, use_container_width=True)

    # ── WS-D honest null result note
    with st.expander("⚠️ Methodological note (WS-D finding)", expanded=False):
        st.markdown("""
        **Ceiling effect:** High-CEI Kreise that surged most in pre-crisis elections
        show regression-to-mean in post-crisis elections. The negative correlation
        in the COVID crisis (r=−0.22, p=0.008) reflects bounded elasticity, not
        a failure of the Aquifer framework.

        **Null result (incremental R²):** CEI adds ΔR²=0.5% (F=0.95, p=0.33) beyond
        lagged turnout and structural layer. Voter turnout is a coarse proxy for
        civic recovery. Chapter 4 will use panel models with civic engagement outcomes
        rather than inter-election turnout change scores.
        """)

    # ── Top/bottom recovery tables
    st.subheader("Recovery Rankings")
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("**Fastest recovery (top 10)**")
        top = sub.nlargest(10,"delta_turnout")[
            ["ags_code","kreis_name","pre_cei","turnout_pre","turnout_post","delta_turnout","region"]]
        top.columns = ["AGS","Kreis","Pre-CEI","Pre BTW%","Post BTW%","Δ","Region"]
        st.dataframe(top.round(2), hide_index=True, use_container_width=True)
    with col_b:
        st.markdown("**Slowest recovery (bottom 10)**")
        bot = sub.nsmallest(10,"delta_turnout")[
            ["ags_code","kreis_name","pre_cei","turnout_pre","turnout_post","delta_turnout","region"]]
        bot.columns = ["AGS","Kreis","Pre-CEI","Pre BTW%","Post BTW%","Δ","Region"]
        st.dataframe(bot.round(2), hide_index=True, use_container_width=True)


# ══════════════════════════════════════════════════════════════
# PAGE 4: Phase 3 Candidates + QCA
# ══════════════════════════════════════════════════════════════

def render_eda_phase3(run_query):
    st.header("🎯 Phase 3 Candidates & QCA Configuration")
    st.caption("Workstreams D & E: Cross-workstream candidate ranking and fuzzy-set typology")

    cand = pd.DataFrame(_load_candidates(run_query))
    if cand.empty:
        st.warning("No Phase 3 candidate data. Run `python3 load_eda_results.py` first.")
        return

    cand["region"] = cand["east_flag"].map({True:"East",False:"West"})

    # ── QCA summary
    st.subheader("QCA Result — NR * ~EAST Configuration")
    with st.expander("Key findings from WS-E (fsQCA)", expanded=True):
        col1, col2, col3 = st.columns(3)
        col1.metric("Solution", "T1: NR × ~EAST")
        col2.metric("Consistency", "0.851")
        col3.metric("Coverage", "0.678")
        st.markdown("""
        **Core finding:** All sufficient configurations are Western (EAST=0).
        ~EAST reaches necessity consistency 0.899 — near-necessary condition for
        high civic elasticity. No combination of conditions is sufficient for
        Eastern Kreise (largest East config: cons=0.364).

        > *"Eastern Kreise operate under a fundamentally different configurational
        logic — not merely a West > East gradient but configurational asymmetry
        between post-transition and established civic systems."*

        **Construct validity caveat:** NR is a dimension of CEI (the outcome),
        creating partial construct contamination. Treat NR×~EAST as hypothesis-
        generating, not confirmatory. Phase 3 process-tracing should test the
        NR mechanism explicitly.
        """)

    st.divider()

    # ── Candidate ranking table
    st.subheader("Phase 3 Candidate Ranking (cross-workstream)")
    top_n = st.slider("Show top N candidates", 10, 50, 20)
    show_df = cand.head(top_n)[
        ["ags_code","kreis_name","region","candidate_score",
         "ws_count","pre_cei_rank","recovery_rank","cei_rank",
         "n_buffer_crises","n_cascade_crises","qca_solution_t1",
         "priority_label"]
    ].copy()
    show_df.columns = ["AGS","Kreis","Region","Score","WS count",
                        "Pre-CEI rank","Recovery rank","CEI rank",
                        "Buffer crises","Cascade crises","QCA T1 memb","Notes"]
    show_df["Score"] = show_df["Score"].round(3)
    show_df["QCA T1 memb"] = show_df["QCA T1 memb"].round(3)

    # Colour by ws_count
    st.dataframe(
        show_df.style.background_gradient(subset=["Score","WS count"], cmap="YlGn"),
        hide_index=True, use_container_width=True
    )

    # ── Candidate score distribution
    st.subheader("Score Distribution")
    fig = px.scatter(
        cand, x="candidate_score", y="qca_solution_t1",
        color="region",
        color_discrete_map={"East":"#e74c3c","West":"#3498db"},
        size="ws_count", size_max=15,
        hover_data={"kreis_name":True,"ags_code":True,
                    "candidate_score":":.3f","qca_solution_t1":":.3f",
                    "ws_count":True},
        labels={"candidate_score":"Phase 3 candidate score",
                "qca_solution_t1":"QCA T1 membership (NR × ~EAST)"},
        title="Phase 3 Score vs QCA T1 Membership",
    )
    fig.add_hline(y=0.5, line_dash="dash", line_color="gray", opacity=0.5,
                  annotation_text="QCA crossover (0.5)")
    st.plotly_chart(fig, use_container_width=True)

    # ── QCA fuzzy scores explorer
    st.divider()
    st.subheader("QCA Fuzzy Membership Explorer")
    conditions = {
        "fuzzy_ar": "AR (Associational Regeneration)",
        "fuzzy_bc": "BC (Bridging Capital)",
        "fuzzy_nr": "NR (Normative Renegotiation)",
        "fuzzy_struct": "STRUCT (Deep structural layer)",
        "fuzzy_cei": "CEI (Civic Elasticity — outcome)",
    }
    cond_sel = st.selectbox("Condition", list(conditions.keys()),
                             format_func=lambda x: conditions[x])
    profile = pd.DataFrame(_load_kreis_profile(run_query))

    if not profile.empty and cond_sel in profile.columns:
        profile["region"] = profile["land_ags"].isin(EAST_AGS).map({True:"East",False:"West"})
        fig2 = px.histogram(
            profile.dropna(subset=[cond_sel]),
            x=cond_sel, color="region", nbins=30, barmode="overlay",
            color_discrete_map={"East":"#e74c3c","West":"#3498db"},
            labels={cond_sel: f"Fuzzy membership — {conditions[cond_sel]}",
                    "count":"Kreise"},
            title=f"Fuzzy Membership Distribution: {conditions[cond_sel]}"
        )
        fig2.add_vline(x=0.5, line_dash="dash", line_color="gray",
                       annotation_text="Crossover (0.5)")
        st.plotly_chart(fig2, use_container_width=True)

    # ── Priority case profiles
    st.divider()
    st.subheader("Priority Case Profiles")
    priority_cases = cand[cand["ws_count"] >= 2].head(8)
    if len(priority_cases) > 0:
        cols = st.columns(min(4, len(priority_cases)))
        for i, (_, row) in enumerate(priority_cases.iterrows()):
            with cols[i % 4]:
                st.markdown(f"**{row['kreis_name']}**")
                st.markdown(f"AGS: `{row['ags_code']}` — {row['region']}")
                st.metric("Score", f"{row['candidate_score']:.3f}")
                st.metric("WS count", int(row["ws_count"]))
                if row["priority_label"]:
                    st.caption(row["priority_label"])
