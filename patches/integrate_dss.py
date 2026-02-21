#!/usr/bin/env python3
"""
CSRE DSS Integration — Patch Existing Files
=============================================

Applies minimal patches to dashboard.py and run_all.py to integrate
the Decision Support System.

Usage:
    python patches/integrate_dss.py              # Preview changes
    python patches/integrate_dss.py --apply      # Apply patches

This script is idempotent — running it twice won't duplicate changes.
"""

import sys
import re
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def patch_dashboard(dry_run=True):
    """Patch dashboard.py to include DSS pages."""
    path = PROJECT_ROOT / "dashboard.py"
    if not path.exists():
        print(f"  ⚠ {path} not found — skipping dashboard patches")
        return False

    content = path.read_text()
    changes = []

    # ── 1. Add/update DSS import block (after _HAS_CSRE block) ──
    if "render_dss_documents" not in content:
        # Remove old 3-page DSS import if present (upgrade path)
        if "_HAS_DSS" in content and "render_dss_scenarios" in content:
            # Find and replace the old import block
            old_start = content.index("# DSS — Decision Support System") if \
                "# DSS — Decision Support System" in content else None
            if old_start is not None:
                old_end = content.index("_HAS_DSS = False", old_start)
                old_end = content.index("\n", old_end) + 1
                content = content[:old_start] + content[old_end:]
                changes.append("Removed old 3-page DSS import block")
        import_block = (
            '\n# DSS — Decision Support System pages (optional)\n'
            'try:\n'
            '    from csre.dss.dashboard_pages import (\n'
            '        render_dss_scenarios,\n'
            '        render_dss_forecast_map,\n'
            '        render_dss_wave_analysis,\n'
            '        render_dss_sensitivity,\n'
            '        render_dss_kreis_drilldown,\n'
            '        render_dss_documents,\n'
            '    )\n'
            '    _HAS_DSS = True\n'
            'except ImportError:\n'
            '    _HAS_DSS = False\n'
        )
        marker = "_HAS_CSRE = False"
        if marker in content:
            idx = content.index(marker) + len(marker)
            eol = content.index("\n", idx) if "\n" in content[idx:] else len(content)
            content = content[:eol] + "\n" + import_block + content[eol:]
            changes.append("Added DSS import block")
        else:
            for fallback in ["st.set_page_config", "def "]:
                if fallback in content:
                    idx = content.index(fallback)
                    content = content[:idx] + import_block + "\n" + content[idx:]
                    changes.append("Added DSS import block (fallback)")
                    break

    # ── 2. Add DSS pages to sidebar navigation ────────────────────
    if '"📄 Documents"' not in content:
        # Remove old DSS sidebar if present (upgrade path)
        if '"🔮 Scenario Comparison"' in content and "_HAS_DSS" in content:
            lines = content.split('\n')
            new_lines = []
            i = 0
            removed = False
            while i < len(lines):
                line = lines[i]
                if 'if _HAS_DSS:' in line and not removed:
                    # Check if next non-empty line contains 'pages'
                    j = i + 1
                    while j < len(lines) and not lines[j].strip():
                        j += 1
                    if j < len(lines) and 'pages' in lines[j]:
                        # Found sidebar DSS block — skip it and continuations
                        base_indent = len(line) - len(line.lstrip())
                        i += 1
                        while i < len(lines):
                            l = lines[i]
                            if l.strip() == '':
                                i += 1
                                continue
                            cur_indent = len(l) - len(l.lstrip())
                            if cur_indent > base_indent:
                                i += 1  # skip continuation
                            else:
                                break
                        removed = True
                        continue
                new_lines.append(line)
                i += 1
            if removed:
                content = '\n'.join(new_lines)
                changes.append("Removed old DSS sidebar entries")
        marker = 'pages.append("🔬 Data Inventory")'
        if marker in content:
            idx = content.index(marker)
            line_start = content.rfind("\n", 0, idx) + 1
            indent = ""
            for ch in content[line_start:]:
                if ch in (" ", "\t"):
                    indent += ch
                else:
                    break
            dss_pages = (
                f'{indent}if _HAS_DSS:\n'
                f'{indent}    pages += ["🔮 Scenario Comparison", "🗺️ Forecast Map",\n'
                f'{indent}              "🌊 Wave Analysis", "🔧 Sensitivity Explorer",\n'
                f'{indent}              "🔍 Kreis Drill-Down", "📄 Documents"]\n'
            )
            content = content[:line_start] + dss_pages + content[line_start:]
            changes.append("Added DSS pages to sidebar")

    # ── 3. Add DSS routing blocks ─────────────────────────────────
    if "render_dss_documents(run_query)" not in content:
        # Remove old routing if present (upgrade path)
        for old_fn in ["render_dss_scenarios", "render_dss_wave_analysis",
                        "render_dss_sensitivity", "render_dss_forecast_map",
                        "render_dss_kreis_drilldown"]:
            pattern = rf'\n *elif page == "[^"]*":\n *{old_fn}\(run_query\)\n'
            content = re.sub(pattern, '\n', content)
        match = re.search(r'^( *)(elif page == "🔬 Data Inventory")', content, re.MULTILINE)
        if match:
            indent = match.group(1)
            routing = (
                f'\n{indent}elif page == "🔮 Scenario Comparison":\n'
                f'{indent}    render_dss_scenarios(run_query)\n'
                f'\n{indent}elif page == "🗺️ Forecast Map":\n'
                f'{indent}    render_dss_forecast_map(run_query)\n'
                f'\n{indent}elif page == "🌊 Wave Analysis":\n'
                f'{indent}    render_dss_wave_analysis(run_query)\n'
                f'\n{indent}elif page == "🔧 Sensitivity Explorer":\n'
                f'{indent}    render_dss_sensitivity(run_query)\n'
                f'\n{indent}elif page == "🔍 Kreis Drill-Down":\n'
                f'{indent}    render_dss_kreis_drilldown(run_query)\n'
                f'\n{indent}elif page == "📄 Documents":\n'
                f'{indent}    render_dss_documents(run_query)\n'
            )
            pos = match.start()
            content = content[:pos] + routing + "\n" + content[pos:]
            changes.append("Added DSS page routing")

    # ── 4. Update sidebar caption ─────────────────────────────────
    old_cap = "Aquifer (Surface → Percolation → Deep) + Elasticity"
    new_cap = "Aquifer (Surface → Percolation → Deep) + Elasticity + DSS"
    if old_cap in content and new_cap not in content:
        content = content.replace(old_cap, new_cap, 1)
        changes.append("Updated sidebar caption")

    # ── 5. Rebrand sidebar title: DRI → CSRE ──────────────────────
    old_sidebar_title = '🏛️ DRI Germany'
    new_sidebar_title = '🏛️ CSRE Germany'
    if old_sidebar_title in content and new_sidebar_title not in content:
        content = content.replace(old_sidebar_title, new_sidebar_title, 1)
        changes.append("Rebranded sidebar title: DRI → CSRE")

    old_sidebar_cap = 'Democratic Resilience Index\\nAquifer Model Prototype'
    new_sidebar_cap = 'Civic Society Resilience & Elasticity\\nAquifer Model · Decision Support'
    if old_sidebar_cap in content and new_sidebar_cap not in content:
        content = content.replace(old_sidebar_cap, new_sidebar_cap, 1)
        changes.append("Updated sidebar subtitle")

    # ── 6. Rebrand landing page title ─────────────────────────────
    old_landing = '# 🌍 Democratic Resilience Index — Germany'
    new_landing = '# 🌍 CSRE — Civic Society Resilience & Elasticity'
    if old_landing in content and new_landing not in content:
        content = content.replace(old_landing, new_landing, 1)
        changes.append("Rebranded landing page title")

    # ── 7. Update landing page description ────────────────────────
    old_desc = (
        "Democratic resilience is modeled like groundwater: **surface signals** (protests, events)\n"
        "        percolate through **institutional dynamics** (elections, press freedom) down to\n"
        "        **structural foundations** (inequality, education, demographics). The overall index\n"
        "        synthesizes all three layers."
    )
    new_desc = (
        "The CSRE platform measures democratic resilience and civic elasticity across ~400 German\n"
        "        districts (Kreise). Resilience is modeled like groundwater through the **Aquifer Model**:\n"
        "        fast-moving **surface signals** (protests, events) percolate through **institutional dynamics**\n"
        "        (elections, press freedom) down to slow-changing **structural foundations** (inequality,\n"
        "        education, demographics). **Civic elasticity** — society's capacity to deform under stress\n"
        "        and reconstitute — is measured across all layers via the Civic Elasticity Index (CEI).\n"
        "        The **Decision Support System** forecasts how civic capacity evolves under different\n"
        "        policy scenarios using a bistable reaction-diffusion model."
    )
    if old_desc in content and "CSRE platform measures" not in content:
        content = content.replace(old_desc, new_desc, 1)
        changes.append("Updated landing page description for CSRE framing")

    if not changes:
        print("  ✓ dashboard.py already patched")
        return False

    print(f"  dashboard.py: {len(changes)} changes")
    for c in changes:
        print(f"    • {c}")

    if not dry_run:
        backup = path.with_suffix(".py.bak.dss")
        if not backup.exists():
            shutil.copy2(path, backup)
            print(f"    Backup: {backup.name}")
        path.write_text(content)
        print(f"    ✓ Written")

    return True


def patch_run_all(dry_run=True):
    """Patch run_all.py to include DSS in the pipeline."""
    path = PROJECT_ROOT / "run_all.py"
    if not path.exists():
        print(f"  ⚠ {path} not found — skipping run_all patches")
        return False

    content = path.read_text()
    changes = []

    # ── 1. Add "dss" to argparse choices ──────────────────────────
    if '"dss"' not in content:
        match = re.search(r'(choices\s*=\s*\[.*?"inkar")', content, re.DOTALL)
        if match:
            end = match.end()
            content = content[:end] + ', "dss"' + content[end:]
            changes.append('Added "dss" to --source choices')

    # ── 2. Add DSS pipeline block ─────────────────────────────────
    if "csre.dss.run_dss" not in content:
        dss_block = (
            '\n'
            '        if args.source in ("dss", "all"):\n'
            '            try:\n'
            '                from csre.dss.run_dss import run_calibration, run_forecasts\n'
            '                result = run_calibration()\n'
            '                if result:\n'
            '                    rd, params, params_id, states = result\n'
            '                    run_forecasts(rd, params, params_id, states)\n'
            '                else:\n'
            '                    run_forecasts()\n'
            '            except Exception as e:\n'
            '                print(f"  ⚠ DSS pipeline failed: {e}")\n'
            '                print(f"    Continuing with other sources...")\n'
        )
        for marker in ["# ── Scoring pipeline", "# ── Scoring Pipeline",
                        "from models.scoring import"]:
            if marker in content:
                idx = content.index(marker)
                line_start = content.rfind("\n", 0, idx)
                content = content[:line_start] + dss_block + content[line_start:]
                changes.append("Added DSS pipeline block")
                break

    if not changes:
        print("  ✓ run_all.py already patched")
        return False

    print(f"  run_all.py: {len(changes)} changes")
    for c in changes:
        print(f"    • {c}")

    if not dry_run:
        backup = path.with_suffix(".py.bak.dss")
        if not backup.exists():
            shutil.copy2(path, backup)
            print(f"    Backup: {backup.name}")
        path.write_text(content)
        print(f"    ✓ Written")

    return True


def main():
    apply = "--apply" in sys.argv

    print("=" * 60)
    print("CSRE DSS Integration" + (" — DRY RUN" if not apply else " — APPLYING"))
    print("=" * 60)
    print(f"\nProject root: {PROJECT_ROOT}\n")

    if not apply:
        print("Preview mode. Use --apply to write changes.\n")

    patch_dashboard(dry_run=not apply)
    print()
    patch_run_all(dry_run=not apply)

    print(f"\n{'='*60}")
    if apply:
        print("✓ Patches applied. Backups saved as *.bak.dss")
        print("\nNext steps:")
        print("  1. python run_all.py --setup   (creates DSS tables)")
        print("  2. python -m csre.dss.run_dss  (calibrate + forecast)")
        print("  3. streamlit run dashboard.py   (view DSS pages)")
    else:
        print("Dry run complete. Run with --apply to write changes:")
        print(f"  python patches/integrate_dss.py --apply")


if __name__ == "__main__":
    main()
