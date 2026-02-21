#!/usr/bin/env python3
"""
Quick diagnostic: measure coverage improvement from enhanced Registergericht mapping.

Run BEFORE re-parsing to see projected improvement:
    python3 -m csre.ingestion.diagnose_mapping

Reads the cached parsed JSON + scans the bz2 for unmatched entries.
"""
import bz2
import json
import re
import time
from collections import Counter
from pathlib import Path

DATA_DIR = Path("data/vereinsregister")


def main():
    print("=" * 60)
    print("Registergericht Mapping Diagnostic")
    print("=" * 60)

    # Load the enhanced mapping
    from csre.ingestion.registergericht_kreis import (
        build_comprehensive_mapping, REGISTERGERICHT_KREIS, XJUSTIZ_TO_KREIS,
        load_gemeinde_to_kreis, resolve_kreis
    )

    # Build the old mapping (DB-only) for comparison
    try:
        from csre.ingestion.vereinsregister import _build_city_kreis_map, load_plz_concordance
        old_mapping = _build_city_kreis_map()
    except Exception:
        old_mapping = {}

    # Load PLZ concordance
    plz_map = {}
    plz_cache = DATA_DIR / "plz_to_kreis.json"
    if plz_cache.exists():
        with open(plz_cache) as f:
            plz_map = json.load(f)
    print(f"\n  PLZ concordance: {len(plz_map)} entries")
    print(f"  Old city mapping (DB-only): {len(old_mapping)} entries")

    # Build comprehensive mapping
    plz_csv = DATA_DIR / "zuordnung_plz_ort.csv"
    if not plz_csv.exists():
        # Try to find it
        for p in [DATA_DIR / "plz_concordance.csv",
                   Path("data/plz_to_kreis.csv")]:
            if p.exists():
                plz_csv = p
                break

    new_mapping = build_comprehensive_mapping(plz_csv, old_mapping)
    print(f"  New comprehensive mapping: {len(new_mapping):,} entries")
    print(f"  Registergericht table: {len(REGISTERGERICHT_KREIS)} courts")
    print(f"  XJustiz court codes: {len(XJUSTIZ_TO_KREIS)} codes")

    # Scan unmatched VR entries from bz2
    bz2_path = DATA_DIR / "de_companies_ocdata.jsonl.bz2"
    if not bz2_path.exists():
        print("\n  ⚠ No bz2 file found — cannot run diagnostic scan")
        return

    print(f"\n  Scanning VR entries to measure improvement...")
    t0 = time.time()

    total = 0
    vr = 0
    old_matched = 0
    new_matched = 0
    strategy_counts = Counter()
    unmatched_offices = Counter()
    unmatched_registrars = Counter()

    with bz2.open(bz2_path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total += 1

            if total % 500000 == 0:
                elapsed = time.time() - t0
                print(f"\r    {total:,} records, {vr:,} VR, "
                      f"old={old_matched:,} new={new_matched:,} ({elapsed:.0f}s)",
                      end="", flush=True)

            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue

            cn = record.get("company_number", "")
            attrs = record.get("all_attributes", {})
            reg_art = attrs.get("_registerArt", "")
            if reg_art != "VR" and "_VR" not in cn:
                continue

            vr += 1

            # Old matching: PLZ + DB city names
            city = attrs.get("registered_office", "")
            old_hit = False
            if city:
                old_hit = city.lower().strip() in old_mapping

            # New matching: full resolve
            ags, strategy = resolve_kreis(record, new_mapping, plz_map)
            if old_hit:
                old_matched += 1
            if ags:
                new_matched += 1
                strategy_counts[strategy] += 1
            else:
                if city:
                    unmatched_offices[city] += 1
                registrar = attrs.get("registrar", "")
                if registrar:
                    unmatched_registrars[registrar] += 1

    elapsed = time.time() - t0
    print(f"\r    Done in {elapsed:.0f}s")

    print(f"\n  Results:")
    print(f"    Total records:     {total:,}")
    print(f"    VR entries:        {vr:,}")
    print(f"    Old matching:      {old_matched:,} ({100*old_matched/vr:.1f}%)")
    print(f"    New matching:      {new_matched:,} ({100*new_matched/vr:.1f}%)")
    print(f"    Improvement:       +{new_matched - old_matched:,} entries")
    print(f"    Still unmatched:   {vr - new_matched:,}")

    print(f"\n  Strategy breakdown:")
    for strat, count in strategy_counts.most_common():
        print(f"    {strat:15s}: {count:>8,}")

    if unmatched_offices:
        print(f"\n  Top 20 unmatched registered_office values:")
        for office, count in unmatched_offices.most_common(20):
            print(f"    {office:40s}: {count:>6,}")

    if unmatched_registrars:
        print(f"\n  Top 20 unmatched registrar values:")
        for reg, count in unmatched_registrars.most_common(20):
            print(f"    {reg:40s}: {count:>6,}")


if __name__ == "__main__":
    main()
