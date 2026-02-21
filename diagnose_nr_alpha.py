#!/usr/bin/env python3
"""
Diagnose the NR Cronbach's α regression after voter turnout fix.

Hypothesis: α went from +0.404 → −0.282 because:
  (a) turnout covers only 144/400 Kreise, so α is computed on a
      non-representative subsample, OR
  (b) Kreis-level turnout genuinely anti-correlates with other NR
      indicators (a substantive finding), OR
  (c) both

Run: python3 diagnose_nr_alpha.py
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

import numpy as np
import pandas as pd
from utils.db import get_connection


def cronbach_alpha(df):
    """Compute Cronbach's α for a DataFrame of indicator scores."""
    df = df.dropna()
    k = df.shape[1]
    if k < 2 or len(df) < 5:
        return None, len(df), k
    item_vars = df.var(axis=0, ddof=1)
    total_var = df.sum(axis=1).var(ddof=1)
    if total_var == 0:
        return None, len(df), k
    alpha = (k / (k - 1)) * (1 - item_vars.sum() / total_var)
    return round(alpha, 4), len(df), k


def main():
    print("\n" + "=" * 70)
    print("  NR CRONBACH'S α DIAGNOSTIC")
    print("=" * 70)

    with get_connection() as conn:
        # Get latest normalized NR scores per Kreis
        df = pd.read_sql("""
            SELECT DISTINCT ON (r.ags_code, i.indicator_key)
                r.ags_code, i.indicator_key, ns.score
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            JOIN dri.elasticity_dimension_map edm
                ON edm.indicator_key = i.indicator_key
            JOIN dri.normalized_scores ns
                ON ns.observation_id = o.id AND ns.normalization = 'rank'
            WHERE edm.dimension = 'norm_renego'
              AND r.level = 'kreis'
            ORDER BY r.ags_code, i.indicator_key, o.observed_date DESC
        """, conn)

    if df.empty:
        print("  No NR data found!")
        return

    wide = df.pivot(index="ags_code", columns="indicator_key", values="score")
    print(f"\n  NR indicator matrix: {wide.shape[0]} Kreise × {wide.shape[1]} indicators")

    # ── Coverage per indicator ──
    print(f"\n  Coverage per indicator:")
    for col in sorted(wide.columns):
        n = wide[col].notna().sum()
        print(f"    {col:<35s} {n:>4d} / {len(wide):>4d} Kreise")

    # ── α on ALL 6 indicators (complete cases only) ──
    print(f"\n  ── Cronbach's α: All 6 NR indicators (complete cases) ──")
    alpha_all, n_all, k_all = cronbach_alpha(wide)
    print(f"  α = {alpha_all}  (n={n_all} Kreise, k={k_all})")

    # ── α EXCLUDING voter turnout ──
    print(f"\n  ── Cronbach's α: 5 NR indicators (without turnout) ──")
    cols_no_turnout = [c for c in wide.columns if "turnout" not in c]
    alpha_no_t, n_no_t, k_no_t = cronbach_alpha(wide[cols_no_turnout])
    print(f"  α = {alpha_no_t}  (n={n_no_t} Kreise, k={k_no_t})")

    # ── α on SAME 144 Kreise but without turnout ──
    print(f"\n  ── Cronbach's α: 5 indicators on the SAME 144-Kreis subsample ──")
    turnout_kreise = wide["ce_voter_turnout_btw"].dropna().index
    sub144 = wide.loc[wide.index.isin(turnout_kreise), cols_no_turnout]
    alpha_sub, n_sub, k_sub = cronbach_alpha(sub144)
    print(f"  α = {alpha_sub}  (n={n_sub} Kreise, k={k_sub})")

    # ── Correlation matrix (all 6, complete cases) ──
    print(f"\n  ── Correlation matrix (complete cases, n={n_all}) ──")
    complete = wide.dropna()
    if len(complete) >= 5:
        corr = complete.corr()
        labels = [c.replace("ce_", "") for c in corr.columns]
        print(f"  {'':>25s}", end="")
        for l in labels:
            print(f" {l[:10]:>10s}", end="")
        print()
        for i, row_label in enumerate(labels):
            print(f"  {row_label:>25s}", end="")
            for j in range(len(labels)):
                val = corr.iloc[i, j]
                marker = " *" if abs(val) > 0.3 and i != j else "  "
                print(f" {val:>8.3f}{marker}", end="")
            print()
    else:
        print(f"  (Only {len(complete)} complete cases — too few for correlation)")

    # ── Item-total correlations ──
    print(f"\n  ── Item-total analysis (all 6 indicators, n={n_all}) ──")
    if len(complete) >= 5:
        total = complete.sum(axis=1)
        print(f"  {'Indicator':<35s} {'Item-total r':>12s} {'α if deleted':>12s}")
        print(f"  {'─'*35} {'─'*12} {'─'*12}")
        for col in sorted(complete.columns):
            rest = complete.drop(columns=[col]).sum(axis=1)
            r_it = np.corrcoef(complete[col], rest)[0, 1]
            alpha_del, _, _ = cronbach_alpha(complete.drop(columns=[col]))
            print(f"  {col:<35s} {r_it:>12.3f} {alpha_del:>12.4f}")

    # ── Recommendation ──
    print(f"\n  ── INTERPRETATION ──")
    if alpha_all is not None and alpha_all < 0:
        print(f"  Negative α ({alpha_all}) indicates at least one indicator is")
        print(f"  negatively correlated with the rest of the dimension.")
        if alpha_no_t is not None and alpha_no_t > alpha_all:
            print(f"\n  Without turnout: α = {alpha_no_t} (on {n_no_t} Kreise)")
            print(f"  This tells us whether the issue is:")
            print(f"    - turnout itself (if α improves a lot)")
            print(f"    - the 144-Kreis subsample (if α stays similar)")
            if alpha_sub is not None:
                print(f"\n  Same 144 Kreise without turnout: α = {alpha_sub}")
                print(f"  If this differs from α on all 400 Kreise without turnout,")
                print(f"  the subsample is non-representative.")

    print()


if __name__ == "__main__":
    main()
