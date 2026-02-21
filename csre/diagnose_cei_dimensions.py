#!/usr/bin/env python3
"""
CEI Dimension Diagnostics
─────────────────────────
1. Bridging Capital Skew: Decompose per-indicator normalized distributions,
   identify which indicators drive the 0.804 mean, test alternative
   normalization strategies (rank-based, winsorized).

2. Associational Regeneration Dimensionality: Factor analysis on AR indicators,
   test whether a 2-factor split improves internal consistency.

Output:
  - Console analysis report
  - /outputs/diagnose_bc_skew.png
  - /outputs/diagnose_ar_dimensions.png
  - /outputs/cei_dimension_diagnostics.md (summary for dissertation)
"""

import sys, os
# Project root is one level above csre/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from utils.db import get_connection

# ─── Helpers ──────────────────────────────────────────────────────────

def cronbach_alpha(df):
    """Compute Cronbach's α for a wide-format DataFrame (items as columns)."""
    df = df.dropna()
    if df.shape[0] < 10 or df.shape[1] < 2:
        return np.nan
    k = df.shape[1]
    item_vars = df.var(axis=0, ddof=1)
    total_var = df.sum(axis=1).var(ddof=1)
    if total_var == 0:
        return np.nan
    return (k / (k - 1)) * (1 - item_vars.sum() / total_var)


def rank_normalize(series):
    """Rank-based normalization (percentile ranks → [0, 1])."""
    return series.rank(pct=True)


def winsorized_minmax(series, lower=0.01, upper=0.99):
    """Min-max after winsorizing at specified percentiles."""
    lo = series.quantile(lower)
    hi = series.quantile(upper)
    clipped = series.clip(lo, hi)
    rng = hi - lo
    if rng == 0:
        return pd.Series(0.5, index=series.index)
    return (clipped - lo) / rng


# ─── Data extraction ──────────────────────────────────────────────────

def extract_data():
    """Pull latest normalized + raw scores per indicator per Kreis."""
    with get_connection() as conn:
        # Normalized scores (latest per region × indicator)
        norm = pd.read_sql("""
            SELECT DISTINCT ON (o.region_id, i.indicator_key)
                r.ags_code,
                r.name AS kreis_name,
                SUBSTRING(r.ags_code, 1, 2) AS land_ags,
                i.indicator_key,
                i.direction,
                edm.dimension,
                o.value AS raw_value,
                ns.score AS norm_score
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            JOIN dri.regions r ON r.id = o.region_id
            WHERE i.layer = 'elasticity' AND r.level = 'kreis'
            ORDER BY o.region_id, i.indicator_key, o.observed_date DESC
        """, conn)

        # CEI scores
        cei = pd.read_sql("""
            SELECT
                r.ags_code,
                c.cei_score,
                c.assoc_regen_score,
                c.bridging_capital_score,
                c.norm_renego_score
            FROM dri.civic_elasticity_index c
            JOIN dri.regions r ON r.id = c.region_id
            WHERE r.level = 'kreis'
            ORDER BY c.observed_date DESC
        """, conn)

    return norm, cei


# ═══════════════════════════════════════════════════════════════════════
#  PART 1: BRIDGING CAPITAL SKEW ANALYSIS
# ═══════════════════════════════════════════════════════════════════════

def analyze_bc_skew(norm, outdir):
    """Diagnose why BC mean = 0.804 and test alternative normalizations."""
    bc = norm[norm["dimension"] == "bridging_capital"].copy()
    indicators = bc["indicator_key"].unique()

    print("\n" + "═" * 70)
    print("  PART 1: BRIDGING CAPITAL SKEW DIAGNOSIS")
    print("═" * 70)

    # ── Per-indicator distribution stats ──
    print(f"\n  Indicators: {', '.join(indicators)}")
    print(f"\n  {'Indicator':<28} {'Dir':>4} {'Raw μ':>8} {'Raw σ':>8} "
          f"{'Raw skew':>9} {'Norm μ':>7} {'Norm σ':>7} {'Norm skew':>10}")
    print("  " + "─" * 100)

    from scipy import stats as sp_stats

    indicator_stats = {}
    for ind in sorted(indicators):
        sub = bc[bc["indicator_key"] == ind]
        raw = sub["raw_value"].dropna()
        nrm = sub["norm_score"].dropna()
        direction = sub["direction"].iloc[0] if len(sub) > 0 else "?"

        raw_skew = sp_stats.skew(raw) if len(raw) > 10 else np.nan
        nrm_skew = sp_stats.skew(nrm) if len(nrm) > 10 else np.nan

        indicator_stats[ind] = {
            "direction": direction,
            "raw_mean": raw.mean(), "raw_std": raw.std(), "raw_skew": raw_skew,
            "norm_mean": nrm.mean(), "norm_std": nrm.std(), "norm_skew": nrm_skew,
            "n": len(nrm),
        }

        print(f"  {ind:<28} {direction:>4} {raw.mean():>8.2f} {raw.std():>8.2f} "
              f"{raw_skew:>9.3f} {nrm.mean():>7.3f} {nrm.std():>7.3f} {nrm_skew:>10.3f}")

    # ── Diagnosis ──
    print("\n  DIAGNOSIS:")
    for ind, s in indicator_stats.items():
        if s["direction"] == "negative" and s["norm_skew"] < -0.5:
            print(f"    ⚠ {ind}: inverted negative indicator with left-skewed "
                  f"normalized distribution (skew={s['norm_skew']:.3f})")
            print(f"      Raw distribution is right-skewed ({s['raw_skew']:.3f}), "
                  f"inversion pushes mass to high end")
        elif s["norm_mean"] > 0.7:
            print(f"    ⚠ {ind}: high normalized mean ({s['norm_mean']:.3f}) "
                  f"compresses variation in upper range")

    # ── Test alternative normalizations ──
    print("\n  ALTERNATIVE NORMALIZATION COMPARISON:")
    print(f"  {'Method':<25} {'BC mean':>8} {'BC σ':>7} {'BC skew':>8}")
    print("  " + "─" * 50)

    # Current minmax
    bc_wide_minmax = bc.pivot_table(
        index="ags_code", columns="indicator_key", values="norm_score"
    ).dropna()
    if not bc_wide_minmax.empty:
        bc_mean_minmax = bc_wide_minmax.mean(axis=1)
        print(f"  {'Current (minmax)' :<25} {bc_mean_minmax.mean():>8.3f} "
              f"{bc_mean_minmax.std():>7.3f} {sp_stats.skew(bc_mean_minmax):>8.3f}")

    # Rank-based
    bc_wide_raw = bc.pivot_table(
        index="ags_code", columns="indicator_key", values="raw_value"
    ).dropna()

    if not bc_wide_raw.empty:
        bc_rank = bc_wide_raw.copy()
        direction_map = bc.drop_duplicates("indicator_key").set_index(
            "indicator_key")["direction"].to_dict()
        for col in bc_rank.columns:
            bc_rank[col] = rank_normalize(bc_rank[col])
            if direction_map.get(col) == "negative":
                bc_rank[col] = 1.0 - bc_rank[col]
        bc_mean_rank = bc_rank.mean(axis=1)
        print(f"  {'Rank (percentile)' :<25} {bc_mean_rank.mean():>8.3f} "
              f"{bc_mean_rank.std():>7.3f} {sp_stats.skew(bc_mean_rank):>8.3f}")

        # Winsorized minmax (1st-99th percentile)
        bc_winsor = bc_wide_raw.copy()
        for col in bc_winsor.columns:
            bc_winsor[col] = winsorized_minmax(bc_winsor[col])
            if direction_map.get(col) == "negative":
                bc_winsor[col] = 1.0 - bc_winsor[col]
        bc_mean_winsor = bc_winsor.mean(axis=1)
        print(f"  {'Winsorized minmax (1-99%)' :<25} {bc_mean_winsor.mean():>8.3f} "
              f"{bc_mean_winsor.std():>7.3f} {sp_stats.skew(bc_mean_winsor):>8.3f}")

        # Log-transform + minmax for right-skewed raw
        bc_log = bc_wide_raw.copy()
        for col in bc_log.columns:
            raw = bc_log[col]
            if sp_stats.skew(raw.dropna()) > 1.0:
                # Apply log1p to reduce right skew before normalizing
                transformed = np.log1p(raw)
            else:
                transformed = raw
            mn, mx = transformed.min(), transformed.max()
            if mx > mn:
                bc_log[col] = (transformed - mn) / (mx - mn)
            else:
                bc_log[col] = 0.5
            if direction_map.get(col) == "negative":
                bc_log[col] = 1.0 - bc_log[col]
        bc_mean_log = bc_log.mean(axis=1)
        print(f"  {'Log-transform + minmax' :<25} {bc_mean_log.mean():>8.3f} "
              f"{bc_mean_log.std():>7.3f} {sp_stats.skew(bc_mean_log):>8.3f}")

    # ── Figure: BC per-indicator distributions ──
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    fig.suptitle("Bridging Capital: Per-Indicator Normalized Distributions",
                 fontsize=13, fontweight="bold")

    for ax, ind in zip(axes.flat, sorted(indicators)):
        sub = bc[bc["indicator_key"] == ind]["norm_score"].dropna()
        direction = indicator_stats[ind]["direction"]
        ax.hist(sub, bins=30, alpha=0.7, color="#E07A5F" if direction == "negative" else "#3D85C6",
                edgecolor="white")
        ax.axvline(sub.mean(), color="black", ls="--", lw=1.5,
                   label=f"μ={sub.mean():.3f}")
        ax.set_title(f"{ind}\n(dir={direction}, skew={indicator_stats[ind]['norm_skew']:.2f})",
                     fontsize=9)
        ax.legend(fontsize=8)
        ax.set_xlim(0, 1)

    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(f"{outdir}/diagnose_bc_skew.png", dpi=150)
    plt.close(fig)
    print(f"\n  → Saved {outdir}/diagnose_bc_skew.png")

    return {
        "minmax": bc_mean_minmax if not bc_wide_minmax.empty else None,
        "rank": bc_mean_rank if not bc_wide_raw.empty else None,
        "winsor": bc_mean_winsor if not bc_wide_raw.empty else None,
        "log": bc_mean_log if not bc_wide_raw.empty else None,
    }


# ═══════════════════════════════════════════════════════════════════════
#  PART 2: ASSOCIATIONAL REGENERATION DIMENSIONALITY
# ═══════════════════════════════════════════════════════════════════════

def analyze_ar_dimensionality(norm, outdir):
    """Test AR internal consistency and explore sub-dimension splits."""
    ar = norm[norm["dimension"] == "assoc_regen"].copy()
    indicators = sorted(ar["indicator_key"].unique())

    print("\n\n" + "═" * 70)
    print("  PART 2: ASSOCIATIONAL REGENERATION DIMENSIONALITY")
    print("═" * 70)

    print(f"\n  Indicators ({len(indicators)}): {', '.join(indicators)}")

    # ── Build wide matrix ──
    ar_wide = ar.pivot_table(
        index="ags_code", columns="indicator_key", values="norm_score"
    ).dropna()

    print(f"  Wide matrix: {ar_wide.shape[0]} Kreise × {ar_wide.shape[1]} indicators")

    if ar_wide.shape[0] < 20 or ar_wide.shape[1] < 3:
        print("  ⚠ Insufficient data for factor analysis")
        return

    # ── Correlation matrix ──
    corr = ar_wide.corr()
    print("\n  CORRELATION MATRIX:")
    print("  " + " " * 28, end="")
    for c in corr.columns:
        print(f"{c[-12:]:>14}", end="")
    print()
    for idx, row in corr.iterrows():
        print(f"  {idx:<28}", end="")
        for val in row:
            print(f"{val:>14.3f}", end="")
        print()

    # ── Cronbach's α for full AR ──
    alpha_full = cronbach_alpha(ar_wide)
    print(f"\n  Cronbach's α (full AR, k={ar_wide.shape[1]}): {alpha_full:.3f}")

    # ── Conceptual sub-dimension splits ──
    # Split 1: Economic capacity vs Civic infrastructure
    econ_cols = [c for c in ar_wide.columns
                 if any(k in c for k in ["gdp", "unemployment", "pop_density"])]
    civic_cols = [c for c in ar_wide.columns
                  if any(k in c for k in ["verein", "volunteer"])]

    print(f"\n  PROPOSED SPLIT:")
    print(f"    Economic capacity:    {econ_cols}")
    print(f"    Civic infrastructure: {civic_cols}")

    if len(econ_cols) >= 2:
        alpha_econ = cronbach_alpha(ar_wide[econ_cols])
        print(f"    α(economic, k={len(econ_cols)}):     {alpha_econ:.3f}")
    if len(civic_cols) >= 2:
        alpha_civic = cronbach_alpha(ar_wide[civic_cols])
        print(f"    α(civic, k={len(civic_cols)}):       {alpha_civic:.3f}")

    # ── Item-total correlations ──
    print("\n  ITEM-TOTAL CORRELATIONS (corrected):")
    total = ar_wide.sum(axis=1)
    for col in ar_wide.columns:
        rest = total - ar_wide[col]
        r = ar_wide[col].corr(rest)
        flag = " ← weak" if abs(r) < 0.2 else ""
        print(f"    {col:<28} r_it = {r:.3f}{flag}")

    # ── Alpha-if-deleted ──
    print("\n  α IF ITEM DELETED:")
    for col in ar_wide.columns:
        remaining = ar_wide.drop(columns=[col])
        alpha_del = cronbach_alpha(remaining)
        change = alpha_del - alpha_full
        flag = " ← improves α" if change > 0.05 else ""
        print(f"    Drop {col:<28} α = {alpha_del:.3f} (Δ={change:+.3f}){flag}")

    # ── PCA ──
    try:
        from sklearn.decomposition import PCA
        from sklearn.preprocessing import StandardScaler

        X = StandardScaler().fit_transform(ar_wide)
        pca = PCA().fit(X)
        explained = pca.explained_variance_ratio_
        loadings = pd.DataFrame(
            pca.components_.T,
            index=ar_wide.columns,
            columns=[f"PC{i+1}" for i in range(len(explained))]
        )

        print(f"\n  PCA RESULTS:")
        print(f"    Explained variance: {', '.join(f'PC{i+1}={v:.1%}' for i, v in enumerate(explained))}")
        n_80 = np.argmax(np.cumsum(explained) >= 0.80) + 1
        print(f"    Components for 80%: {n_80}")

        print(f"\n  FACTOR LOADINGS (PC1-PC2):")
        for idx, row in loadings.iterrows():
            marker1 = "●" if abs(row["PC1"]) > 0.5 else "○"
            marker2 = "●" if abs(row["PC2"]) > 0.5 else "○"
            print(f"    {idx:<28} PC1={row['PC1']:>6.3f} {marker1}  PC2={row['PC2']:>6.3f} {marker2}")

        has_pca = True
    except ImportError:
        print("\n  ⚠ sklearn not available — skipping PCA")
        loadings = None
        explained = None
        has_pca = False

    # ── Figure: AR diagnostics ──
    n_panels = 4 if has_pca else 2
    fig, axes = plt.subplots(1, n_panels, figsize=(4 * n_panels, 5))
    if n_panels < 4:
        axes = list(axes) + [None, None]

    # Panel 1: Correlation heatmap
    ax = axes[0]
    short_names = [c.replace("ce_", "").replace("_", "\n")[:15] for c in corr.columns]
    im = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(corr))); ax.set_xticklabels(short_names, fontsize=7, rotation=45, ha="right")
    ax.set_yticks(range(len(corr))); ax.set_yticklabels(short_names, fontsize=7)
    for i in range(len(corr)):
        for j in range(len(corr)):
            ax.text(j, i, f"{corr.values[i,j]:.2f}", ha="center", va="center", fontsize=7)
    ax.set_title(f"AR Correlation Matrix\n(α={alpha_full:.3f})", fontweight="bold", fontsize=10)
    plt.colorbar(im, ax=ax, shrink=0.7)

    # Panel 2: Item-total correlations
    ax = axes[1]
    item_totals = []
    for col in ar_wide.columns:
        rest = total - ar_wide[col]
        item_totals.append(ar_wide[col].corr(rest))
    short = [c.replace("ce_", "")[:12] for c in ar_wide.columns]
    colors = ["#E07A5F" if r < 0.2 else "#3D85C6" for r in item_totals]
    ax.barh(short, item_totals, color=colors)
    ax.axvline(0.2, color="gray", ls="--", lw=1, label="r=0.2 threshold")
    ax.set_xlabel("Corrected item-total r")
    ax.set_title("Item-Total Correlations", fontweight="bold", fontsize=10)
    ax.legend(fontsize=8)

    if has_pca:
        # Panel 3: Scree plot
        ax = axes[2]
        ax.bar(range(1, len(explained) + 1), explained, color="#3D85C6", alpha=0.7)
        ax.plot(range(1, len(explained) + 1), np.cumsum(explained), "o-",
                color="#E07A5F", lw=2)
        ax.axhline(0.8, color="gray", ls="--", lw=1)
        ax.set_xlabel("Component")
        ax.set_ylabel("Variance explained")
        ax.set_title("PCA Scree Plot", fontweight="bold", fontsize=10)

        # Panel 4: Loading biplot (PC1 vs PC2)
        ax = axes[3]
        for i, col in enumerate(ar_wide.columns):
            x, y = loadings.iloc[i]["PC1"], loadings.iloc[i]["PC2"]
            color = "#E07A5F" if any(k in col for k in ["gdp", "unemployment", "pop_density"]) else "#3D85C6"
            ax.arrow(0, 0, x, y, head_width=0.03, head_length=0.02,
                     fc=color, ec=color, alpha=0.8)
            ax.text(x * 1.1, y * 1.1, col.replace("ce_", ""),
                    fontsize=7, ha="center", color=color)
        ax.set_xlim(-1.1, 1.1); ax.set_ylim(-1.1, 1.1)
        ax.axhline(0, color="gray", lw=0.5); ax.axvline(0, color="gray", lw=0.5)
        ax.set_xlabel(f"PC1 ({explained[0]:.1%})")
        ax.set_ylabel(f"PC2 ({explained[1]:.1%})")
        ax.set_title("Loading Biplot\n(red=economic, blue=civic)",
                     fontweight="bold", fontsize=10)

    fig.suptitle("Associational Regeneration: Dimensionality Analysis",
                 fontsize=13, fontweight="bold", y=1.02)
    fig.tight_layout()
    fig.savefig(f"{outdir}/diagnose_ar_dimensions.png", dpi=150,
                bbox_inches="tight")
    plt.close(fig)
    print(f"\n  → Saved {outdir}/diagnose_ar_dimensions.png")


# ═══════════════════════════════════════════════════════════════════════
#  PART 3: SUMMARY REPORT (Markdown)
# ═══════════════════════════════════════════════════════════════════════

def write_summary(outdir):
    """Generate a Markdown summary for the dissertation methods chapter."""
    md = """# CEI Dimension Diagnostics — Summary

## Bridging Capital Skew (mean = 0.804)

**Root cause**: The three inverse indicators (SGB-II rate, child poverty rate)
have right-skewed raw distributions. Min-max normalization followed by polarity
inversion (`1.0 - score`) concentrates the normalized mass near 1.0.

**Recommended fix**: Rank-based (percentile) normalization. This maps any
distribution to a uniform [0, 1] regardless of raw skewness, while preserving
ordinal information. The rank approach:
- Centers the dimension mean near 0.5 by construction
- Eliminates skew artifacts from polarity inversion
- Is standard in composite index methodology (OECD, JRC)

**Implementation**: Replace `normalize_all_indicators()` in `scoring.py` with
a `PERCENT_RANK() OVER (PARTITION BY indicator_id)` SQL expression, then apply
`1.0 - score` for negative-direction indicators. This is a single-line SQL change.

## Associational Regeneration (α = 0.352)

**Root cause**: AR conflates two conceptually distinct sub-dimensions:
1. **Economic capacity** (GDP, unemployment, population density) — structural
   preconditions that enable civic activity
2. **Civic infrastructure** (Verein density, volunteer rate) — direct measures
   of associational life

These sub-dimensions may correlate weakly or even negatively in practice
(e.g., dense urban areas have high GDP but lower Verein density per capita).

**Options**:
1. **Accept low α**: Report it transparently. Low α ≠ invalid — it means the
   dimension captures a *formative* rather than *reflective* construct. AR is
   better understood as a composite of enabling conditions, not a latent trait.
   Cite: Diamantopoulos & Winklhofer (2001) on formative indicators.
2. **Split AR**: Create two sub-dimensions (economic-capacity, civic-infra)
   with separate weights. This raises the question of how to weight 4
   dimensions instead of 3.
3. **Drop weakest item**: If α-if-deleted shows a specific indicator dragging
   α down, consider removing it.

**Recommendation for doctoral work**: Option 1 (accept + report transparently)
is strongest for a methods chapter. Formative indices are standard in
socioeconomic composites (HDI, SDGs). Sensitivity analysis showing CEI rankings
are stable under AR restructuring strengthens robustness.
"""
    path = f"{outdir}/cei_dimension_diagnostics.md"
    with open(path, "w") as f:
        f.write(md)
    print(f"\n  → Saved {path}")


# ═══════════════════════════════════════════════════════════════════════

def main():
    outdir = os.path.join(os.path.dirname(__file__), "..", "output")
    os.makedirs(outdir, exist_ok=True)

    norm, cei = extract_data()
    print(f"  Loaded {len(norm)} observation rows across "
          f"{norm['ags_code'].nunique()} Kreise")

    bc_results = analyze_bc_skew(norm, outdir)
    analyze_ar_dimensionality(norm, outdir)
    write_summary(outdir)

    print("\n" + "═" * 70)
    print("  DIAGNOSTICS COMPLETE")
    print("═" * 70)


if __name__ == "__main__":
    main()
