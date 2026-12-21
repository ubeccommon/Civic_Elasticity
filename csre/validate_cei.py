#!/usr/bin/env python3
"""
CEI Validation & Exploratory Data Analysis
═══════════════════════════════════════════

Comprehensive diagnostic report for the Civic Elasticity Index.
Runs against the live PostGIS database and produces:
  - Console summary with pass/fail checks
  - matplotlib diagnostic figures saved to outputs/
  - An HTML report combining everything

Usage:
    python -m csre.validate_cei              # from project root
    python -m csre.validate_cei --html       # also generate HTML report
    python -m csre.validate_cei --figures    # save individual PNGs
"""
import sys
import argparse
import warnings
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from io import BytesIO
import base64

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import seaborn as sns

# Optional heavy imports — guarded
try:
    from scipy import stats as sp_stats
    from scipy.spatial.distance import pdist, squareform
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False

try:
    from sklearn.decomposition import PCA
    from sklearn.preprocessing import StandardScaler
    _HAS_SKLEARN = True
except ImportError:
    _HAS_SKLEARN = False

# Project imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils.db import get_connection

warnings.filterwarnings("ignore", category=UserWarning)
sns.set_theme(style="whitegrid", font_scale=0.9)

# ── Constants ──────────────────────────────────────────────────
EAST_LAENDER = {"11", "12", "13", "14", "15", "16"}
LAND_NAMES = {
    "01": "SH", "02": "HH", "03": "NI", "04": "HB", "05": "NW",
    "06": "HE", "07": "RP", "08": "BW", "09": "BY", "10": "SL",
    "11": "BE", "12": "BB", "13": "MV", "14": "SN", "15": "ST", "16": "TH",
}
DIMENSION_COLORS = {
    "assoc_regen": "#27AE60",
    "bridging_capital": "#E67E22",
    "norm_renego": "#2980B9",
}
DIMENSION_LABELS = {
    "assoc_regen": "Assoc. Regen.",
    "bridging_capital": "Bridging Cap.",
    "norm_renego": "Norm. Renego.",
}

# ── Published version ──────────────────────────────────────────
# The report describes the CEI on the website and the WMS: dri.v_cei_kreis_only_3035,
# nine indicators measured per Kreis. Left out, as in sql/008_cei_views.sql: one value per
# Land copied to its Kreise, and the association register (placement under revision).
PUBLISHED_VIEW = "dri.v_cei_kreis_only_3035"
PUBLISHED_INDICATORS = 9
NOT_PUBLISHED = ("ce_volunteer_rate", "ce_citizen_initiatives", "ce_initiative_success_rate",
                 "ce_local_media_density", "ce_verein_density", "ce_verein_diversity")
FINDING_NOTE = ("✗ = data error. ! = finding about the index itself: Cronbach's α below 0.5 means that the "
                "indicators of a dimension do not vary together across the Kreise. They then describe different "
                "conditions, and the dimension score is a summary of them, not a measurement of one property.")
CREDIT = ("Data: INKAR 2025, BBSR Bonn; Die Bundeswahlleiterin, Wiesbaden (dl-de/by-2-0). "
          "CEI: own calculation, CC BY 4.0, CSRE – Civic Society Resilience and Elasticity.")
PUBLISHED = ("i.indicator_key NOT IN (" + ", ".join(f"'{k}'" for k in NOT_PUBLISHED) + ") "
             "AND EXISTS (SELECT 1 FROM dri.observations x WHERE x.indicator_id = i.id)")
# Values that do not count (net migration in Kreise with a reception centre for refugees)
COUNTED = ("NOT EXISTS (SELECT 1 FROM dri.cei_exclusions x "
           "WHERE x.indicator_key = i.indicator_key AND x.ags_code = r.ags_code)")


# ═══════════════════════════════════════════════════════════════
# DATA EXTRACTION
# ═══════════════════════════════════════════════════════════════

def extract_all_data() -> dict:
    """Pull all CEI-related data from the database."""
    data = {}

    with get_connection() as conn:
        # 1. Indicator inventory
        data["indicators"] = pd.read_sql(f"""
            SELECT
                i.indicator_key, i.name, i.direction, i.layer,
                COALESCE(edm.dimension, 'unmapped') AS dimension,
                ds.source_key AS source,
                COUNT(o.id) AS n_obs,
                COUNT(DISTINCT o.region_id) AS n_regions,
                MIN(EXTRACT(YEAR FROM o.observed_date))::int AS year_min,
                MAX(EXTRACT(YEAR FROM o.observed_date))::int AS year_max,
                MIN(o.value) AS val_min,
                MAX(o.value) AS val_max,
                AVG(o.value) AS val_mean,
                STDDEV(o.value) AS val_std
            FROM dri.indicators i
            LEFT JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            LEFT JOIN dri.data_sources ds ON ds.id = i.source_id
            LEFT JOIN dri.observations o ON o.indicator_id = i.id
                AND o.region_id IN (SELECT id FROM dri.regions WHERE level = 'kreis')
            WHERE i.layer = 'elasticity' AND {PUBLISHED}
            GROUP BY i.indicator_key, i.name, i.direction, i.layer,
                     edm.dimension, ds.source_key
            ORDER BY edm.dimension, i.indicator_key
        """, conn)

        # 2. Raw observations (latest per Kreis per indicator)
        data["observations"] = pd.read_sql(f"""
            SELECT DISTINCT ON (r.ags_code, i.indicator_key)
                r.ags_code,
                r.name AS kreis_name,
                LEFT(r.ags_code, 2) AS land_ags,
                i.indicator_key,
                i.direction,
                COALESCE(edm.dimension, 'unmapped') AS dimension,
                o.value,
                ns.score AS normalized_score,
                EXTRACT(YEAR FROM o.observed_date)::int AS year
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            LEFT JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            LEFT JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            WHERE i.layer = 'elasticity' AND {PUBLISHED}
              AND r.level = 'kreis'
            ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC
        """, conn)

        # 3. CEI as published, one row per Kreis
        data["cei_latest"] = pd.read_sql(f"""
            SELECT ags_code, kreis_name, LEFT(ags_code, 2) AS land_ags, bundesland,
                   cei_score::float8 AS cei_score,
                   assoc_regen_score::float8 AS assoc_regen_score,
                   bridging_capital_score::float8 AS bridging_capital_score,
                   norm_renego_score::float8 AS norm_renego_score,
                   n_indicators,
                   (SELECT count(*) FROM dri.cei_exclusions x WHERE x.ags_code = v.ags_code) AS n_excluded
              FROM {PUBLISHED_VIEW} v
             ORDER BY cei_score DESC
        """, conn)

        # 4. DRI scores for correlation (if available)
        try:
            data["dri"] = pd.read_sql(f"""
                SELECT
                    r.ags_code,
                    LEFT(r.ags_code, 2) AS land_ags,
                    ri.overall_score AS dri_score,
                    ri.surface_score,
                    ri.percolation_score,
                    ri.deep_score
                FROM dri.resilience_index ri
                JOIN dri.regions r ON r.id = ri.region_id
                WHERE r.level = 'kreis'
                  AND ri.observed_date = (
                      SELECT MAX(r2.observed_date)
                      FROM dri.resilience_index r2
                      JOIN dri.regions rr ON rr.id = r2.region_id
                      WHERE rr.level = 'kreis'
                  )
            """, conn)
        except Exception:
            data["dri"] = pd.DataFrame()

        # 5. Normalized score distributions
        data["norm_scores"] = pd.read_sql(f"""
            SELECT
                i.indicator_key,
                COALESCE(edm.dimension, 'unmapped') AS dimension,
                ns.score,
                ns.z_score
            FROM dri.normalized_scores ns
            JOIN dri.indicators i ON i.id = ns.indicator_id
            LEFT JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            WHERE i.layer = 'elasticity' AND {PUBLISHED}
              AND ns.normalization = 'rank'
              AND ns.region_id IN (SELECT id FROM dri.regions WHERE level = 'kreis')
        """, conn)

        # 6. Dimension-level completeness per Kreis
        data["completeness"] = pd.read_sql(f"""
            SELECT
                r.ags_code,
                LEFT(r.ags_code, 2) AS land_ags,
                edm.dimension,
                COUNT(DISTINCT i.indicator_key) AS n_indicators
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            WHERE i.layer = 'elasticity' AND {PUBLISHED} AND {COUNTED}
              AND r.level = 'kreis'
            GROUP BY r.ags_code, LEFT(r.ags_code, 2), edm.dimension
        """, conn)

        # 7. Wide matrix: one row per Kreis, columns = normalized scores
        #    (for PCA, Cronbach's alpha)
        data["wide_scores"] = pd.read_sql(f"""
            SELECT DISTINCT ON (r.ags_code, i.indicator_key)
                r.ags_code,
                LEFT(r.ags_code, 2) AS land_ags,
                i.indicator_key,
                ns.score AS norm_score
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            WHERE i.layer = 'elasticity' AND {PUBLISHED} AND {COUNTED}
              AND r.level = 'kreis'
            ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC
        """, conn)

        # 8. Temporal depth per indicator
        data["temporal_depth"] = pd.read_sql(f"""
            SELECT
                i.indicator_key,
                COALESCE(edm.dimension, 'unmapped') AS dimension,
                COUNT(DISTINCT EXTRACT(YEAR FROM o.observed_date)) AS n_years,
                MIN(EXTRACT(YEAR FROM o.observed_date))::int AS year_min,
                MAX(EXTRACT(YEAR FROM o.observed_date))::int AS year_max,
                COUNT(DISTINCT r.ags_code) AS n_kreise
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            LEFT JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            WHERE i.layer = 'elasticity' AND {PUBLISHED}
              AND r.level = 'kreis'
            GROUP BY i.indicator_key, edm.dimension
            ORDER BY edm.dimension, n_years DESC
        """, conn)

    return data


# ═══════════════════════════════════════════════════════════════
# VALIDATION CHECKS
# ═══════════════════════════════════════════════════════════════

class Check:
    """One check. finding=True: a property of the index itself, not a data error.

    Findings are reported like every other result, but do not change the exit code."""

    def __init__(self, name, passed, detail="", finding=False):
        self.name = name
        self.passed = passed
        self.finding = finding
        self.detail = detail

    def icon(self):
        return "✓" if self.passed else "!" if self.finding else "✗"

    def __str__(self):
        return f"  {self.icon()} {self.name}: {self.detail}"


def run_checks(data: dict) -> list[Check]:
    """Run all validation checks."""
    checks = []
    ind = data["indicators"]
    obs = data["observations"]
    cei = data["cei_latest"]
    norm = data["norm_scores"]
    comp = data["completeness"]

    # ── 1. Indicator registration ─────────────────────────────
    n_ind = len(ind)
    checks.append(Check(
        "Indicator count",
        n_ind == PUBLISHED_INDICATORS,
        f"{n_ind} indicators in the published CEI"
    ))

    # All three dimensions present?
    dims = set(ind["dimension"].unique()) - {"unmapped"}
    checks.append(Check(
        "Dimension coverage",
        dims == {"assoc_regen", "bridging_capital", "norm_renego"},
        f"Dimensions: {', '.join(sorted(dims))}"
    ))

    # Check for unmapped indicators
    unmapped = ind[ind["dimension"] == "unmapped"]
    checks.append(Check(
        "No unmapped indicators",
        len(unmapped) == 0,
        f"{len(unmapped)} unmapped" if len(unmapped) else "all mapped"
    ))

    # ── 2. Spatial completeness ───────────────────────────────
    n_kreise_obs = obs["ags_code"].nunique() if not obs.empty else 0
    checks.append(Check(
        "Kreise with observations",
        n_kreise_obs == 400,
        f"{n_kreise_obs} Kreise"
    ))

    n_kreise_cei = len(cei) if not cei.empty else 0
    checks.append(Check(
        "Kreise with CEI score",
        n_kreise_cei == 400,
        f"{n_kreise_cei} Kreise"
    ))

    # All 16 Länder represented?
    if not cei.empty and "land_ags" in cei.columns:
        laender = cei["land_ags"].unique()
        checks.append(Check(
            "All 16 Länder represented",
            len(laender) >= 16,
            f"{len(laender)}/16 Länder"
        ))

    # ── 3. Score distributions ────────────────────────────────
    if not cei.empty:
        for col, label in [("cei_score", "CEI"),
                           ("assoc_regen_score", "Assoc.Regen."),
                           ("bridging_capital_score", "Bridg.Cap."),
                           ("norm_renego_score", "Norm.Renego.")]:
            if col in cei.columns:
                vals = cei[col].dropna()
                if not vals.empty:
                    # Range check
                    checks.append(Check(
                        f"{label} range [0,1]",
                        vals.min() >= -0.001 and vals.max() <= 1.001,
                        f"[{vals.min():.4f}, {vals.max():.4f}]"
                    ))
                    # Variance check (not all identical)
                    checks.append(Check(
                        f"{label} has variance",
                        vals.std() > 0.01,
                        f"σ={vals.std():.4f}"
                    ))
                    # Ceiling/floor effects
                    pct_floor = (vals < 0.05).mean() * 100
                    pct_ceil = (vals > 0.95).mean() * 100
                    checks.append(Check(
                        f"{label} no floor/ceiling",
                        pct_floor < 10 and pct_ceil < 10,
                        f"{pct_floor:.1f}% floor, {pct_ceil:.1f}% ceiling"
                    ))

    # ── 4. Normalized score quality ───────────────────────────
    if not norm.empty:
        for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
            dim_scores = norm[norm["dimension"] == dim]["score"]
            if not dim_scores.empty:
                checks.append(Check(
                    f"{DIMENSION_LABELS.get(dim, dim)} norm distribution",
                    0.3 < dim_scores.mean() < 0.7,
                    f"mean={dim_scores.mean():.3f}, std={dim_scores.std():.3f}"
                ))

    # ── 5. East-West divergence (expected) ────────────────────
    if not cei.empty and "land_ags" in cei.columns:
        cei_ew = cei.copy()
        cei_ew["ew"] = cei_ew["land_ags"].apply(
            lambda x: "East" if x in EAST_LAENDER else "West")
        ew_means = cei_ew.groupby("ew")["cei_score"].mean()
        if "East" in ew_means.index and "West" in ew_means.index:
            diff = ew_means["West"] - ew_means["East"]
            checks.append(Check(
                "East-West gap (expected divergence)",
                abs(diff) > 0.01,  # some gap expected
                f"West={ew_means['West']:.3f}, East={ew_means['East']:.3f}, Δ={diff:+.3f}"
            ))

    # ── 6. Indicator count per CEI ────────────────────────────
    if not cei.empty and "n_indicators" in cei.columns:
        n_excl = int((cei["n_excluded"] > 0).sum())
        checks.append(Check(
            "Indicators per Kreis",
            (cei["n_indicators"] + cei["n_excluded"] == PUBLISHED_INDICATORS).all(),
            f"{PUBLISHED_INDICATORS}, in {n_excl} Kreise without net migration (reception centre for refugees)"
        ))

    # ── 7. Dimension balance ──────────────────────────────────
    if not comp.empty:
        dim_counts = comp.groupby("dimension")["n_indicators"].mean()
        if len(dim_counts) >= 2:
            ratio = dim_counts.max() / max(dim_counts.min(), 0.001)
            checks.append(Check(
                "Dimension indicator balance",
                ratio < 3.0,
                f"ratio max/min = {ratio:.1f}: {dict(dim_counts.round(1))}"
            ))

    # ── 9. Inter-dimension correlations ───────────────────────
    if not cei.empty:
        dim_cols = ["assoc_regen_score", "bridging_capital_score",
                    "norm_renego_score"]
        available = [c for c in dim_cols if c in cei.columns]
        if len(available) >= 2:
            corr = cei[available].corr()
            max_corr = corr.where(
                np.triu(np.ones(corr.shape), k=1).astype(bool)
            ).max().max()
            checks.append(Check(
                "Dimension discriminant validity",
                max_corr < 0.9,
                f"max inter-dim r = {max_corr:.3f}"
            ))

    # ── 10. Cronbach's alpha per dimension ────────────────────
    # Uses coverage-aware computation to avoid listwise deletion
    # artifacts from partial-coverage indicators. The authoritative α is computed on
    # full-coverage indicators; complete-cases α is supplementary.
    wide = data.get("wide_scores", pd.DataFrame())
    if not wide.empty:
        wide_pivot = wide.pivot_table(
            index="ags_code", columns="indicator_key",
            values="norm_score"
        ).dropna(axis=1, how="all")

        # Store for figure 13
        data["_alpha_results"] = {}

        if not ind.empty:
            for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
                dim_keys = ind[ind["dimension"] == dim]["indicator_key"].tolist()
                dim_items = [c for c in dim_keys if c in wide_pivot.columns]
                if len(dim_items) >= 2:
                    result = _cronbach_alpha_coverage_aware(wide_pivot, dim_items)
                    label = DIMENSION_LABELS.get(dim, dim)
                    data["_alpha_results"][dim] = result

                    if result is None:
                        continue

                    # Use full-coverage α as the primary check
                    if result["full_alpha"] is not None:
                        alpha = result["full_alpha"]
                        detail = f"α={alpha:.3f} (k={result['full_k']}, n={result['full_n']})"
                        if result["partial_items"]:
                            detail += (f" [excl. partial: "
                                       f"{', '.join(c.replace('ce_', '') for c in result['partial_items'])}]")
                        checks.append(Check(
                            f"Cronbach α — {label}",
                            alpha > 0.5,  # exploratory threshold
                            detail,
                            finding=True
                        ))
                    elif result["complete_alpha"] is not None:
                        # Fallback: no full-coverage subset, use complete cases
                        alpha = result["complete_alpha"]
                        checks.append(Check(
                            f"Cronbach α — {label}",
                            alpha > 0.5,
                            f"α={alpha:.3f} (k={result['complete_k']}, n={result['complete_n']}, complete cases)",
                            finding=True
                        ))

    # ── 11. Within-Land coefficient of variation ──────────────
    #    If Land-level proxies dominate, within-Land CV will be ~0
    if not cei.empty and "land_ags" in cei.columns:
        land_cv = cei.groupby("land_ags")["cei_score"].agg(
            lambda x: x.std() / x.mean() if x.mean() > 0 and len(x) > 1 else np.nan)
        land_cv_clean = land_cv.dropna()
        mean_cv = land_cv_clean.mean() if not land_cv_clean.empty else 0.0
        if not land_cv_clean.empty:
            checks.append(Check(
                "Within-Land variation (CV)",
                mean_cv > 0.02,
                f"mean CV={mean_cv:.4f} "
                f"(min={land_cv_clean.min():.4f} in "
                f"{LAND_NAMES.get(land_cv_clean.idxmin(), '?')}, "
                f"max={land_cv_clean.max():.4f} in "
                f"{LAND_NAMES.get(land_cv_clean.idxmax(), '?')})"
            ))
        else:
            checks.append(Check(
                "Within-Land variation (CV)",
                False,
                "all Kreise within each Land have identical scores (CV=0)"
            ))

    # ── 12. N-indicator sensitivity (data availability bias) ──
    if not cei.empty and "n_indicators" in cei.columns and _HAS_SCIPY:
        n_vals = cei["n_indicators"].values
        cei_vals = cei["cei_score"].values
        if len(n_vals) > 10 and np.std(n_vals) > 0 and np.std(cei_vals) > 0:
            r, p = sp_stats.pearsonr(n_vals, cei_vals)
            checks.append(Check(
                "N-indicator bias (r with CEI)",
                abs(r) < 0.4,
                f"r={r:.3f}, p={p:.2e} — {'⚠ bias detected' if abs(r) >= 0.4 else 'acceptable'}"
            ))

    # ── 13. Temporal depth ────────────────────────────────────
    td = data.get("temporal_depth", pd.DataFrame())
    if not td.empty:
        single_snap = td[td["n_years"] == 1]
        multi_year = td[td["n_years"] > 1]
        checks.append(Check(
            "Multi-year indicators",
            len(multi_year) >= 3,
            f"{len(multi_year)} multi-year, {len(single_snap)} single-snapshot"
        ))

    # ── 14. Outlier detection (Kreise with |Z| > 3) ──────────
    if not cei.empty and "cei_score" in cei.columns:
        z = (cei["cei_score"] - cei["cei_score"].mean()) / cei["cei_score"].std()
        n_outliers = (z.abs() > 3).sum()
        checks.append(Check(
            "Outliers (|Z| > 3)",
            n_outliers <= 5,
            f"{n_outliers} Kreise"
            + (f": {cei.loc[z.abs() > 3, 'kreis_name'].tolist()}"
               if 0 < n_outliers <= 5 else "")
        ))

    return checks


def _cronbach_alpha(df: pd.DataFrame) -> float:
    """Compute Cronbach's alpha for a DataFrame of item scores."""
    df = df.dropna()
    if df.empty or len(df.columns) < 2:
        return 0.0
    k = df.shape[1]
    item_vars = df.var(ddof=1)
    total_var = df.sum(axis=1).var(ddof=1)
    if total_var == 0:
        return 0.0
    return (k / (k - 1)) * (1 - item_vars.sum() / total_var)


# Coverage threshold: indicators with fewer non-null values than this
# fraction of the maximum coverage are treated as "partial coverage"
_COVERAGE_THRESHOLD = 0.80


def _cronbach_alpha_coverage_aware(wide_pivot, dim_items):
    """Compute Cronbach's α handling partial-coverage indicators.

    Returns dict with:
        full_alpha:     α on full-coverage indicators only (authoritative)
        full_n:         number of Kreise used for full_alpha
        full_k:         number of full-coverage indicators
        full_items:     list of full-coverage indicator keys
        complete_alpha: α on all indicators, listwise deletion (supplementary)
        complete_n:     number of Kreise used for complete_alpha
        complete_k:     number of all indicators
        partial_items:  list of partial-coverage indicator keys
    """
    sub = wide_pivot[[c for c in dim_items if c in wide_pivot.columns]]
    if sub.empty or sub.shape[1] < 2:
        return None

    # Classify indicators by coverage
    coverage = sub.notna().sum()
    max_coverage = coverage.max()
    threshold = max_coverage * _COVERAGE_THRESHOLD

    full_items = coverage[coverage >= threshold].index.tolist()
    partial_items = coverage[coverage < threshold].index.tolist()

    result = {
        "partial_items": partial_items,
        "full_items": full_items,
    }

    # Full-coverage α (authoritative)
    if len(full_items) >= 2:
        full_df = sub[full_items].dropna()
        result["full_alpha"] = _cronbach_alpha(full_df)
        result["full_n"] = len(full_df)
        result["full_k"] = len(full_items)
    else:
        result["full_alpha"] = None
        result["full_n"] = 0
        result["full_k"] = len(full_items)

    # Complete-cases α (all indicators, supplementary)
    complete_df = sub.dropna()
    if len(complete_df) >= 5 and sub.shape[1] >= 2:
        result["complete_alpha"] = _cronbach_alpha(complete_df)
        result["complete_n"] = len(complete_df)
        result["complete_k"] = sub.shape[1]
    else:
        result["complete_alpha"] = None
        result["complete_n"] = len(complete_df)
        result["complete_k"] = sub.shape[1]

    return result


# ═══════════════════════════════════════════════════════════════
# DIAGNOSTIC FIGURES
# ═══════════════════════════════════════════════════════════════

def make_figures(data: dict) -> dict:
    """Generate all diagnostic figures. Returns {name: fig}."""
    figs = {}
    cei = data["cei_latest"]
    obs = data["observations"]
    norm = data["norm_scores"]

    if cei.empty:
        return figs

    # ── Fig 1: CEI distribution with dimension overlays ───────
    fig, axes = plt.subplots(2, 2, figsize=(12, 9))
    for ax, (col, label, color) in zip(axes.flat, [
        ("cei_score", "CEI (composite)", "#1B1B2F"),
        ("assoc_regen_score", "Assoc. Regeneration", "#27AE60"),
        ("bridging_capital_score", "Bridging Capital", "#E67E22"),
        ("norm_renego_score", "Norm. Renegotiation", "#2980B9"),
    ]):
        if col in cei.columns:
            vals = cei[col].dropna()
            ax.hist(vals, bins=40, color=color, alpha=0.7, edgecolor="white")
            ax.axvline(vals.mean(), color="red", linestyle="--",
                       label=f"μ={vals.mean():.3f}")
            ax.axvline(vals.median(), color="orange", linestyle=":",
                       label=f"med={vals.median():.3f}")
            ax.set_title(label, fontweight="bold")
            ax.set_xlabel("Score (0–1)")
            ax.set_ylabel("Kreise")
            ax.legend(fontsize=8)
    fig.suptitle("CEI Score Distributions", fontsize=14, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    figs["01_distributions"] = fig

    # ── Fig 2: Bundesland boxplot ─────────────────────────────
    if "bundesland" in cei.columns:
        fig, ax = plt.subplots(figsize=(12, 6))
        land_order = (
            cei.groupby("bundesland")["cei_score"]
            .median().sort_values().index.tolist()
        )
        sns.boxplot(
            data=cei, x="bundesland", y="cei_score",
            hue="bundesland", order=land_order, palette="YlGnBu",
            ax=ax, legend=False,
        )
        ax.set_title("CEI by Bundesland", fontweight="bold")
        ax.set_xlabel("")
        ax.set_ylabel("CEI Score (0–1)")
        ax.tick_params(axis="x", rotation=45)
        fig.tight_layout()
        figs["02_land_boxplot"] = fig

    # ── Fig 3: East vs West violin plots ──────────────────────
    if "land_ags" in cei.columns:
        cei_ew = cei.copy()
        cei_ew["region"] = cei_ew["land_ags"].apply(
            lambda x: "East" if x in EAST_LAENDER else "West")
        fig, axes = plt.subplots(1, 4, figsize=(14, 4), sharey=True)
        for ax, (col, label) in zip(axes, [
            ("cei_score", "CEI"),
            ("assoc_regen_score", "Assoc.Regen."),
            ("bridging_capital_score", "Bridg.Cap."),
            ("norm_renego_score", "Norm.Renego."),
        ]):
            if col in cei_ew.columns:
                sns.violinplot(
                    data=cei_ew, x="region", y=col,
                    hue="region",
                    palette={"West": "#3D85C6", "East": "#E07A5F"},
                    ax=ax, inner="box", cut=0, legend=False,
                )
                ax.set_title(label, fontweight="bold")
                ax.set_xlabel("")
                if ax != axes[0]:
                    ax.set_ylabel("")
        fig.suptitle("East vs West — CEI Dimensions", fontsize=13, fontweight="bold")
        fig.tight_layout(rect=[0, 0, 1, 0.93])
        figs["03_east_west"] = fig

    # ── Fig 4: Dimension correlation scatter matrix ───────────
    dim_cols = ["assoc_regen_score", "bridging_capital_score", "norm_renego_score"]
    available = [c for c in dim_cols if c in cei.columns and cei[c].notna().any()]
    if len(available) >= 2 and _HAS_SCIPY:
        fig = plt.figure(figsize=(10, 10))
        plot_df = cei[available].dropna()
        plot_df.columns = [DIMENSION_LABELS.get(
            c.replace("_score", ""), c) for c in available]

        n = len(available)
        for i in range(n):
            for j in range(n):
                ax = fig.add_subplot(n, n, i * n + j + 1)
                if i == j:
                    ax.hist(plot_df.iloc[:, i], bins=30, color="#555", alpha=0.7)
                else:
                    ax.scatter(plot_df.iloc[:, j], plot_df.iloc[:, i],
                               alpha=0.3, s=8, c="#2980B9")
                    r, p = sp_stats.pearsonr(
                        plot_df.iloc[:, j].values,
                        plot_df.iloc[:, i].values)
                    ax.annotate(f"r={r:.2f}", xy=(0.05, 0.9),
                                xycoords="axes fraction", fontsize=9,
                                color="red" if abs(r) > 0.7 else "black")
                if i == n - 1:
                    ax.set_xlabel(plot_df.columns[j], fontsize=8)
                else:
                    ax.set_xticklabels([])
                if j == 0:
                    ax.set_ylabel(plot_df.columns[i], fontsize=8)
                else:
                    ax.set_yticklabels([])
        fig.suptitle("Dimension Correlation Matrix", fontsize=13, fontweight="bold")
        fig.tight_layout(rect=[0, 0, 1, 0.96])
        figs["04_dim_correlations"] = fig

    # ── Fig 5: Normalized score distributions per indicator ───
    if not norm.empty:
        indicators = norm["indicator_key"].unique()
        n_ind = len(indicators)
        if n_ind > 0:
            ncols = 4
            nrows = (n_ind + ncols - 1) // ncols
            fig, axes = plt.subplots(nrows, ncols, figsize=(14, 3 * nrows))
            axes_flat = axes.flatten() if hasattr(axes, "flatten") else [axes]
            for ax, ind_key in zip(axes_flat, indicators):
                scores = norm[norm["indicator_key"] == ind_key]["score"].dropna()
                dim = norm[norm["indicator_key"] == ind_key]["dimension"].iloc[0]
                color = DIMENSION_COLORS.get(dim, "#555")
                ax.hist(scores, bins=30, color=color, alpha=0.7, edgecolor="white")
                ax.set_title(ind_key.replace("ce_", ""), fontsize=8, fontweight="bold")
                ax.axvline(scores.mean(), color="red", linestyle="--", linewidth=1)
                ax.set_xlim(-0.05, 1.05)
                ax.tick_params(labelsize=7)
            for ax in axes_flat[n_ind:]:
                ax.set_visible(False)
            fig.suptitle("Normalized Score Distributions (per indicator)",
                         fontsize=13, fontweight="bold")
            fig.tight_layout(rect=[0, 0, 1, 0.96])
            figs["05_indicator_norms"] = fig

    # ── Fig 6: Indicator completeness heatmap ─────────────────
    if not obs.empty:
        pivot = obs.pivot_table(
            index="ags_code", columns="indicator_key",
            values="value", aggfunc="count"
        ).fillna(0).clip(upper=1)
        # Aggregate to Land level for readability
        pivot["land"] = pivot.index.str[:2]
        land_coverage = pivot.groupby("land").mean()
        land_coverage.index = land_coverage.index.map(
            lambda x: LAND_NAMES.get(x, x))

        fig, ax = plt.subplots(figsize=(14, 6))
        cols = sorted(land_coverage.columns.drop("land", errors="ignore"))
        display = land_coverage[cols] if cols else land_coverage
        display.columns = [c.replace("ce_", "") for c in display.columns]
        sns.heatmap(
            display, annot=True, fmt=".0%", cmap="YlGn",
            linewidths=0.5, ax=ax, vmin=0, vmax=1,
            annot_kws={"size": 7},
        )
        ax.set_title("Indicator Coverage by Bundesland (% Kreise with data)",
                      fontweight="bold")
        ax.set_xlabel("")
        ax.tick_params(axis="x", rotation=45)
        fig.tight_layout()
        figs["06_completeness_heatmap"] = fig

    # ── Fig 7: CEI vs DRI (if available) ──────────────────────
    if not data["dri"].empty and not cei.empty:
        merged = cei.merge(data["dri"], on="ags_code", how="inner",
                           suffixes=("", "_dri"))
        if len(merged) > 10:
            fig, ax = plt.subplots(figsize=(8, 6))
            # Color by East/West
            merged["region"] = merged["land_ags"].apply(
                lambda x: "East" if x in EAST_LAENDER else "West")
            for region, color in [("West", "#3D85C6"), ("East", "#E07A5F")]:
                mask = merged["region"] == region
                ax.scatter(merged.loc[mask, "dri_score"],
                           merged.loc[mask, "cei_score"],
                           alpha=0.5, s=15, c=color, label=region)

            # OLS
            if _HAS_SCIPY:
                r, p = sp_stats.pearsonr(merged["dri_score"], merged["cei_score"])
                slope, intercept, _, _, _ = sp_stats.linregress(
                    merged["dri_score"], merged["cei_score"])
                x_line = np.linspace(merged["dri_score"].min(),
                                     merged["dri_score"].max(), 50)
                ax.plot(x_line, slope * x_line + intercept,
                        "r--", linewidth=2, label=f"r={r:.3f}, p={p:.2e}")

            ax.set_xlabel("DRI (overall resilience)")
            ax.set_ylabel("CEI (civic elasticity)")
            ax.set_title("DRI vs CEI — Construct Overlap Test",
                          fontweight="bold")
            ax.legend()
            fig.tight_layout()
            figs["07_dri_vs_cei"] = fig

    # ── Fig 8: Indicator contribution (raw value ranges) ──────
    if not obs.empty:
        fig, ax = plt.subplots(figsize=(12, 5))
        indicator_stats = obs.groupby(["indicator_key", "dimension"]).agg(
            median=("value", "median"),
            q25=("value", lambda x: x.quantile(0.25)),
            q75=("value", lambda x: x.quantile(0.75)),
        ).reset_index().sort_values("dimension")

        colors = [DIMENSION_COLORS.get(d, "#555")
                  for d in indicator_stats["dimension"]]
        y_pos = range(len(indicator_stats))
        ax.barh(y_pos, indicator_stats["median"], color=colors, alpha=0.7)
        ax.errorbar(
            indicator_stats["median"], y_pos,
            xerr=[
                indicator_stats["median"] - indicator_stats["q25"],
                indicator_stats["q75"] - indicator_stats["median"]
            ],
            fmt="none", ecolor="gray", capsize=3,
        )
        ax.set_yticks(y_pos)
        ax.set_yticklabels(
            indicator_stats["indicator_key"].str.replace("ce_", ""),
            fontsize=8)
        ax.set_xlabel("Raw value (median ± IQR)")
        ax.set_title("Indicator Raw Value Ranges",
                      fontweight="bold")
        fig.tight_layout()
        figs["08_indicator_ranges"] = fig

    # ── Fig 9: PCA biplot (if sklearn available) ──────────────
    wide = data.get("wide_scores", pd.DataFrame())
    if _HAS_SKLEARN and not wide.empty:
        wide_pivot = wide.pivot_table(
            index="ags_code", columns="indicator_key",
            values="norm_score"
        ).dropna()

        if wide_pivot.shape[1] >= 3 and wide_pivot.shape[0] >= 20:
            scaler = StandardScaler()
            X = scaler.fit_transform(wide_pivot)
            pca = PCA()
            scores = pca.fit_transform(X)

            fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5))

            # Scree plot
            n_comp = min(len(pca.explained_variance_ratio_), 10)
            ax1.bar(range(1, n_comp + 1),
                    pca.explained_variance_ratio_[:n_comp] * 100,
                    color="#2980B9", alpha=0.7)
            cumvar = np.cumsum(pca.explained_variance_ratio_[:n_comp]) * 100
            ax1.plot(range(1, n_comp + 1), cumvar, "r--o", markersize=4)
            ax1.axhline(y=80, color="gray", linestyle=":", alpha=0.5)
            ax1.set_xlabel("Component")
            ax1.set_ylabel("Explained Variance (%)")
            ax1.set_title("PCA Scree Plot", fontweight="bold")
            ax1.set_xticks(range(1, n_comp + 1))

            # Biplot: PC1 vs PC2 loadings
            if pca.n_components_ >= 2:
                loadings = pca.components_[:2].T
                ind_df = data.get("indicators", pd.DataFrame())
                for i, col_name in enumerate(wide_pivot.columns):
                    dim = "unknown"
                    if not ind_df.empty:
                        match = ind_df[ind_df["indicator_key"] == col_name]
                        if not match.empty:
                            dim = match.iloc[0].get("dimension", "unknown")
                    color = DIMENSION_COLORS.get(dim, "#555")
                    ax2.arrow(0, 0, loadings[i, 0] * 3, loadings[i, 1] * 3,
                              head_width=0.05, head_length=0.03,
                              fc=color, ec=color, alpha=0.7)
                    ax2.text(loadings[i, 0] * 3.3, loadings[i, 1] * 3.3,
                             col_name.replace("ce_", ""),
                             fontsize=7, color=color, ha="center")
                ax2.set_xlabel(f"PC1 ({pca.explained_variance_ratio_[0]*100:.1f}%)")
                ax2.set_ylabel(f"PC2 ({pca.explained_variance_ratio_[1]*100:.1f}%)")
                ax2.set_title("PCA Loading Biplot", fontweight="bold")
                ax2.axhline(0, color="gray", linewidth=0.5)
                ax2.axvline(0, color="gray", linewidth=0.5)
                ax2.set_aspect("equal")

            fig.suptitle("Principal Component Analysis — Indicator Structure",
                         fontsize=13, fontweight="bold")
            fig.tight_layout(rect=[0, 0, 1, 0.94])
            figs["09_pca"] = fig

    # ── Fig 10: N-indicator sensitivity ───────────────────────
    if not cei.empty and "n_indicators" in cei.columns:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4))

        # Scatter: n_indicators vs CEI
        ax1.scatter(cei["n_indicators"], cei["cei_score"],
                    alpha=0.3, s=10, c="#2980B9")
        if _HAS_SCIPY and np.std(cei["n_indicators"]) > 0:
            r, p = sp_stats.pearsonr(cei["n_indicators"], cei["cei_score"])
            ax1.set_title(f"N-indicator vs CEI (r={r:.3f})", fontweight="bold")
        else:
            ax1.set_title("N-indicator vs CEI", fontweight="bold")
        ax1.set_xlabel("Number of indicators")
        ax1.set_ylabel("CEI score")

        # Boxplot: CEI grouped by n_indicators
        n_groups = cei.groupby("n_indicators")["cei_score"].agg(["mean", "count"])
        n_groups = n_groups[n_groups["count"] >= 5]
        if not n_groups.empty:
            sns.boxplot(data=cei[cei["n_indicators"].isin(n_groups.index)],
                        x="n_indicators", y="cei_score",
                        hue="n_indicators", palette="YlGnBu",
                        ax=ax2, legend=False)
        ax2.set_title("CEI by Indicator Count", fontweight="bold")
        ax2.set_xlabel("Number of indicators")
        ax2.set_ylabel("CEI score")

        fig.suptitle("Data Availability Bias Check", fontsize=13, fontweight="bold")
        fig.tight_layout(rect=[0, 0, 1, 0.93])
        figs["10_n_indicator_sensitivity"] = fig

    # ── Fig 11: Within-Land CV ────────────────────────────────
    if not cei.empty and "land_ags" in cei.columns:
        dim_cols = [("cei_score", "CEI"),
                    ("assoc_regen_score", "AR"),
                    ("bridging_capital_score", "BC"),
                    ("norm_renego_score", "NR")]
        available_dims = [(c, l) for c, l in dim_cols if c in cei.columns]
        if available_dims:
            cv_data = {}
            for col, label in available_dims:
                land_cv = cei.groupby("land_ags")[col].agg(
                    lambda x: x.std() / x.mean() if x.mean() > 0 and len(x) > 1 else 0
                )
                land_cv.index = land_cv.index.map(lambda x: LAND_NAMES.get(x, x))
                cv_data[label] = land_cv

            cv_df = pd.DataFrame(cv_data)
            fig, ax = plt.subplots(figsize=(10, 5))
            sns.heatmap(cv_df, annot=True, fmt=".3f", cmap="YlOrRd",
                        linewidths=0.5, ax=ax, vmin=0,
                        annot_kws={"size": 8})
            ax.set_title("Within-Land Coefficient of Variation\n"
                          "(Low CV = Land-level proxies dominate)",
                          fontweight="bold")
            ax.set_ylabel("")
            fig.tight_layout()
            figs["11_within_land_cv"] = fig

    # ── Fig 12: Temporal depth per indicator ───────────────────
    td = data.get("temporal_depth", pd.DataFrame())
    if not td.empty:
        fig, ax = plt.subplots(figsize=(12, 5))
        td_sorted = td.sort_values(["dimension", "n_years"], ascending=[True, False])
        colors = [DIMENSION_COLORS.get(d, "#555") for d in td_sorted["dimension"]]
        bars = ax.barh(range(len(td_sorted)), td_sorted["n_years"],
                        color=colors, alpha=0.7)
        ax.set_yticks(range(len(td_sorted)))
        ax.set_yticklabels(
            td_sorted["indicator_key"].str.replace("ce_", ""),
            fontsize=8)
        # Add year span as text
        for i, (_, row) in enumerate(td_sorted.iterrows()):
            ax.text(row["n_years"] + 0.2, i,
                    f"{row['year_min']}–{row['year_max']} ({row['n_kreise']}K)",
                    va="center", fontsize=7, color="#555")
        ax.set_xlabel("Number of distinct years")
        ax.set_title("Temporal Depth per Indicator\n"
                      "(K=Kreise with data)", fontweight="bold")
        ax.axvline(1, color="red", linestyle="--", alpha=0.3, label="single snapshot")
        ax.legend(fontsize=8)
        fig.tight_layout()
        figs["12_temporal_depth"] = fig

    # ── Fig 13: Cronbach's alpha bar chart (coverage-aware) ────
    alpha_results = data.get("_alpha_results", {})
    if not wide.empty:
        if not alpha_results:
            # Recompute if not cached from checks
            wide_pivot = wide.pivot_table(
                index="ags_code", columns="indicator_key",
                values="norm_score"
            ).dropna(axis=1, how="all")
            ind_df = data.get("indicators", pd.DataFrame())
            for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
                if not ind_df.empty:
                    dim_keys = ind_df[ind_df["dimension"] == dim]["indicator_key"].tolist()
                    dim_items = [c for c in dim_keys if c in wide_pivot.columns]
                    if len(dim_items) >= 2:
                        alpha_results[dim] = _cronbach_alpha_coverage_aware(
                            wide_pivot, dim_items)

        # Build bar data from coverage-aware results
        alphas = {}
        annotations = {}
        for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
            label = DIMENSION_LABELS.get(dim, dim)
            r = alpha_results.get(dim)
            if r and r.get("full_alpha") is not None:
                alphas[label] = r["full_alpha"]
                if r["partial_items"]:
                    annotations[label] = (
                        f"k={r['full_k']}, n={r['full_n']}\n"
                        f"excl. {len(r['partial_items'])} partial"
                    )
                else:
                    annotations[label] = f"k={r['full_k']}, n={r['full_n']}"
            elif r and r.get("complete_alpha") is not None:
                alphas[label] = r["complete_alpha"]
                annotations[label] = f"k={r['complete_k']}, n={r['complete_n']} (all)"

        if alphas:
            fig, ax = plt.subplots(figsize=(8, 4))
            colors_list = [DIMENSION_COLORS.get(
                [k for k, v in DIMENSION_LABELS.items() if v == label][0]
                if any(v == label for v in DIMENSION_LABELS.values()) else "", "#555")
                for label in alphas.keys()]
            bars = ax.bar(alphas.keys(), alphas.values(),
                          color=colors_list, alpha=0.8)
            ax.axhline(0.7, color="green", linestyle="--", alpha=0.5,
                        label="Good (α≥0.7)")
            ax.axhline(0.5, color="orange", linestyle="--", alpha=0.5,
                        label="Acceptable (α≥0.5)")
            for bar, label_key, val in zip(bars, alphas.keys(), alphas.values()):
                ax.text(bar.get_x() + bar.get_width()/2, val + 0.02,
                        f"α={val:.3f}", ha="center", fontsize=10, fontweight="bold")
                note = annotations.get(label_key, "")
                if note:
                    ax.text(bar.get_x() + bar.get_width()/2, val * 0.5,
                            note, ha="center", fontsize=7, color="white",
                            fontstyle="italic")
            ax.set_ylabel("Cronbach's α")
            ax.set_title("Internal Consistency per Dimension\n"
                          "(full-coverage indicators; partial-coverage excluded)",
                          fontweight="bold", fontsize=10)
            ax.set_ylim(min(0, min(alphas.values()) - 0.1), 1.05)
            ax.legend(fontsize=8)
            fig.tight_layout()
            figs["13_cronbach_alpha"] = fig

    return figs


# ═══════════════════════════════════════════════════════════════
# CONSOLE REPORT
# ═══════════════════════════════════════════════════════════════

def print_report(data: dict, checks: list[Check]):
    """Print comprehensive console report."""
    ind = data["indicators"]
    cei = data["cei_latest"]

    print("\n" + "═" * 70)
    print("  CEI VALIDATION & EDA REPORT")
    print(f"  Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("═" * 70)

    # ── Indicator inventory ───────────────────────────────────
    print("\n📊 INDICATOR INVENTORY")
    print("─" * 70)
    if not ind.empty:
        for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
            dim_ind = ind[ind["dimension"] == dim]
            label = DIMENSION_LABELS.get(dim, dim)
            print(f"\n  {label} ({len(dim_ind)} indicators)")
            for _, row in dim_ind.iterrows():
                print(f"    {row['indicator_key']:<30} "
                      f"dir={row['direction']:<8} "
                      f"n={row['n_obs']:>6}  "
                      f"kreise={row['n_regions']:>4}  "
                      f"range=[{row['val_min']:.1f}, {row['val_max']:.1f}]")

    # ── CEI summary ───────────────────────────────────────────
    print(f"\n\n📈 CEI SCORES SUMMARY (latest, n={len(cei)})")
    print("─" * 70)
    if not cei.empty:
        for col, label in [("cei_score", "CEI"),
                           ("assoc_regen_score", "Assoc.Regen."),
                           ("bridging_capital_score", "Bridg.Cap."),
                           ("norm_renego_score", "Norm.Renego.")]:
            if col in cei.columns:
                v = cei[col].dropna()
                print(f"  {label:<16} "
                      f"mean={v.mean():.4f}  "
                      f"std={v.std():.4f}  "
                      f"min={v.min():.4f}  "
                      f"med={v.median():.4f}  "
                      f"max={v.max():.4f}")

    # ── Top/Bottom ────────────────────────────────────────────
    if not cei.empty:
        print(f"\n  Top 5 Kreise:")
        for _, r in cei.head(5).iterrows():
            print(f"    {r['ags_code']}  {r['kreis_name']:<30} "
                  f"CEI={r['cei_score']:.4f}  "
                  f"({r.get('bundesland', '?')})")
        print(f"\n  Bottom 5 Kreise:")
        for _, r in cei.tail(5).iterrows():
            print(f"    {r['ags_code']}  {r['kreis_name']:<30} "
                  f"CEI={r['cei_score']:.4f}  "
                  f"({r.get('bundesland', '?')})")

    # ── Bundesland averages ───────────────────────────────────
    if not cei.empty and "bundesland" in cei.columns:
        print(f"\n\n🗺️  BUNDESLAND AVERAGES")
        print("─" * 70)
        land_avg = (
            cei.groupby("bundesland")[["cei_score", "assoc_regen_score",
                                       "bridging_capital_score",
                                       "norm_renego_score"]]
            .mean().sort_values("cei_score", ascending=False)
        )
        print(f"  {'Land':<25} {'CEI':>7} {'AR':>7} {'BC':>7} {'NR':>7}")
        for land, row in land_avg.iterrows():
            print(f"  {land:<25} "
                  f"{row['cei_score']:>7.4f} "
                  f"{row.get('assoc_regen_score', 0):>7.4f} "
                  f"{row.get('bridging_capital_score', 0):>7.4f} "
                  f"{row.get('norm_renego_score', 0):>7.4f}")

    # ── Validation checks ─────────────────────────────────────
    print(f"\n\n✅ VALIDATION CHECKS ({sum(c.passed for c in checks)}/{len(checks)} passed)")
    print("─" * 70)
    for check in checks:
        print(str(check))

    n_fail = sum(not c.passed and not c.finding for c in checks)
    n_find = sum(not c.passed and c.finding for c in checks)
    print(f"\n  Data checks failed: {n_fail} · findings about the index: {n_find}")
    print(f"  {FINDING_NOTE}")

    # ── Temporal depth ────────────────────────────────────────
    td = data.get("temporal_depth", pd.DataFrame())
    if not td.empty:
        print(f"\n\n📅 TEMPORAL DEPTH")
        print("─" * 70)
        print(f"  {'Indicator':<30} {'Dim':<12} {'Years':>5} {'Span':>12} {'Kreise':>7}")
        for _, row in td.iterrows():
            print(f"  {row['indicator_key']:<30} "
                  f"{row['dimension']:<12} "
                  f"{row['n_years']:>5}  "
                  f"{row['year_min']}-{row['year_max']:>4}  "
                  f"{row['n_kreise']:>7}")

    # ── Within-Land coefficient of variation ──────────────────
    if not cei.empty and "land_ags" in cei.columns:
        print(f"\n\n📏 WITHIN-LAND COEFFICIENT OF VARIATION")
        print("─" * 70)
        print("  (Low CV → Land-level proxies dominate, "
              "high CV → genuine Kreis-level variation)")
        land_cv = cei.groupby("land_ags")["cei_score"].agg(
            lambda x: x.std() / x.mean() if x.mean() > 0 and len(x) > 1 else np.nan)
        land_cv.index = land_cv.index.map(lambda x: LAND_NAMES.get(x, x))
        for land, cv in land_cv.sort_values(ascending=False).items():
            if pd.isna(cv):
                print(f"  {land:<4} CV=NaN")
            else:
                bar = "█" * int(cv * 200)
                print(f"  {land:<4} CV={cv:.4f}  {bar}")

    # ── PCA summary ───────────────────────────────────────────
    wide = data.get("wide_scores", pd.DataFrame())
    if _HAS_SKLEARN and not wide.empty:
        wide_pivot = wide.pivot_table(
            index="ags_code", columns="indicator_key",
            values="norm_score"
        ).dropna()
        if wide_pivot.shape[1] >= 3:
            X = StandardScaler().fit_transform(wide_pivot)
            pca = PCA().fit(X)
            print(f"\n\n🔬 PCA SUMMARY ({wide_pivot.shape[1]} indicators, "
                  f"{wide_pivot.shape[0]} complete Kreise)")
            print("─" * 70)
            cumvar = np.cumsum(pca.explained_variance_ratio_)
            for i, (var, cum) in enumerate(
                    zip(pca.explained_variance_ratio_[:6], cumvar[:6])):
                bar = "█" * int(var * 100)
                print(f"  PC{i+1}: {var*100:5.1f}% (cum: {cum*100:5.1f}%)  {bar}")
            n_80 = np.searchsorted(cumvar, 0.80) + 1
            print(f"\n  → {n_80} components explain ≥80% variance "
                  f"(theoretical expectation: 3 for clean 3-dim structure)")


# ═══════════════════════════════════════════════════════════════
# HTML REPORT
# ═══════════════════════════════════════════════════════════════

def fig_to_base64(fig) -> str:
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=120, bbox_inches="tight")
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_html(data: dict, checks: list[Check], figs: dict,
                  output_path: Path):
    """Generate a standalone HTML report."""
    cei = data["cei_latest"]

    html_parts = [f"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<title>CEI Validation Report — {datetime.now().strftime('%Y-%m-%d')}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
       max-width: 1200px; margin: 0 auto; padding: 20px; background: #fafafa; }}
h1 {{ color: #1B1B2F; border-bottom: 3px solid #2980B9; padding-bottom: 10px; }}
h2 {{ color: #2D6A4F; margin-top: 40px; }}
table {{ border-collapse: collapse; width: 100%; margin: 10px 0; }}
th, td {{ border: 1px solid #ddd; padding: 6px 10px; text-align: right; font-size: 13px; }}
th {{ background: #f5f5f5; font-weight: 600; }}
tr:nth-child(even) {{ background: #fafafa; }}
.pass {{ color: #27AE60; }} .fail {{ color: #E74C3C; font-weight: bold; }}
.check {{ margin: 4px 0; font-family: monospace; font-size: 13px; }}
img {{ max-width: 100%; margin: 15px 0; border: 1px solid #eee; border-radius: 4px; }}
.summary {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 15px; margin: 20px 0; }}
.card {{ background: white; padding: 15px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.1);
         text-align: center; }}
.card .value {{ font-size: 28px; font-weight: bold; color: #1B1B2F; }}
.card .label {{ font-size: 12px; color: #666; margin-top: 5px; }}
</style>
</head><body>
<h1>CEI Validation & EDA Report</h1>
<p>Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} |
   Kreise: {len(cei)} |
   Indicators: {len(data['indicators'])} |
   Checks: {sum(c.passed for c in checks)}/{len(checks)} passed</p>
"""]

    # Summary cards
    if not cei.empty:
        html_parts.append('<div class="summary">')
        for col, label in [("cei_score", "CEI"),
                           ("assoc_regen_score", "Assoc. Regen."),
                           ("bridging_capital_score", "Bridging Cap."),
                           ("norm_renego_score", "Norm. Renego.")]:
            if col in cei.columns:
                v = cei[col].dropna()
                html_parts.append(f"""
                <div class="card">
                    <div class="value">{v.mean():.3f}</div>
                    <div class="label">{label} (mean)<br>
                    σ={v.std():.3f} | [{v.min():.3f}, {v.max():.3f}]</div>
                </div>""")
        html_parts.append('</div>')

    # Checks
    html_parts.append('<h2>Validation Checks</h2>')
    for check in checks:
        cls = "pass" if check.passed else "fail"
        icon = check.icon()
        html_parts.append(
            f'<div class="check {cls}">{icon} {check.name}: {check.detail}</div>'
        )

    html_parts.append(f'<p>{FINDING_NOTE}</p>')

    # Figures
    for name, fig in sorted(figs.items()):
        title = name.split("_", 1)[1].replace("_", " ").title()
        b64 = fig_to_base64(fig)
        html_parts.append(f'<h2>{title}</h2>')
        html_parts.append(f'<img src="data:image/png;base64,{b64}" />')

    # Tables
    if not cei.empty:
        html_parts.append('<h2>Top 20 Kreise</h2>')
        top20 = cei.head(20)[["ags_code", "kreis_name", "bundesland",
                               "cei_score", "assoc_regen_score",
                               "bridging_capital_score",
                               "norm_renego_score"]].copy()
        html_parts.append(top20.to_html(index=False, float_format="%.4f"))

        html_parts.append('<h2>Bottom 20 Kreise</h2>')
        bot20 = cei.tail(20)[["ags_code", "kreis_name", "bundesland",
                               "cei_score", "assoc_regen_score",
                               "bridging_capital_score",
                               "norm_renego_score"]].copy()
        html_parts.append(bot20.to_html(index=False, float_format="%.4f"))

    html_parts.append(f'<p>{CREDIT}</p>')
    html_parts.append('</body></html>')
    output_path.write_text("\n".join(html_parts), encoding="utf-8")
    print(f"\n  ✓ HTML report: {output_path}")


# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="CEI Validation & EDA")
    parser.add_argument("--html", action="store_true",
                        help="Generate HTML report")
    parser.add_argument("--figures", action="store_true",
                        help="Save individual PNG figures")
    parser.add_argument("--csv", action="store_true",
                        help="Export full CEI table as CSV")
    parser.add_argument("--output-dir", type=str, default="outputs/cei_validation",
                        help="Output directory")
    args = parser.parse_args()

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Extract data
    print("Extracting data from database...")
    data = extract_all_data()

    # Run checks
    checks = run_checks(data)

    # Generate figures
    print("Generating diagnostic figures...")
    figs = make_figures(data)

    # Console report
    print_report(data, checks)

    # Save figures
    if args.figures or args.html:
        for name, fig in figs.items():
            fig.savefig(out_dir / f"{name}.png", dpi=150, bbox_inches="tight")
        print(f"\n  ✓ {len(figs)} figures saved to {out_dir}/")

    # HTML report
    if args.html:
        generate_html(data, checks, figs, out_dir / "cei_report.html")

    # CSV export
    if args.csv:
        cei = data.get("cei_latest", pd.DataFrame())
        if not cei.empty:
            csv_path = out_dir / "cei_scores.csv"
            cei.to_csv(csv_path, index=False)
            print(f"  ✓ CEI scores: {csv_path} ({len(cei)} rows)")

        obs = data.get("observations", pd.DataFrame())
        if not obs.empty:
            obs_path = out_dir / "cei_observations.csv"
            obs.to_csv(obs_path, index=False)
            print(f"  ✓ Observations: {obs_path} ({len(obs)} rows)")

        wide = data.get("wide_scores", pd.DataFrame())
        if not wide.empty:
            wide_pivot = wide.pivot_table(
                index="ags_code", columns="indicator_key",
                values="norm_score"
            )
            wide_path = out_dir / "cei_wide_matrix.csv"
            wide_pivot.to_csv(wide_path)
            print(f"  ✓ Wide matrix: {wide_path} "
                  f"({wide_pivot.shape[0]}×{wide_pivot.shape[1]})")

    # Close figures
    for fig in figs.values():
        plt.close(fig)

    # Any failed data check gives exit code 1; findings about the index do not
    return 1 if any(not c.passed and not c.finding for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
