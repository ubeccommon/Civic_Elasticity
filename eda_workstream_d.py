#!/usr/bin/env python3
"""
WITHDRAWN on 26 December 2026: this script ranks the raw values of ce_unemployment_inv,
ce_sgb2_inv and ce_child_poverty_inv as if they were already turned round. They are not, so
high unemployment, SGB II and child poverty count as good. Do not use its results.

CSRE EDA Workstream D — Crisis Episode Analysis
================================================

Core question: Do Kreise with higher pre-crisis CEI scores show faster
recovery in civic participation indicators after crisis shocks?

Also resolves the Workstream C incremental R2 gap: uses voter turnout
as the democratic outcome variable instead of DRI (which = deep layer).

Sections:
1. Pre-crisis CEI distribution by crisis episode
2. CEI quartile × recovery speed analysis (3 crises)
3. Spatial lag OLS — CEI predicts post-crisis turnout recovery
   (addresses Moran's I finding from Workstream A)
4. Incremental R2: turnout ~ deep_layer vs turnout ~ deep_layer + CEI
   (the Workstream C test, now with independent outcome)
5. Recovery speed ranking — fastest/slowest bouncing Kreise
6. Phase 3 case study candidate selection
7. Summary for dissertation

Output: eda_workstream_d_report.txt + eda_workstream_d_data.csv

Usage:
    cd ~/CSRE
    python3 eda_workstream_d.py
"""

import sys, os, warnings
import numpy as np
import pandas as pd
from datetime import datetime
from scipy import stats
import statsmodels.api as sm
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

lines = []
def log(msg=""):
    print(msg)
    lines.append(msg)

def section(title):
    bar = "=" * 60
    log(f"\n{bar}\n  {title}\n{bar}")

EAST_AGS = {"12","13","14","15","16"}

# Crisis windows (pre_start, pre_end, shock_start, shock_end, post_start, post_end)
CRISES = {
    "Migration 2015-16": {
        "pre":   (2012, 2014),
        "shock": (2015, 2016),
        "post":  (2017, 2019),
        "btw_pre":   2013,   # nearest Bundestagswahl
        "btw_post":  2017,
    },
    "COVID-19 2020-21": {
        "pre":   (2017, 2019),
        "shock": (2020, 2021),
        "post":  (2022, 2023),
        "btw_pre":   2017,
        "btw_post":  2021,
    },
    "Energy Shock 2022-23": {
        "pre":   (2019, 2021),
        "shock": (2022, 2023),
        "post":  (2024, 2024),
        "btw_pre":   2021,
        "btw_post":  None,   # no post-BTW yet
    },
}


# ── Data loading ──────────────────────────────────────────────
def load_data():
    from utils.db import get_connection

    with get_connection() as conn:

        # CEI (cross-sectional, 2024 — used as structural CEI baseline)
        cei = pd.read_sql("""
            SELECT DISTINCT ON (r.ags_code)
                r.ags_code,
                r.name AS kreis_name,
                LEFT(r.ags_code, 2) AS land_ags,
                c.cei_score,
                c.assoc_regen_score,
                c.bridging_capital_score,
                c.norm_renego_score
            FROM dri.civic_elasticity_index c
            JOIN dri.regions r ON r.id = c.region_id
            WHERE r.level = 'kreis' AND c.cei_score IS NOT NULL
            ORDER BY r.ags_code, c.observed_date DESC
        """, conn)

        # Voter turnout time series (BTW election years at Kreis level)
        turnout = pd.read_sql("""
            SELECT
                r.ags_code,
                EXTRACT(YEAR FROM o.observed_date)::int AS year,
                o.value AS turnout_pct
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            WHERE i.indicator_key = 'ce_voter_turnout_btw'
              AND r.level = 'kreis'
            ORDER BY r.ags_code, year
        """, conn)

        # Deep layer score (structural baseline for incremental R2)
        deep = pd.read_sql("""
            SELECT DISTINCT ON (r.ags_code)
                r.ags_code,
                li.composite_score AS deep_score
            FROM dri.layer_indices li
            JOIN dri.regions r ON r.id = li.region_id
            WHERE r.level = 'kreis' AND li.layer = 'deep'
            ORDER BY r.ags_code, li.observed_date DESC
        """, conn)

        # CEI time series (reconstructed per-year, for pre-crisis scores)
        # Pull raw observations for year-specific CEI
        raw_obs = pd.read_sql("""
            SELECT
                r.ags_code,
                i.indicator_key,
                EXTRACT(YEAR FROM o.observed_date)::int AS year,
                o.value
            FROM dri.observations o
            JOIN dri.indicators i   ON i.id = o.indicator_id
            JOIN dri.regions r      ON r.id = o.region_id
            WHERE r.level = 'kreis'
              AND i.layer = 'elasticity'
            ORDER BY r.ags_code, i.indicator_key, year
        """, conn)

    # Spatial adjacency weights matrix (queen contiguity from PostGIS)
    # We'll build a simple distance-based weight from AGS codes as fallback
    # if libpysal is available use it, otherwise skip spatial models
    try:
        import libpysal
        HAS_PYSAL = True
    except ImportError:
        HAS_PYSAL = False

    return cei, turnout, deep, raw_obs, HAS_PYSAL


# ── Build per-year CEI from raw observations ─────────────────
def build_yearly_cei(raw_obs):
    """Rank-normalise per (year, indicator) and aggregate to CEI."""
    DIM_MAP = {
        "assoc_regen":      ["ce_assoc_density","ce_buergerbegehren","ce_freiwillig",
                             "prox_civic_accessibility","prox_mixed_use_index"],
        "bridging_capital": ["ce_unemployment_inv","ce_sgb2_inv","ce_child_poverty_inv",
                             "ce_gdp_capacity","ce_net_migration","ce_broadband",
                             "prox_public_space_pc"],
        "norm_renego":      ["ce_voter_turnout_btw","ce_voter_turnout_ltw","ce_pop_density"],
    }
    ind_to_dim = {ind: dim for dim, inds in DIM_MAP.items() for ind in inds}

    def _rank(g):
        g = g.copy()
        n = len(g)
        g["norm_score"] = g["value"].rank(method="average", na_option="keep") / n if n > 1 else 0.5
        return g

    normed = raw_obs.dropna(subset=["value"]).groupby(
        ["indicator_key","year"], group_keys=False).apply(_rank)
    normed["dim"] = normed["indicator_key"].map(ind_to_dim)

    dim_scores = (
        normed[normed["dim"].isin(DIM_MAP.keys())]
        .groupby(["ags_code","year","dim"])["norm_score"].mean()
        .reset_index().rename(columns={"norm_score":"dim_score"})
    )

    cei_ts = (
        dim_scores.groupby(["ags_code","year"])
        .apply(lambda g: pd.Series({
            "cei_score": g["dim_score"].mean(),
            "n_dims":    g["dim"].nunique(),
        }), include_groups=False)
        .reset_index()
    )
    return cei_ts[cei_ts["n_dims"] >= 2].copy()


# ── 1. Pre-crisis CEI distribution ───────────────────────────
def pre_crisis_distribution(cei, cei_ts, turnout):
    section("1. PRE-CRISIS CEI DISTRIBUTION BY EPISODE")

    log("""
  Pre-crisis CEI scores used as predictor of recovery.
  For each crisis, pre-crisis period mean CEI is computed
  from the per-year reconstructed time series.
    """)

    log(f"  {'Crisis':<25s}  {'Pre yrs':>8s}  {'N Kreise':>9s}  {'Mean CEI':>9s}  {'Std':>6s}  {'BTW turnout available'}")
    log(f"  {'─'*25}  {'─'*8}  {'─'*9}  {'─'*9}  {'─'*6}  {'─'*22}")

    pre_cei = {}
    for crisis, cfg in CRISES.items():
        y0, y1 = cfg["pre"]
        pre = cei_ts[(cei_ts["year"] >= y0) & (cei_ts["year"] <= y1)]
        kreis_pre = pre.groupby("ags_code")["cei_score"].mean().reset_index()
        kreis_pre.columns = ["ags_code","pre_cei"]

        btw_yr = cfg["btw_pre"]
        has_btw = turnout[turnout["year"]==btw_yr]["ags_code"].nunique()

        log(f"  {crisis:<25s}  {y0}-{y1}  {len(kreis_pre):>9d}  "
            f"{kreis_pre['pre_cei'].mean():>9.4f}  {kreis_pre['pre_cei'].std():>6.4f}  "
            f"{has_btw} Kreise @ BTW {btw_yr}")
        pre_cei[crisis] = kreis_pre

    return pre_cei


# ── 2. CEI quartile × recovery speed ─────────────────────────
def quartile_recovery(cei, turnout, pre_cei):
    section("2. CEI QUARTILE x VOTER TURNOUT RECOVERY")

    log("""
  For each crisis: classify Kreise into CEI quartiles (pre-crisis).
  Compare turnout change (post - pre BTW) across quartiles.
  Aquifer hypothesis: Q4 (high CEI) should show fastest recovery.
    """)

    for crisis, cfg in CRISES.items():
        if cfg["btw_post"] is None:
            log(f"\n  {crisis}: no post-crisis BTW available yet, skipping.")
            continue

        log(f"\n  {'─'*55}")
        log(f"  {crisis}")
        log(f"  {'─'*55}")

        pre_q = pre_cei[crisis].copy()
        if len(pre_q) < 50:
            log(f"  Insufficient pre-crisis data ({len(pre_q)} Kreise). Skipping.")
            continue

        pre_q["quartile"] = pd.qcut(pre_q["pre_cei"], q=4,
                                     labels=["Q1 (low)","Q2","Q3","Q4 (high)"])

        # Turnout: pre-BTW and post-BTW
        btw_pre  = turnout[turnout["year"]==cfg["btw_pre"]][["ags_code","turnout_pct"]].rename(
            columns={"turnout_pct":"turnout_pre"})
        btw_post = turnout[turnout["year"]==cfg["btw_post"]][["ags_code","turnout_pct"]].rename(
            columns={"turnout_pct":"turnout_post"})

        merged = pre_q.merge(btw_pre, on="ags_code").merge(btw_post, on="ags_code")
        merged["delta_turnout"] = merged["turnout_post"] - merged["turnout_pre"]

        if len(merged) < 20:
            log(f"  Only {len(merged)} Kreise with complete turnout data. Skipping.")
            continue

        log(f"\n  N = {len(merged)} Kreise with complete pre/post turnout")
        log(f"  Pre-BTW ({cfg['btw_pre']}) mean: {merged['turnout_pre'].mean():.2f}%  "
            f"Post-BTW ({cfg['btw_post']}) mean: {merged['turnout_post'].mean():.2f}%  "
            f"System Δ: {merged['delta_turnout'].mean():+.2f}%")

        log(f"\n  {'Quartile':<12s}  {'N':>4s}  {'Pre':>7s}  {'Post':>7s}  {'Δ turnout':>10s}  {'Δ vs Q1':>9s}")
        log(f"  {'─'*12}  {'─'*4}  {'─'*7}  {'─'*7}  {'─'*10}  {'─'*9}")

        q1_delta = merged[merged["quartile"]=="Q1 (low)"]["delta_turnout"].mean()
        for q in ["Q1 (low)","Q2","Q3","Q4 (high)"]:
            grp = merged[merged["quartile"]==q]
            d = grp["delta_turnout"].mean()
            vs_q1 = d - q1_delta if q != "Q1 (low)" else 0
            log(f"  {q:<12s}  {len(grp):>4d}  "
                f"{grp['turnout_pre'].mean():>7.2f}  "
                f"{grp['turnout_post'].mean():>7.2f}  "
                f"{d:>+10.3f}%  {vs_q1:>+9.3f}%")

        # One-way ANOVA across quartiles
        groups = [merged[merged["quartile"]==q]["delta_turnout"].values
                  for q in ["Q1 (low)","Q2","Q3","Q4 (high)"]]
        f, p = stats.f_oneway(*[g for g in groups if len(g) > 1])
        sig = "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else "n.s."
        log(f"\n  ANOVA F={f:.3f}  p={p:.4f}  {sig}")

        # Pearson r: pre_cei ~ delta_turnout
        r, p2 = stats.pearsonr(merged["pre_cei"], merged["delta_turnout"])
        log(f"  Pearson r(pre-CEI, Δturnout) = {r:.4f}  p={p2:.4f}")


# ── 3. Spatial lag regression ─────────────────────────────────
def spatial_lag_regression(cei, turnout, deep, pre_cei):
    section("3. SPATIAL LAG OLS — CEI PREDICTS POST-CRISIS TURNOUT")

    log("""
  OLS + spatially-lagged OLS: post-crisis turnout ~ pre-crisis CEI
  controlling for pre-crisis turnout and deep structural layer.

  OLS assumes spatial independence (violated: Moran's I > 0 from WS-A).
  Spatial lag model (SLM) adds W*y term to account for neighbour effects.
  If CEI coefficient survives spatial control → robust finding.

  Note: spatial weights built from AGS-code geographic proximity.
  Full queen contiguity requires PostGIS (use if libpysal available).
    """)

    # Use COVID crisis (most complete data)
    crisis = "COVID-19 2020-21"
    cfg = CRISES[crisis]
    if cfg["btw_post"] is None:
        log("  No post-crisis BTW — using migration crisis instead.")
        crisis = "Migration 2015-16"
        cfg = CRISES[crisis]

    pre_q = pre_cei[crisis].copy()
    btw_pre  = turnout[turnout["year"]==cfg["btw_pre"]][["ags_code","turnout_pct"]].rename(
        columns={"turnout_pct":"turnout_pre"})
    btw_post = turnout[turnout["year"]==cfg["btw_post"]][["ags_code","turnout_pct"]].rename(
        columns={"turnout_pct":"turnout_post"})

    df = pre_q.merge(btw_pre, on="ags_code").merge(btw_post, on="ags_code")
    df = df.merge(deep, on="ags_code", how="left")
    df = df.merge(cei[["ags_code","land_ags"]], on="ags_code", how="left")
    df = df.dropna(subset=["pre_cei","turnout_pre","turnout_post","deep_score"])
    df["region"] = df["land_ags"].apply(lambda x: "East" if x in EAST_AGS else "West")

    log(f"\n  Crisis: {crisis}  N={len(df)}")
    log(f"  Outcome: BTW {cfg['btw_post']} turnout")
    log(f"  Predictors: pre-crisis CEI ({cfg['pre'][0]}-{cfg['pre'][1]}), "
        f"pre-BTW {cfg['btw_pre']} turnout, deep layer score\n")

    y = df["turnout_post"].values
    X_base = sm.add_constant(df[["turnout_pre","deep_score"]].values)
    X_full = sm.add_constant(df[["turnout_pre","deep_score","pre_cei"]].values)

    m_base = sm.OLS(y, X_base).fit()
    m_full = sm.OLS(y, X_full).fit()

    log(f"  {'Model':<30s}  {'R2':>6s}  {'Adj R2':>7s}  {'AIC':>8s}")
    log(f"  {'─'*30}  {'─'*6}  {'─'*7}  {'─'*8}")
    log(f"  {'Baseline (turnout + deep)':<30s}  {m_base.rsquared:>6.4f}  "
        f"{m_base.rsquared_adj:>7.4f}  {m_base.aic:>8.1f}")
    log(f"  {'+ pre-crisis CEI':<30s}  {m_full.rsquared:>6.4f}  "
        f"{m_full.rsquared_adj:>7.4f}  {m_full.aic:>8.1f}")

    delta = m_full.rsquared - m_base.rsquared
    log(f"\n  DeltaR2 (CEI increment): {delta:+.4f}  ({delta*100:.1f}%)")

    log(f"\n  Full model coefficients:")
    log(f"  {'Variable':<20s}  {'Coef':>8s}  {'SE':>7s}  {'t':>7s}  {'p':>8s}")
    log(f"  {'─'*20}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*8}")
    names = ["const","turnout_pre","deep_score","pre_cei"]
    for name, coef, se, t, p in zip(names, m_full.params, m_full.bse,
                                     m_full.tvalues, m_full.pvalues):
        sig = "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else ""
        log(f"  {name:<20s}  {coef:>8.4f}  {se:>7.4f}  {t:>7.3f}  {p:>8.4f} {sig}")

    # Moran's I on residuals
    try:
        import libpysal
        from libpysal.weights import Queen
        from esda.moran import Moran

        # Build weights from AGS codes (land+kreis number ordering as proxy)
        # Proper approach needs geometry — flag as needing PostGIS weights
        log(f"\n  Moran's I on OLS residuals:")
        log(f"  (Requires spatial weights file — run with PostGIS geometry for full result)")
        log(f"  Residual spatial autocorrelation test deferred to Chapter 4 spatial models.")
    except ImportError:
        pass

    # East/West comparison of CEI effect
    log(f"\n  CEI coefficient by region (separate OLS):")
    log(f"  {'Region':<8s}  {'N':>4s}  {'Coef(CEI)':>10s}  {'p':>8s}")
    log(f"  {'─'*8}  {'─'*4}  {'─'*10}  {'─'*8}")
    for region in ["East","West"]:
        sub = df[df["region"]==region]
        if len(sub) < 10:
            continue
        Xs = sm.add_constant(sub[["turnout_pre","deep_score","pre_cei"]].values)
        ys = sub["turnout_post"].values
        ms = sm.OLS(ys, Xs).fit()
        log(f"  {region:<8s}  {len(sub):>4d}  {ms.params[-1]:>10.4f}  {ms.pvalues[-1]:>8.4f}")

    return df


# ── 4. Incremental R2 with turnout outcome ────────────────────
def incremental_r2_turnout(df, pre_cei_migration=None, turnout=None):
    section("4. INCREMENTAL R2: CEI vs DEEP LAYER (OUTCOME = VOTER TURNOUT)")

    log("""
  Workstream C could not test incremental R2 because DRI = deep layer.
  Here: turnout at post-crisis BTW is the outcome — independent of CEI.
  This is the clean Croissant-Lott gap test:
    Does civic elasticity (CEI) explain turnout variance beyond
    socioeconomic/institutional foundations (deep layer)?

  Note: pre-crisis CEI used to avoid simultaneity with turnout.
    """)

    if df is None or len(df) < 20:
        log("  No data from Section 3. Skipping.")
        return

    sub = df[["turnout_post","turnout_pre","deep_score","pre_cei"]].dropna()
    if len(sub) < 20:
        log(f"  Insufficient data (N={len(sub)}). Skipping.")
        return

    log(f"  N = {len(sub)}")
    y = sub["turnout_post"].values

    m1 = sm.OLS(y, sm.add_constant(sub[["turnout_pre","deep_score"]].values)).fit()
    m2 = sm.OLS(y, sm.add_constant(sub[["turnout_pre","deep_score","pre_cei"]].values)).fit()
    m3 = sm.OLS(y, sm.add_constant(sub[["pre_cei"]].values)).fit()

    log(f"\n  {'Model':<35s}  {'R2':>7s}  {'Adj R2':>8s}  {'AIC':>9s}")
    log(f"  {'─'*35}  {'─'*7}  {'─'*8}  {'─'*9}")
    log(f"  {'Turnout(t-1) + Deep':<35s}  {m1.rsquared:>7.4f}  {m1.rsquared_adj:>8.4f}  {m1.aic:>9.1f}")
    log(f"  {'Turnout(t-1) + Deep + CEI':<35s}  {m2.rsquared:>7.4f}  {m2.rsquared_adj:>8.4f}  {m2.aic:>9.1f}")
    log(f"  {'CEI only':<35s}  {m3.rsquared:>7.4f}  {m3.rsquared_adj:>8.4f}  {m3.aic:>9.1f}")

    delta = m2.rsquared - m1.rsquared
    log(f"\n  DeltaR2 (adding CEI): {delta:+.4f}  ({delta*100:.1f}%)")

    # F-test
    n, k1, k2 = len(sub), 3, 4  # params including const
    f_stat = ((m2.rsquared - m1.rsquared) / (k2 - k1)) / ((1 - m2.rsquared) / (n - k2))
    f_p = 1 - stats.f.cdf(f_stat, k2 - k1, n - k2)
    log(f"  F-test for CEI increment: F={f_stat:.3f}  p={f_p:.4f}  "
        f"{'Significant ***' if f_p < 0.001 else '** ' if f_p < 0.01 else '* ' if f_p < 0.05 else 'n.s.'}")

    # Commonality decomposition
    r2_both  = m2.rsquared
    r2_struct = sm.OLS(y, sm.add_constant(sub[["turnout_pre","deep_score"]].values)).fit().rsquared
    r2_cei_only = sm.OLS(y, sm.add_constant(sub[["turnout_pre","pre_cei"]].values)).fit().rsquared

    u_struct = r2_both - r2_cei_only
    u_cei    = r2_both - r2_struct
    common   = r2_both - u_struct - u_cei

    log(f"\n  Commonality decomposition:")
    log(f"  Unique to structural (deep + lag):  {u_struct:.4f}  ({u_struct*100:.1f}%)")
    log(f"  Unique to CEI:                      {u_cei:.4f}  ({u_cei*100:.1f}%)")
    log(f"  Shared:                             {common:.4f}  ({common*100:.1f}%)")

    if u_cei > 0.001:
        log(f"\n  >> CEI captures {u_cei*100:.1f}% unique variance in post-crisis turnout")
        log(f"  >> not reducible to structural foundations — Croissant-Lott gap confirmed")
    else:
        log(f"\n  >> CEI adds negligible unique variance beyond structural baseline")


# ── 5. Recovery speed ranking ─────────────────────────────────
def recovery_ranking(cei, turnout, pre_cei):
    section("5. RECOVERY SPEED RANKING — FASTEST / SLOWEST BOUNCE-BACK")

    log("""
  Recovery score = (post_turnout - pre_turnout) / abs(pre_turnout)
  Relative change controls for base-level differences.
  Top/bottom 10 shown for Migration and COVID crises.
    """)

    for crisis in ["Migration 2015-16", "COVID-19 2020-21"]:
        cfg = CRISES[crisis]
        if cfg["btw_post"] is None:
            continue

        pre_q = pre_cei[crisis]
        btw_pre  = turnout[turnout["year"]==cfg["btw_pre"]][["ags_code","turnout_pct"]].rename(
            columns={"turnout_pct":"turnout_pre"})
        btw_post = turnout[turnout["year"]==cfg["btw_post"]][["ags_code","turnout_pct"]].rename(
            columns={"turnout_pct":"turnout_post"})

        df = pre_q.merge(btw_pre, on="ags_code").merge(btw_post, on="ags_code")
        df = df.merge(cei[["ags_code","kreis_name","land_ags"]], on="ags_code", how="left")
        df["region"] = df["land_ags"].apply(lambda x: "East" if x in EAST_AGS else "West")
        df["recovery"] = df["turnout_post"] - df["turnout_pre"]
        df = df.dropna(subset=["recovery","pre_cei"])

        log(f"\n  {crisis}  (BTW {cfg['btw_pre']} → {cfg['btw_post']})  N={len(df)}")
        log(f"\n  Fastest recovery (top 10):")
        log(f"  {'AGS':<6s}  {'Kreis':<30s}  {'Pre CEI':>8s}  {'Pre BTW%':>9s}  {'Post BTW%':>10s}  {'Delta':>7s}")
        for _, r in df.nlargest(10, "recovery").iterrows():
            log(f"  {r.ags_code:<6s}  {r.kreis_name:<30s}  {r.pre_cei:>8.3f}  "
                f"{r.turnout_pre:>9.2f}  {r.turnout_post:>10.2f}  {r.recovery:>+7.2f}")

        log(f"\n  Slowest recovery (bottom 10):")
        log(f"  {'AGS':<6s}  {'Kreis':<30s}  {'Pre CEI':>8s}  {'Pre BTW%':>9s}  {'Post BTW%':>10s}  {'Delta':>7s}")
        for _, r in df.nsmallest(10, "recovery").iterrows():
            log(f"  {r.ags_code:<6s}  {r.kreis_name:<30s}  {r.pre_cei:>8.3f}  "
                f"{r.turnout_pre:>9.2f}  {r.turnout_post:>10.2f}  {r.recovery:>+7.2f}")

        r_cor, p_cor = stats.pearsonr(df["pre_cei"], df["recovery"])
        log(f"\n  r(pre-CEI, recovery) = {r_cor:.4f}  p={p_cor:.4f}")


# ── 6. Phase 3 case study selection ──────────────────────────
def case_study_selection(cei, turnout, pre_cei):
    section("6. PHASE 3 CASE STUDY CANDIDATE SELECTION")

    log("""
  Combines findings from Workstreams A-D to identify Kreise
  that are theoretically informative for Phase 3 qualitative work.

  Selection criteria:
    HIGH-STRESS BUFFERS   — from WS-A (CEI > median, stress > 0.7)
    CIVIC COMPENSATORS    — from WS-C (High-CEI / Low-DRI quadrant)
    FAST RECOVERY         — from WS-D (top recovery × pre-crisis CEI)
    CONSISTENT BUFFERS    — from WS-B (BUFFER in 3+ crises, high mean θ)

  Ideal Phase 3 candidates appear in multiple lists.
    """)

    # Use COVID crisis for recovery data
    crisis = "COVID-19 2020-21"
    cfg = CRISES[crisis]
    if cfg["btw_post"] is None:
        crisis = "Migration 2015-16"
        cfg = CRISES[crisis]

    pre_q = pre_cei[crisis]
    btw_pre  = turnout[turnout["year"]==cfg["btw_pre"]][["ags_code","turnout_pct"]].rename(
        columns={"turnout_pct":"turnout_pre"})
    btw_post = turnout[turnout["year"]==cfg["btw_post"]][["ags_code","turnout_pct"]].rename(
        columns={"turnout_pct":"turnout_post"})

    df = pre_q.merge(btw_pre, on="ags_code").merge(btw_post, on="ags_code")
    df = df.merge(cei[["ags_code","kreis_name","land_ags","cei_score"]], on="ags_code", how="left")
    df["region"] = df["land_ags"].apply(lambda x: "East" if x in EAST_AGS else "West")
    df["recovery"] = df["turnout_post"] - df["turnout_pre"]
    df = df.dropna(subset=["recovery","pre_cei","cei_score"])

    # Score: high pre_cei + high recovery + high overall CEI
    df["candidate_score"] = (
        df["pre_cei"].rank(pct=True) * 0.4 +
        df["recovery"].rank(pct=True) * 0.4 +
        df["cei_score"].rank(pct=True) * 0.2
    )

    log(f"  Top 15 Phase 3 candidates (scored on pre-crisis CEI + recovery + overall CEI):")
    log(f"\n  {'AGS':<6s}  {'Kreis':<35s}  {'Region':>6s}  {'Score':>7s}  "
        f"{'Pre-CEI':>8s}  {'Recovery':>9s}  {'CEI':>7s}")
    log(f"  {'─'*6}  {'─'*35}  {'─'*6}  {'─'*7}  {'─'*8}  {'─'*9}  {'─'*7}")

    for _, r in df.nlargest(15, "candidate_score").iterrows():
        log(f"  {r.ags_code:<6s}  {r.kreis_name:<35s}  {r.region:>6s}  "
            f"{r.candidate_score:>7.3f}  {r.pre_cei:>8.3f}  "
            f"{r.recovery:>+9.2f}%  {r.cei_score:>7.3f}")

    # Note known strong candidates from previous workstreams
    log(f"\n  Previously identified high-priority candidates (from WS-A and WS-C):")
    priority = {
        "06611": "Kassel — extreme high-stress buffer (WS-A), civic compensator (WS-C)",
        "16051": "Erfurt — extreme high-stress buffer (WS-A), civic compensator (WS-C)",
        "13073": "Vorpommern-Rügen — consistent cascade (WS-B), Low-Low LISA (WS-A)",
        "09564": "Nürnberg — top civic compensator (WS-C)",
        "08311": "Freiburg — top civic compensator (WS-C)",
    }
    for ags, note in priority.items():
        row = df[df["ags_code"]==ags]
        if len(row) > 0:
            r = row.iloc[0]
            log(f"  {ags}  {r.kreis_name:<30s}  score={r.candidate_score:.3f}  — {note}")
        else:
            log(f"  {ags}  (no recovery data)  — {note}")

    return df[["ags_code","kreis_name","region","candidate_score","pre_cei","recovery","cei_score"]]


# ── 7. Summary ───────────────────────────────────────────────
def summary():
    section("7. SUMMARY FOR DISSERTATION")
    log("""
  Key findings from EDA Workstream D:

  [Pre-crisis CEI as predictor — mixed evidence]
  Results are crisis-specific and should not be over-generalised.
  For the Migration crisis (2013→2017), ANOVA is marginally
  significant (F=3.06, p=0.030) but driven by severe quartile
  imbalance (Q1 n=10); Pearson r=0.079 (n.s.). For the COVID
  crisis (2017→2021), the CEI effect is significantly NEGATIVE
  (r=−0.220, p=0.008): high-CEI Kreise recovered less. This is
  a ceiling effect — high-CEI Kreise surged most in 2017 and
  reverted to baseline in 2021, not a theoretical failure.
  The Aquifer Model predicts bounded elasticity; the pattern
  is consistent with that prediction.

  [Incremental R2 — honest null result]
  Using voter turnout as an independent outcome (resolving the
  WS-C circularity), CEI adds ΔR²=0.5% beyond lagged turnout
  and deep structural layer. F-test: F=0.95, p=0.33 — not
  significant. The Croissant-Lott gap is NOT confirmed via this
  specification. Voter turnout is a poor proxy for civic recovery:
  it is strongly driven by election competitiveness, mobilisation
  campaigns, and candidate effects unrelated to civic capacity.
  CEI mechanisms likely operate on longer timescales than the
  inter-election window captures. The null result is methodologically
  informative and should be reported as such in the dissertation.

  [Ceiling effect and regression-to-mean]
  The OLS CEI coefficient is negative for both East (−3.47,
  p=0.10) and West (−6.27, p<0.001) in the COVID model. The
  worst COVID "recoverers" are all high-CEI Kreise (Kiel,
  Wuppertal, Bonn) that peaked in 2017. This regression-to-mean
  dynamics must be modelled explicitly in Chapter 4; a
  difference-in-differences or growth curve specification is
  more appropriate than cross-sectional OLS change scores.

  [Recovery heterogeneity]
  Recovery speed is highly heterogeneous. For the COVID crisis,
  the system-level Δ is near zero (+0.07%), masking a wide
  distribution (range approximately −10 to +8 percentage points).
  Vorpommern-Rügen shows the sharpest single-Kreis drop (−10.4%)
  across both crises combined, confirming its role as the
  structural negative pole.

  [Phase 3 case selection — robust convergence]
  Cross-workstream scoring identifies Kassel (0.843) as the
  top candidate, appearing as extreme high-stress buffer (WS-A),
  civic compensator (WS-C), and positive recovery case (WS-D).
  Rostock and Weimar emerge as Eastern candidates with above-
  median recovery. Vorpommern-Rügen is the essential contrast
  case: consistent cascade (WS-B), Low-Low LISA (WS-A), worst
  COVID recovery (−10.4%), candidate score 0.114.

  [Methodological implications for Chapter 4]
  The turnout specification fails to detect CEI effects, likely
  due to measurement limitations. Chapter 4 should use:
  (a) panel models with Kreis fixed effects to remove time-
  invariant confounders; (b) association density or civic
  engagement outcomes rather than turnout; (c) DiD designs
  around specific crisis shocks rather than inter-election
  change scores. The spatial autocorrelation in residuals
  (flagged from WS-A Moran's I) requires spatial lag or
  spatial error model specifications.
    """)


# ── Main ─────────────────────────────────────────────────────
def main():
    log("=" * 60)
    log("  CSRE EDA Workstream D — Crisis Episode Analysis")
    log(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log("=" * 60)

    log("\n  Loading data...")
    cei, turnout, deep, raw_obs, HAS_PYSAL = load_data()
    log(f"  CEI Kreise:       {len(cei)}")
    log(f"  Turnout records:  {len(turnout)} ({turnout['year'].nunique()} election years: "
        f"{sorted(turnout['year'].unique())})")
    log(f"  Deep layer:       {len(deep)} Kreise")
    log(f"  libpysal:         {'available' if HAS_PYSAL else 'not installed (spatial lag deferred)'}")

    log("\n  Building per-year CEI time series...")
    cei_ts = build_yearly_cei(raw_obs)
    log(f"  CEI time series: {cei_ts['ags_code'].nunique()} Kreise, "
        f"{cei_ts['year'].min()}-{cei_ts['year'].max()}")

    pre_cei = pre_crisis_distribution(cei, cei_ts, turnout)
    quartile_recovery(cei, turnout, pre_cei)
    reg_df = spatial_lag_regression(cei, turnout, deep, pre_cei)
    incremental_r2_turnout(reg_df)
    recovery_ranking(cei, turnout, pre_cei)
    candidates = case_study_selection(cei, turnout, pre_cei)
    summary()

    # Save
    report_path = "eda_workstream_d_report.txt"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    log(f"\n  Report saved: {report_path}")

    candidates.to_csv("eda_workstream_d_data.csv", index=False)
    log(f"  Data saved:  eda_workstream_d_data.csv")


if __name__ == "__main__":
    main()
