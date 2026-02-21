#!/usr/bin/env python3
"""
Quick fix for the orphaned "Kreis Drill-Down"] line at ~line 775.
Run: python3 fix_dashboard.py
"""
from pathlib import Path

dash = Path("dashboard.py")
content = dash.read_text()

# Find and remove the orphaned line(s) — the v5 sidebar removal
# left behind continuation lines like:
#                       "🔍 Kreis Drill-Down"]
lines = content.split('\n')
new_lines = []
removed = 0
for i, line in enumerate(lines):
    stripped = line.strip()
    # Orphaned continuation: just a string + bracket, not part of a statement
    if stripped in ('"🔍 Kreis Drill-Down"]',
                    '"🌊 Wave Analysis", "🔧 Sensitivity Explorer",',
                    '"🔧 Sensitivity Explorer"]',
                    '"🌊 Wave Analysis",'):
        # Check it's not inside a valid pages += [...] block
        prev = new_lines[-1].strip() if new_lines else ''
        if 'pages' not in prev and '+=' not in prev and '[' not in prev:
            print(f"  Removing orphaned line {i+1}: {stripped}")
            removed += 1
            continue
    new_lines.append(line)

if removed:
    dash.write_text('\n'.join(new_lines))
    print(f"\n✓ Removed {removed} orphaned line(s). Testing syntax...")
    import py_compile
    try:
        py_compile.compile('dashboard.py', doraise=True)
        print("✓ dashboard.py compiles OK")
    except py_compile.PyCompileError as e:
        print(f"✗ Still has errors: {e}")
        print("  Restoring from backup...")
        import shutil
        bak = Path("dashboard.py.bak.dss")
        if bak.exists():
            shutil.copy2(bak, dash)
            print(f"  Restored from {bak}")
        else:
            print("  No backup found. Manual fix needed.")
else:
    print("No orphaned lines found. File looks clean.")
    import py_compile
    try:
        py_compile.compile('dashboard.py', doraise=True)
        print("✓ dashboard.py compiles OK")
    except py_compile.PyCompileError as e:
        print(f"✗ Syntax error: {e}")
        print("\nTry restoring from backup:")
        print("  cp dashboard.py.bak.dss dashboard.py")
        print("  python3 patches/integrate_dss.py --apply")
