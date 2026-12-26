#!/usr/bin/env python3
"""
WITHDRAWN on 26 December 2026: this script ranks the raw values of ce_unemployment_inv,
ce_sgb2_inv and ce_child_poverty_inv as if they were already turned round. They are not, so
high unemployment, SGB II and child poverty count as good. Do not use its results.

CSRE EDA Results — Database Population Script
==============================================

Populates migration 007 tables from source data:
  dri.eda_yearly_cei          ← recomputes WS-B time series
  dri.eda_crisis_response     ← recomputes WS-B crisis classifications
  dri.eda_typology            ← WS-C quadrant + WS-E QCA fuzzy scores
  dri.eda_recovery            ← WS-D turnout recovery
  dri.eda_phase3_candidates   ← WS-D candidate ranking

All computations run directly from the database — no CSV dependencies.

Usage:
    cd ~/CSRE
    python3 load_eda_results.py              # full run
    python3 load_eda_results.py --section b  # single workstream
    python3 load_eda_results.py --dry-run    # compute but don't write
"""

import sys, os, argparse, warnings
import numpy as np
import pandas as pd
from datetime import datetime
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from utils.db import get_connection

EAST_AGS = {"12","13","14","15","16"}

CRISIS_CFG = {
    "gfc":       {"pre": (2005,2007), "shock": (2008,2009), "post": (2010,2012),
                  "btw_pre": 2005,  "btw_post": 2009},
    "migration": {"pre": (2012,2014), "shock": (2015,2016), "post": (2017,2019),
                  "btw_pre": 2013,  "btw_post": 2017},
    "covid":     {"pre": (2017,2019), "shock": (2020,2021), "post": (2022,2023),
                  "btw_pre": 2017,  "btw_post": 2021},
    "energy":    {"pre": (2019,2021), "shock": (2022,2023), "post": (2024,2024),
                  "btw_pre": 2021,  "btw_post": None},
}

DIM_MAP = {
    "assoc_regen":      ["ce_assoc_density","ce_buergerbegehren","ce_freiwillig",
                         "prox_civic_accessibility","prox_mixed_use_index"],
    "bridging_capital": ["ce_unemployment_inv","ce_sgb2_inv","ce_child_poverty_inv",
                         "ce_gdp_capacity","ce_net_migration","ce_broadband",
                         "prox_public_space_pc"],
    "norm_renego":      ["ce_voter_turnout_btw","ce_voter_turnout_ltw","ce_pop_density"],
}
IND_TO_DIM = {ind: dim for dim, inds in DIM_MAP.items() for ind in inds}


# ── Shared loaders ────────────────────────────────────────────
def load_raw_obs(conn):
    return pd.read_sql("""
        SELECT r.ags_code,
               i.indicator_key,
               EXTRACT(YEAR FROM o.observed_date)::int AS year,
               o.value
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        JOIN dri.regions r    ON r.id = o.region_id
        WHERE r.level = 'kreis' AND i.layer = 'elasticity'
        ORDER BY r.ags_code, i.indicator_key, year
    """, conn)


def load_turnout(conn):
    return pd.read_sql("""
        SELECT r.ags_code,
               EXTRACT(YEAR FROM o.observed_date)::int AS year,
               o.value AS turnout_pct
        FROM dri.observations o
        JOIN dri.indicators i ON i.id = o.indicator_id
        JOIN dri.regions r    ON r.id = o.region_id
        WHERE i.indicator_key = 'ce_voter_turnout_btw'
          AND r.level = 'kreis'
        ORDER BY r.ags_code, year
    """, conn)


def load_cross_section(conn):
    """Latest CEI + DRI + deep layer per Kreis."""
    return pd.read_sql("""
        SELECT DISTINCT ON (r.ags_code)
            r.ags_code,
            r.name AS kreis_name,
            LEFT(r.ags_code, 2) AS land_ags,
            c.cei_score,
            c.assoc_regen_score  AS ar_score,
            c.bridging_capital_score AS bc_score,
            c.norm_renego_score  AS nr_score,
            ri.overall_score     AS dri_score,
            li.composite_score   AS deep_score
        FROM dri.civic_elasticity_index c
        JOIN dri.regions r ON r.id = c.region_id
        LEFT JOIN dri.resilience_index ri
            ON ri.region_id = r.id
        LEFT JOIN dri.layer_indices li
            ON li.region_id = r.id AND li.layer = 'deep'
        WHERE r.level = 'kreis' AND c.cei_score IS NOT NULL
        ORDER BY r.ags_code, c.observed_date DESC
    """, conn)


# ── Rank-normalise CEI per year ───────────────────────────────
def load_dim_map(conn):
    """Indicator -> CEI dimension as the pipeline uses it (apply_civic_step3: edafix)."""
    try:
        df = pd.read_sql("SELECT indicator_key, dimension FROM dri.elasticity_dimension_map", conn)
        return dict(zip(df["indicator_key"], df["dimension"]))
    except Exception as e:
        print(f"  dimension map from the database not available ({e}); using DIM_MAP")
        return {}


def build_yearly_cei(raw_obs):
    # apply_civic_step3: edafix - pandas 3 no longer passes the grouping
    # columns to groupby().apply(); same ranks computed with transform()
    normed = raw_obs.dropna(subset=["value"]).copy()
    grp = normed.groupby(["indicator_key", "year"])["value"]
    n = grp.transform("size")
    normed["norm_score"] = (grp.rank(method="average") / n).where(n > 1, 0.5)
    normed["dim"] = normed["indicator_key"].map(IND_TO_DIM)

    dim_scores = (
        normed[normed["dim"].notna()]
        .groupby(["ags_code","year","dim"])["norm_score"].mean()
        .reset_index()
    )

    yearly = (
        dim_scores.groupby(["ags_code","year"])
        .agg(cei_score=("norm_score", "mean"), n_dims=("dim", "nunique"))
        .reset_index()
    )
    return yearly[yearly["n_dims"] >= 2].copy()


# ── Fuzzy calibration ─────────────────────────────────────────
def calibrate_fuzzy(series, p_low=0.20, p_cross=0.50, p_high=0.80):
    q_low   = series.quantile(p_low)
    q_cross = series.quantile(p_cross)
    q_high  = series.quantile(p_high)
    if q_high == q_low:
        return pd.Series(0.5, index=series.index)
    scale = 2.944 / max(q_high - q_cross, q_cross - q_low, 1e-9)
    return 1 / (1 + np.exp(-(series - q_cross) * scale))


# ── Workstream B ──────────────────────────────────────────────
def populate_workstream_b(conn, raw_obs, dry_run=False):
    print("\n[WS-B] Building yearly CEI time series...")
    yearly = build_yearly_cei(raw_obs)
    print(f"  {len(yearly)} Kreis-year records ({yearly['year'].min()}-{yearly['year'].max()})")

    if not dry_run:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE dri.eda_yearly_cei RESTART IDENTITY CASCADE")
            rows = [
                (row.ags_code, int(row.year), float(row.cei_score), int(row.n_dims))
                for row in yearly.itertuples()
            ]
            cur.executemany("""
                INSERT INTO dri.eda_yearly_cei (ags_code, year, cei_score, n_dims)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (ags_code, year) DO UPDATE SET
                    cei_score = EXCLUDED.cei_score,
                    n_dims    = EXCLUDED.n_dims,
                    computed_at = NOW()
            """, rows)
            conn.commit()
        print(f"  ✓ Inserted {len(rows)} rows → dri.eda_yearly_cei")

    # Crisis classifications
    print("\n[WS-B] Computing crisis response classifications...")
    records = []
    for crisis, cfg in CRISIS_CFG.items():
        y0p, y1p = cfg["pre"]
        y0s, y1s = cfg["shock"]

        pre_scores = (yearly[(yearly["year"] >= y0p) & (yearly["year"] <= y1p)]
                      .groupby("ags_code")["cei_score"].mean())
        shock_scores = (yearly[(yearly["year"] >= y0s) & (yearly["year"] <= y1s)]
                        .groupby("ags_code")["cei_score"].mean())

        common = pre_scores.index.intersection(shock_scores.index)
        delta = shock_scores[common] - pre_scores[common]

        for ags in common:
            d = delta[ags]
            cls = "BUFFER" if d > -0.01 else ("CASCADE" if d <= -0.05 else "MODERATE")
            records.append({
                "ags_code":       ags,
                "crisis":         crisis,
                "theta_pre":      float(pre_scores[ags]),
                "theta_during":   float(shock_scores[ags]),
                "theta_post":     None,
                "delta_theta":    float(d),
                "classification": cls,
                "east_flag":      ags[:2] in EAST_AGS,
            })

    crdf = pd.DataFrame(records)
    print(f"  {len(crdf)} crisis-Kreis records across {len(CRISIS_CFG)} crises")

    if not dry_run:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE dri.eda_crisis_response RESTART IDENTITY CASCADE")
            rows = [
                (r.ags_code, r.crisis, r.theta_pre, r.theta_during, r.theta_post,
                 r.delta_theta, r.classification, r.east_flag)
                for r in crdf.itertuples()
            ]
            cur.executemany("""
                INSERT INTO dri.eda_crisis_response
                    (ags_code, crisis, theta_pre, theta_during, theta_post,
                     delta_theta, classification, east_flag)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ags_code, crisis) DO UPDATE SET
                    theta_pre      = EXCLUDED.theta_pre,
                    theta_during   = EXCLUDED.theta_during,
                    delta_theta    = EXCLUDED.delta_theta,
                    classification = EXCLUDED.classification,
                    computed_at    = NOW()
            """, rows)
            conn.commit()
        print(f"  ✓ Inserted {len(rows)} rows → dri.eda_crisis_response")

    return yearly, crdf


# ── Workstream C/E typology ───────────────────────────────────
def populate_typology(conn, cross, yearly, crdf, dry_run=False):
    print("\n[WS-C/E] Building Kreis typology...")

    df = cross.copy()

    # WS-C quadrant (median split)
    cei_med = df["cei_score"].median()
    dri_med = df["dri_score"].median()
    def quadrant(row):
        hi_cei = row["cei_score"] >= cei_med
        hi_dri = row["dri_score"] >= dri_med
        if hi_cei and hi_dri:   return "High-CEI/High-DRI"
        if hi_cei and not hi_dri: return "High-CEI/Low-DRI"
        if not hi_cei and hi_dri: return "Low-CEI/High-DRI"
        return "Low-CEI/Low-DRI"
    df["quadrant"] = df.apply(quadrant, axis=1)

    # WS-B statistics
    ts_stats = (yearly.groupby("ags_code")["cei_score"]
                .agg(cei_mean="mean", cei_std="std").reset_index())
    ts_stats["cei_cv"] = ts_stats["cei_std"] / ts_stats["cei_mean"]

    buf_counts = (crdf[crdf["classification"]=="BUFFER"]
                  .groupby("ags_code").size().reset_index(name="n_buffer"))
    cas_counts = (crdf[crdf["classification"]=="CASCADE"]
                  .groupby("ags_code").size().reset_index(name="n_cascade"))

    df = (df.merge(ts_stats[["ags_code","cei_mean","cei_cv"]], on="ags_code", how="left")
            .merge(buf_counts, on="ags_code", how="left")
            .merge(cas_counts, on="ags_code", how="left"))
    df["n_buffer"]  = df["n_buffer"].fillna(0).astype(int)
    df["n_cascade"] = df["n_cascade"].fillna(0).astype(int)

    # WS-E fuzzy calibration
    for col, key in [("ar_score","fuzzy_ar"), ("bc_score","fuzzy_bc"),
                     ("nr_score","fuzzy_nr"), ("deep_score","fuzzy_struct"),
                     ("cei_score","fuzzy_cei")]:
        df[key] = calibrate_fuzzy(df[col].fillna(df[col].median()))

    # QCA T1 membership: min(fuzzy_nr, 1 - east_flag)
    df["east_flag"] = df["land_ags"].isin(EAST_AGS)
    df["qca_t1"] = df.apply(
        lambda r: min(float(r["fuzzy_nr"]), 1 - float(r["east_flag"])), axis=1)

    print(f"  {len(df)} Kreise, quadrant distribution:")
    for q, n in df["quadrant"].value_counts().items():
        print(f"    {q}: {n}")

    if not dry_run:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE dri.eda_typology RESTART IDENTITY CASCADE")
            rows = [
                (r.ags_code, r.quadrant, r.cei_score, r.dri_score,
                 r.cei_mean, r.cei_cv, int(r.n_buffer), int(r.n_cascade),
                 r.fuzzy_ar, r.fuzzy_bc, r.fuzzy_nr, r.fuzzy_struct,
                 r.fuzzy_cei, r.qca_t1, bool(r.east_flag))
                for r in df.itertuples()
            ]
            cur.executemany("""
                INSERT INTO dri.eda_typology
                    (ags_code, quadrant, cei_score, dri_score,
                     cei_mean, cei_cv, n_buffer_crises, n_cascade_crises,
                     fuzzy_ar, fuzzy_bc, fuzzy_nr, fuzzy_struct,
                     fuzzy_cei, qca_solution_t1, east_flag)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ags_code) DO UPDATE SET
                    quadrant        = EXCLUDED.quadrant,
                    cei_mean        = EXCLUDED.cei_mean,
                    cei_cv          = EXCLUDED.cei_cv,
                    n_buffer_crises = EXCLUDED.n_buffer_crises,
                    n_cascade_crises= EXCLUDED.n_cascade_crises,
                    fuzzy_nr        = EXCLUDED.fuzzy_nr,
                    fuzzy_struct    = EXCLUDED.fuzzy_struct,
                    fuzzy_cei       = EXCLUDED.fuzzy_cei,
                    qca_solution_t1 = EXCLUDED.qca_solution_t1,
                    computed_at     = NOW()
            """, rows)
            conn.commit()
        print(f"  ✓ Inserted {len(rows)} rows → dri.eda_typology")

    return df


# ── Workstream D recovery ─────────────────────────────────────
def populate_workstream_d(conn, cross, yearly, turnout_df, dry_run=False):
    print("\n[WS-D] Computing turnout recovery scores...")

    records = []
    for crisis, cfg in CRISIS_CFG.items():
        if cfg["btw_post"] is None:
            continue
        y0p, y1p = cfg["pre"]

        pre_cei = (yearly[(yearly["year"] >= y0p) & (yearly["year"] <= y1p)]
                   .groupby("ags_code")["cei_score"].mean())

        btw_pre  = (turnout_df[turnout_df["year"]==cfg["btw_pre"]]
                    .set_index("ags_code")["turnout_pct"])
        btw_post = (turnout_df[turnout_df["year"]==cfg["btw_post"]]
                    .set_index("ags_code")["turnout_pct"])

        common = pre_cei.index.intersection(btw_pre.index).intersection(btw_post.index)
        if len(common) < 10:
            continue

        sub_pre_cei = pre_cei[common]
        delta = btw_post[common] - btw_pre[common]

        # Quartile classification
        quartiles = pd.qcut(sub_pre_cei, q=4, labels=[1,2,3,4])

        for ags in common:
            records.append({
                "ags_code":      ags,
                "crisis":        crisis,
                "btw_pre_year":  int(cfg["btw_pre"]),
                "btw_post_year": int(cfg["btw_post"]),
                "turnout_pre":   float(btw_pre[ags]),
                "turnout_post":  float(btw_post[ags]),
                "delta_turnout": float(delta[ags]),
                "pre_cei":       float(sub_pre_cei[ags]),
                "cei_quartile":  int(quartiles[ags]),
            })

    recdf = pd.DataFrame(records, columns=["ags_code", "crisis", "btw_pre_year", "btw_post_year",
                                           "turnout_pre", "turnout_post", "delta_turnout",
                                           "pre_cei", "cei_quartile"])
    recdf = recdf.astype({"turnout_pre": float, "turnout_post": float,
                          "delta_turnout": float, "pre_cei": float})
    print(f"  {len(recdf)} recovery records across {recdf['crisis'].nunique()} crises"
          + ("  (no Kreis-level turnout in the database)" if recdf.empty else ""))

    if not dry_run:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE dri.eda_recovery RESTART IDENTITY CASCADE")
            rows = [
                (r.ags_code, r.crisis, r.btw_pre_year, r.btw_post_year,
                 r.turnout_pre, r.turnout_post, r.delta_turnout,
                 r.pre_cei, r.cei_quartile)
                for r in recdf.itertuples()
            ]
            cur.executemany("""
                INSERT INTO dri.eda_recovery
                    (ags_code, crisis, btw_pre_year, btw_post_year,
                     turnout_pre, turnout_post, delta_turnout,
                     pre_cei, cei_quartile)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ags_code, crisis) DO UPDATE SET
                    delta_turnout = EXCLUDED.delta_turnout,
                    pre_cei       = EXCLUDED.pre_cei,
                    cei_quartile  = EXCLUDED.cei_quartile,
                    computed_at   = NOW()
            """, rows)
            conn.commit()
        print(f"  ✓ Inserted {len(rows)} rows → dri.eda_recovery")

    return recdf


# ── Phase 3 candidates ────────────────────────────────────────
def populate_phase3(conn, cross, recdf, dry_run=False):
    print("\n[WS-D] Computing Phase 3 candidate scores...")

    # Use COVID crisis for scoring
    covid = recdf[recdf["crisis"]=="covid"].copy()
    if len(covid) < 20:
        covid = recdf[recdf["crisis"]=="migration"].copy()

    df = cross.merge(covid[["ags_code","pre_cei","delta_turnout"]], on="ags_code", how="left")
    df["east_flag"] = df["land_ags"].isin(EAST_AGS)

    df["pre_cei_rank"]    = df["pre_cei"].rank(pct=True)
    df["recovery_rank"]   = df["delta_turnout"].rank(pct=True)
    df["cei_rank"]        = df["cei_score"].rank(pct=True)
    df["candidate_score"] = (df["pre_cei_rank"].fillna(0.5) * 0.4 +
                              df["recovery_rank"].fillna(0.5) * 0.4 +
                              df["cei_rank"].fillna(0.5) * 0.2)

    # Priority labels for top candidates (hand-coded from WS-A/B/C/D analysis)
    priority = {
        "06611": "Extreme high-stress buffer (WS-A); civic compensator (WS-C); top recovery",
        "16051": "Extreme high-stress buffer (WS-A); civic compensator (WS-C)",
        "13073": "Consistent cascade (WS-B); Low-Low LISA (WS-A); worst COVID recovery",
        "09564": "Top civic compensator (WS-C); Nürnberg",
        "08311": "Top civic compensator (WS-C); Freiburg",
        "13003": "East high-recovery case (WS-D); Rostock",
        "16055": "East high-recovery case (WS-D); Weimar",
        "01001": "Consistent buffer (WS-B); highest mean θ",
    }

    # WS flags
    ws_a = {"06611","16051","13073"}                             # extreme spatial outliers
    ws_b = {"01001","06611","05111","02000","01003","03403"}      # consistent buffers
    ws_c_comp = {"06411","09363","03101","08221","06611","16051","09561","01002","01003"}
    ws_d_top  = set(covid.nlargest(30,"delta_turnout")["ags_code"].tolist())

    df["ws_a_flag"] = df["ags_code"].isin(ws_a)
    df["ws_b_flag"] = df["ags_code"].isin(ws_b)
    df["ws_c_flag"] = df["ags_code"].isin(ws_c_comp)
    df["ws_d_flag"] = df["ags_code"].isin(ws_d_top)
    df["priority_label"] = df["ags_code"].map(priority).str[:64]
    df["recovery_crisis"] = covid["crisis"].iloc[0] if len(covid) else None

    print(f"  {len(df)} candidates scored; top 10:")
    for _, r in df.nlargest(10,"candidate_score").iterrows():
        print(f"    {r.ags_code}  {r.kreis_name:<35s}  "
              f"score={r.candidate_score:.3f}  ws={int(r.ws_a_flag)+int(r.ws_b_flag)+int(r.ws_c_flag)+int(r.ws_d_flag)}")

    if not dry_run:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE dri.eda_phase3_candidates RESTART IDENTITY CASCADE")
            rows = [
                (r.ags_code, r.candidate_score,
                 r.pre_cei_rank, r.recovery_rank, r.cei_rank,
                 bool(r.ws_a_flag), bool(r.ws_b_flag),
                 bool(r.ws_c_flag), bool(r.ws_d_flag),
                 r.recovery_crisis, r.delta_turnout,
                 (r.priority_label if isinstance(r.priority_label, str) else None),
                 bool(r.east_flag))
                for r in df.itertuples()
            ]
            cur.executemany("""
                INSERT INTO dri.eda_phase3_candidates
                    (ags_code, candidate_score, pre_cei_rank, recovery_rank, cei_rank,
                     ws_a_flag, ws_b_flag, ws_c_flag, ws_d_flag,
                     recovery_crisis, delta_turnout, priority_label, east_flag)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ags_code) DO UPDATE SET
                    candidate_score = EXCLUDED.candidate_score,
                    ws_a_flag       = EXCLUDED.ws_a_flag,
                    ws_b_flag       = EXCLUDED.ws_b_flag,
                    ws_c_flag       = EXCLUDED.ws_c_flag,
                    ws_d_flag       = EXCLUDED.ws_d_flag,
                    priority_label  = EXCLUDED.priority_label,
                    computed_at     = NOW()
            """, rows)
            conn.commit()
        print(f"  ✓ Inserted {len(rows)} rows → dri.eda_phase3_candidates")


# ── Main ─────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="CSRE EDA DB Loader")
    parser.add_argument("--section", choices=["b","c","d","e","all"], default="all")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    print("=" * 60)
    print("  CSRE EDA Results — Database Population")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if args.dry_run:
        print("  DRY RUN — no writes to database")
    print("=" * 60)

    with get_connection() as conn:
        print("\nLoading source data from database...")
        dim_map = load_dim_map(conn)
        if dim_map:
            IND_TO_DIM.clear()
            IND_TO_DIM.update(dim_map)
            print(f"  Dimension map:     {len(dim_map)} indicators (dri.elasticity_dimension_map)")
        raw_obs   = load_raw_obs(conn)
        turnout   = load_turnout(conn)
        cross     = load_cross_section(conn)
        print(f"  Raw observations:  {len(raw_obs):,}")
        print(f"  Turnout records:   {len(turnout):,}")
        print(f"  Cross-section:     {len(cross)} Kreise")

        run_b = args.section in ("b","all")
        run_c = args.section in ("c","e","all")
        run_d = args.section in ("d","all")

        if run_b:
            yearly, crdf = populate_workstream_b(conn, raw_obs, args.dry_run)
        else:
            yearly = build_yearly_cei(raw_obs)
            crdf   = None

        if run_c:
            if crdf is None:
                from eda_workstream_b import build_yearly_cei as _byc
                yearly = _byc(raw_obs)
                # Rebuild crisis classifications without writing
                _, crdf = populate_workstream_b(conn, raw_obs, dry_run=True)
            populate_typology(conn, cross, yearly, crdf, args.dry_run)

        if run_d:
            if crdf is None:
                _, crdf = populate_workstream_b(conn, raw_obs, dry_run=True)
            recdf = populate_workstream_d(conn, cross, yearly, turnout, args.dry_run)
            populate_phase3(conn, cross, recdf, args.dry_run)

    print("\n" + "=" * 60)
    print("  Done." + ("  (dry run — no data written)" if args.dry_run else ""))
    print("=" * 60)


if __name__ == "__main__":
    main()
