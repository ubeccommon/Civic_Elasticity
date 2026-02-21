#!/usr/bin/env python3
"""
Patch validate_cei.py to handle partial-coverage indicators in Cronbach's α.

Problem: ce_voter_turnout_btw covers 144/400 Kreise. The current code uses
listwise deletion (.dropna()), forcing the sample to 144 Kreise — a
non-representative subsample where even the 5 full-coverage indicators
produce α ≈ 0. This makes the reported NR α = −0.28 an artifact.

Fix: Compute α in two passes per dimension:
  1. "Full-coverage" α: Only indicators with ≥ COVERAGE_THRESHOLD of max Kreise.
     This is the authoritative number (e.g., α = 0.404 on 400 Kreise, k=5).
  2. "Complete-cases" α: All indicators, listwise deletion (supplementary).
     Reported only if it differs from the full-coverage α.

This patch modifies three locations in validate_cei.py:
  - _cronbach_alpha() helper — add coverage-aware wrapper
  - Check #10 (Cronbach's α per dimension) — use two-pass logic
  - Figure 13 (α bar chart) — show full-coverage α with annotations

Usage:
    cd ~/CSRE
    python3 patch_validate_alpha.py          # dry-run (shows diffs)
    python3 patch_validate_alpha.py --apply  # apply patches

Backup is created automatically as validate_cei.py.bak
"""
import argparse
import shutil
from pathlib import Path

VALIDATE_PY = Path("csre/validate_cei.py")


# ═══════════════════════════════════════════════════════════════════════
#  PATCH DEFINITIONS
# ═══════════════════════════════════════════════════════════════════════

# ── Patch 1: Add coverage-aware α wrapper after _cronbach_alpha ──

PATCH1_ANCHOR = '''def _cronbach_alpha(df: pd.DataFrame) -> float:
    """Compute Cronbach's alpha for a DataFrame of item scores."""
    df = df.dropna()
    if df.empty or len(df.columns) < 2:
        return 0.0
    k = df.shape[1]
    item_vars = df.var(ddof=1)
    total_var = df.sum(axis=1).var(ddof=1)
    if total_var == 0:
        return 0.0
    return (k / (k - 1)) * (1 - item_vars.sum() / total_var)'''

PATCH1_REPLACEMENT = '''def _cronbach_alpha(df: pd.DataFrame) -> float:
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

    return result'''


# ── Patch 2: Check #10 — use coverage-aware α ──

PATCH2_ANCHOR = '''    # ── 10. Cronbach's alpha per dimension ────────────────────
    wide = data.get("wide_scores", pd.DataFrame())
    if not wide.empty:
        wide_pivot = wide.pivot_table(
            index="ags_code", columns="indicator_key",
            values="norm_score"
        ).dropna(axis=1, how="all")

        if not ind.empty:
            for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
                dim_keys = ind[ind["dimension"] == dim]["indicator_key"].tolist()
                dim_items = [c for c in dim_keys if c in wide_pivot.columns]
                if len(dim_items) >= 2:
                    alpha = _cronbach_alpha(wide_pivot[dim_items].dropna())
                    label = DIMENSION_LABELS.get(dim, dim)
                    checks.append(Check(
                        f"Cronbach α — {label}",
                        alpha > 0.5,  # exploratory threshold
                        f"α={alpha:.3f} (k={len(dim_items)})"
                    ))'''

PATCH2_REPLACEMENT = '''    # ── 10. Cronbach's alpha per dimension ────────────────────
    # Uses coverage-aware computation to avoid listwise deletion
    # artifacts from partial-coverage indicators (e.g. voter turnout
    # covering 144/400 Kreise). The authoritative α is computed on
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
                            detail
                        ))
                    elif result["complete_alpha"] is not None:
                        # Fallback: no full-coverage subset, use complete cases
                        alpha = result["complete_alpha"]
                        checks.append(Check(
                            f"Cronbach α — {label}",
                            alpha > 0.5,
                            f"α={alpha:.3f} (k={result['complete_k']}, n={result['complete_n']}, complete cases)"
                        ))'''


# ── Patch 3: Figure 13 — show full-coverage α with annotations ──

PATCH3_ANCHOR = '''    # ── Fig 13: Cronbach's alpha bar chart ─────────────────────
    if not wide.empty:
        wide_pivot = wide.pivot_table(
            index="ags_code", columns="indicator_key",
            values="norm_score"
        ).dropna(axis=1, how="all")

        ind_df = data.get("indicators", pd.DataFrame())
        alphas = {}
        for dim in ["assoc_regen", "bridging_capital", "norm_renego"]:
            if not ind_df.empty:
                dim_keys = ind_df[ind_df["dimension"] == dim]["indicator_key"].tolist()
                dim_items = [c for c in dim_keys if c in wide_pivot.columns]
                if len(dim_items) >= 2:
                    alpha = _cronbach_alpha(wide_pivot[dim_items].dropna())
                    alphas[DIMENSION_LABELS.get(dim, dim)] = alpha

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
            for bar, val in zip(bars, alphas.values()):
                ax.text(bar.get_x() + bar.get_width()/2, val + 0.02,
                        f"α={val:.3f}", ha="center", fontsize=10, fontweight="bold")
            ax.set_ylabel("Cronbach's α")
            ax.set_title("Internal Consistency per Dimension", fontweight="bold")
            ax.set_ylim(0, 1.05)
            ax.legend(fontsize=8)
            fig.tight_layout()
            figs["13_cronbach_alpha"] = fig'''

PATCH3_REPLACEMENT = '''    # ── Fig 13: Cronbach's alpha bar chart (coverage-aware) ────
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
                        f"k={r['full_k']}, n={r['full_n']}\\n"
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
            ax.set_title("Internal Consistency per Dimension\\n"
                          "(full-coverage indicators; partial-coverage excluded)",
                          fontweight="bold", fontsize=10)
            ax.set_ylim(min(0, min(alphas.values()) - 0.1), 1.05)
            ax.legend(fontsize=8)
            fig.tight_layout()
            figs["13_cronbach_alpha"] = fig'''


PATCHES = [
    ("_cronbach_alpha + coverage-aware wrapper", PATCH1_ANCHOR, PATCH1_REPLACEMENT),
    ("Check #10: coverage-aware α", PATCH2_ANCHOR, PATCH2_REPLACEMENT),
    ("Figure 13: coverage-aware bar chart", PATCH3_ANCHOR, PATCH3_REPLACEMENT),
]


# ═══════════════════════════════════════════════════════════════════════
#  APPLY
# ═══════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="Patch validate_cei.py for coverage-aware Cronbach's α")
    parser.add_argument("--apply", action="store_true",
                        help="Apply patches (default: dry run)")
    args = parser.parse_args()

    if not VALIDATE_PY.exists():
        print(f"  ✗ {VALIDATE_PY} not found. Run from ~/CSRE.")
        return

    src = VALIDATE_PY.read_text()
    patched = src

    print("\n" + "=" * 70)
    print("  VALIDATE_CEI.PY ALPHA PATCH")
    print("=" * 70)

    all_ok = True
    for name, anchor, replacement in PATCHES:
        if anchor in patched:
            patched = patched.replace(anchor, replacement, 1)
            status = "✓ found" if args.apply else "✓ would apply"
            print(f"  {status}: {name}")
        elif replacement.split('\n')[0] in patched:
            print(f"  ⊘ already applied: {name}")
        else:
            print(f"  ✗ anchor not found: {name}")
            # Show first 80 chars of anchor for debugging
            print(f"    Looking for: {anchor[:80]}...")
            all_ok = False

    if not all_ok:
        print("\n  ⚠ Some anchors not found. The source may have been modified.")
        print("    Check the patch definitions against the current file.")
        if not args.apply:
            return

    if args.apply:
        # Backup
        backup = Path(str(VALIDATE_PY) + ".bak")
        if not backup.exists():
            shutil.copy2(VALIDATE_PY, backup)
            print(f"\n  Backup: {backup}")
        else:
            print(f"\n  Backup already exists: {backup}")

        VALIDATE_PY.write_text(patched)
        print(f"  ✓ Patched {VALIDATE_PY}")

        # Verify syntax
        try:
            compile(patched, str(VALIDATE_PY), "exec")
            print(f"  ✓ Syntax check passed")
        except SyntaxError as e:
            print(f"  ✗ Syntax error at line {e.lineno}: {e.msg}")
            print(f"    Restoring backup...")
            shutil.copy2(backup, VALIDATE_PY)
            return

        print(f"\n  Now re-run validation:")
        print(f"    python3 -m csre.validate_cei")
        print(f"\n  Expected NR result:")
        print(f"    ✗ Cronbach α — Norm. Renego.: α=0.404 (k=5, n=400)")
        print(f"      [excl. partial: voter_turnout_btw]")
        print(f"    (Still fails the 0.5 threshold, but the α value is now")
        print(f"     correct and the partial-coverage exclusion is documented)")
    else:
        print(f"\n  Dry run — use --apply to patch the file")


if __name__ == "__main__":
    main()
