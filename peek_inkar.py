#!/usr/bin/env python3
"""Quick peek at INKAR 2025 ZIP structure — run this first."""
import subprocess, sys, os, tempfile
from pathlib import Path

ZIP = Path("data/inkar/inkar_2025.zip")
if not ZIP.exists():
    print(f"Not found: {ZIP}")
    sys.exit(1)

# 1. Read the Readme
print("=== Readme.txt ===")
result = subprocess.run(
    ["unzip", "-p", str(ZIP), "Readme.txt"],
    capture_output=True, text=True, errors="replace"
)
print(result.stdout[:3000])

# 2. Peek at the CSV header + first 5 data rows
print("\n=== inkar_2025.csv — first 5 lines ===")
result = subprocess.run(
    ["unzip", "-p", str(ZIP), "inkar_2025.csv"],
    capture_output=True, errors="replace",
    # Only read first ~50KB
)
# unzip -p streams the whole thing, so we use head via shell instead
result = subprocess.run(
    f'unzip -p "{ZIP}" "inkar_2025.csv" | head -6',
    shell=True, capture_output=True, text=True, errors="replace"
)
lines = result.stdout.strip().split("\n")
for i, line in enumerate(lines):
    # Truncate long lines
    if len(line) > 500:
        print(f"Line {i}: {line[:500]}... [{len(line)} chars total]")
    else:
        print(f"Line {i}: {line}")

# 3. Count columns in header
if lines:
    header = lines[0]
    sep = ";" if ";" in header else ","
    cols = header.split(sep)
    print(f"\n=== Column analysis ===")
    print(f"Separator: '{sep}'")
    print(f"Total columns: {len(cols)}")
    print(f"First 20 columns: {cols[:20]}")
    print(f"Last 10 columns: {cols[-10:]}")

    # Look for year-like columns
    import re
    year_cols = [c.strip().strip('"') for c in cols if re.match(r'^\s*"?\d{4}"?\s*$', c)]
    print(f"Year-like columns ({len(year_cols)}): {year_cols[:10]}...{year_cols[-5:] if len(year_cols)>10 else ''}")

    # Look for indicator-related columns
    interesting = [c for c in cols if any(w in c.lower() for w in
                   ["indikator", "kennziff", "name", "raumein", "gebiets", "schlüssel"])]
    print(f"Metadata columns: {interesting[:15]}")

# 4. Count total rows (fast — just pipe through wc -l)
print("\n=== Row count (this may take a minute for 6GB) ===")
result = subprocess.run(
    f'unzip -p "{ZIP}" "inkar_2025.csv" | wc -l',
    shell=True, capture_output=True, text=True
)
print(f"Total lines: {result.stdout.strip()}")

# 5. Look for our target indicators in column names
print("\n=== Searching for target indicators in headers ===")
targets = {
    "unemployment": ["arbeitslosen", "arblos"],
    "gdp": ["bruttoinlandsprodukt", "bip"],
    "pop_density": ["bevölkerungsdichte", "einwohnerdichte", "bev.*dichte"],
    "migration": ["wanderungssaldo", "wanderung"],
    "child_poverty": ["kinderarmut", "kinder.*sgb", "sgb.*kinder"],
    "physician": ["hausärzte", "arztdichte", "ärzte"],
    "broadband": ["breitband", "mbit"],
    "sgb2": ["sgb.*ii.*quote", "hilfequote", "sgb2"],
}
if lines:
    header_lower = lines[0].lower()
    for name, patterns in targets.items():
        found = [p for p in patterns if p in header_lower]
        if found:
            print(f"  ✓ {name}: matched '{found[0]}'")
            # Find exact column names
            matching_cols = [c.strip().strip('"') for c in cols
                           if any(p in c.lower() for p in patterns)]
            print(f"    Columns: {matching_cols[:5]}")
        else:
            print(f"  ✗ {name}: not in header")
