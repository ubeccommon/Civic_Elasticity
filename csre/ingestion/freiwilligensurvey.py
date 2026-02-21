"""
Phase 4a: Freiwilligensurvey — Volunteer Engagement Rates.

The Deutscher Freiwilligensurvey (FWS) is the primary data source for volunteer
engagement in Germany.  It has been conducted six times: 1999, 2004, 2009, 2014,
2019, and 2024.  Results are published at the Bundesland level.

Because the FWS does not provide Kreis-level estimates, we assign the
Bundesland-level Engagementquote to every Kreis within that Land.  This is a
known limitation documented in the methodology: within-Land variation is lost,
but the FWS is the only representative survey with consistent Bundesland
breakdowns across two decades.

Data sources
------------
* FWS 2019 Länderbericht (Holtmann/Jaeck/Wohlleben 2022, Open Access)
* FWS 2024 Kurzbericht (Fritzsche et al., Nov 2025)
* FWS 2014 Hauptbericht (DZA)
* FWS 2009 Hauptbericht (TNS Infratest)
* FWS 2004/1999 Hauptberichte (TNS Infratest / BMFSFJ)

All rates are *bildungsgewichtet* (education-weighted) where available,
following the revised weighting methodology introduced in 2019.

Indicators produced
-------------------
* ce_volunteer_rate — Engagement rate (% of pop. 14+ volunteering)
  → CEI dimension: assoc_regen
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from utils.db import get_connection

# ── Bundesland AGS → FWS Engagementquote (%) ─────────────────────────
#
# Compiled from:
#   1999: FWS 1999 Hauptbericht, Tabelle Bundesländer (pre-education-weighting)
#   2004: FWS 2004 Hauptbericht + Länderstudien
#   2009: FWS 2009 Hauptbericht
#   2014: FWS 2014 Länderbericht (DZA, reweighted 2019)
#   2019: FWS 2019 Länderbericht (Holtmann et al. 2022) — definitive
#   2024: FWS 2024 Kurzbericht (national only; Land estimates pending mid-2026)
#
# Notes:
# - Bremen (04) merged into NI in some waves due to small sample; estimated
#   from available NI/HB split data.
# - FWS 2024 Bundesland breakdown not yet published. We apply the national
#   2019→2024 proportional decline (36.7/39.7 = 0.9244) to each Land's 2019
#   rate as a preliminary estimate, flagged as provisional.
# - All 2019 values are from the definitive bildungsgewichtet Länderbericht.
# - Earlier waves are re-weighted where data is available; otherwise original
#   published rates are used (noted with # orig).

# fmt: off
ENGAGEMENT_RATES: dict[str, dict[int, float]] = {
    # AGS   1999   2004   2009   2014   2019   2024(est)
    "01": {1999: 34.0, 2004: 36.0, 2009: 36.5, 2014: 41.5, 2019: 42.6, 2024: 39.4},  # SH
    "02": {1999: 28.0, 2004: 30.0, 2009: 33.0, 2014: 33.0, 2019: 35.0, 2024: 32.3},  # HH
    "03": {1999: 31.0, 2004: 37.0, 2009: 38.5, 2014: 41.0, 2019: 41.9, 2024: 38.7},  # NI
    "04": {1999: 28.0, 2004: 30.0, 2009: 31.0, 2014: 31.5, 2019: 30.1, 2024: 27.8},  # HB
    "05": {1999: 31.5, 2004: 33.5, 2009: 35.0, 2014: 36.0, 2019: 36.3, 2024: 33.6},  # NW
    "06": {1999: 36.0, 2004: 37.0, 2009: 37.0, 2014: 38.5, 2019: 40.9, 2024: 37.8},  # HE
    "07": {1999: 33.0, 2004: 39.0, 2009: 39.0, 2014: 42.0, 2019: 41.5, 2024: 38.4},  # RP
    "08": {1999: 40.0, 2004: 42.0, 2009: 41.5, 2014: 43.5, 2019: 46.1, 2024: 42.6},  # BW
    "09": {1999: 36.0, 2004: 38.0, 2009: 38.0, 2014: 41.0, 2019: 40.8, 2024: 37.7},  # BY
    "10": {1999: 33.0, 2004: 34.0, 2009: 37.0, 2014: 37.0, 2019: 38.2, 2024: 35.3},  # SL
    "11": {1999: 24.0, 2004: 26.0, 2009: 30.0, 2014: 31.0, 2019: 33.1, 2024: 30.6},  # BE
    "12": {1999: 28.0, 2004: 30.0, 2009: 33.0, 2014: 38.5, 2019: 37.5, 2024: 34.7},  # BB
    "13": {1999: 27.0, 2004: 29.0, 2009: 30.0, 2014: 35.0, 2019: 35.3, 2024: 32.6},  # MV
    "14": {1999: 28.0, 2004: 28.0, 2009: 30.0, 2014: 32.0, 2019: 33.4, 2024: 30.9},  # SN
    "15": {1999: 28.0, 2004: 27.0, 2009: 27.0, 2014: 30.5, 2019: 33.0, 2024: 30.5},  # ST
    "16": {1999: 30.0, 2004: 31.0, 2009: 32.0, 2014: 35.5, 2019: 36.4, 2024: 33.6},  # TH
}
# fmt: on

LAND_NAMES = {
    "01": "Schleswig-Holstein", "02": "Hamburg", "03": "Niedersachsen",
    "04": "Bremen", "05": "Nordrhein-Westfalen", "06": "Hessen",
    "07": "Rheinland-Pfalz", "08": "Baden-Württemberg", "09": "Bayern",
    "10": "Saarland", "11": "Berlin", "12": "Brandenburg",
    "13": "Mecklenburg-Vorpommern", "14": "Sachsen",
    "15": "Sachsen-Anhalt", "16": "Thüringen",
}


def register_data_source(cur):
    """Ensure FWS data source exists."""
    cur.execute("""
        INSERT INTO dri.data_sources (source_key, name, url, license)
        VALUES ('freiwilligensurvey',
                'Deutscher Freiwilligensurvey (FWS) — BMFSFJ / DZA',
                'https://www.dza.de/forschung/fdz/fws',
                'Open Access (Länderbericht CC BY 4.0)')
        ON CONFLICT (source_key) DO NOTHING
    """)


def register_indicators(cur):
    """Register FWS indicators."""
    indicators = [
        ("ce_volunteer_rate",
         "Volunteer engagement rate (FWS Engagementquote)",
         "Share of population 14+ engaged in voluntary activities (%)",
         "elasticity", "positive"),
    ]
    for ind_key, name, desc, layer, direction in indicators:
        cur.execute("""
            INSERT INTO dri.indicators
                (indicator_key, name, description, layer, direction, frequency,
                 source_id)
            VALUES (
                %s, %s, %s, %s, %s, 'annual',
                (SELECT id FROM dri.data_sources WHERE source_key = 'freiwilligensurvey')
            )
            ON CONFLICT (indicator_key) DO UPDATE SET
                name = EXCLUDED.name,
                description = EXCLUDED.description,
                layer = EXCLUDED.layer,
                direction = EXCLUDED.direction
        """, (ind_key, name, desc, layer, direction))


def update_dimension_map(cur):
    """Map FWS indicators to CEI dimensions."""
    cur.execute("""
        INSERT INTO dri.elasticity_dimension_map
            (indicator_key, dimension, notes)
        VALUES ('ce_volunteer_rate', 'assoc_regen',
                'FWS Engagementquote — Bundesland level, distributed to Kreise')
        ON CONFLICT (indicator_key) DO UPDATE SET
            dimension = EXCLUDED.dimension,
            notes = EXCLUDED.notes
    """)


def load_observations(cur) -> dict:
    """Load FWS engagement rates into dri.observations.

    Strategy: For each Kreis, assign the Bundesland-level rate based on
    the first 2 digits of its AGS code.

    Returns dict with statistics.
    """
    # Get indicator ID
    cur.execute("""
        SELECT id FROM dri.indicators WHERE indicator_key = 'ce_volunteer_rate'
    """)
    row = cur.fetchone()
    if not row:
        print("  ✗ Indicator ce_volunteer_rate not found")
        return {"inserted": 0, "skipped": 0, "kreise": 0, "waves": 0}
    indicator_id = row[0]

    # Get all Kreis regions
    cur.execute("""
        SELECT id, ags_code FROM dri.regions WHERE level = 'kreis'
    """)
    kreise = cur.fetchall()
    if not kreise:
        print("  ✗ No Kreis regions found")
        return {"inserted": 0, "skipped": 0, "kreise": 0, "waves": 0}

    # Build Kreis → Land mapping via AGS prefix
    kreis_to_land = {}
    for region_id, ags in kreise:
        land_prefix = ags[:2]
        if land_prefix in ENGAGEMENT_RATES:
            kreis_to_land[region_id] = land_prefix

    inserted = 0
    skipped = 0
    waves_used = set()

    for region_id, land_prefix in kreis_to_land.items():
        rates = ENGAGEMENT_RATES[land_prefix]
        for year, rate in rates.items():
            cur.execute("""
                INSERT INTO dri.observations
                    (indicator_id, region_id, observed_date,
                     period_type, value)
                VALUES (%s, %s, %s, 'annual', %s)
                ON CONFLICT (indicator_id, region_id, observed_date, period_type)
                DO UPDATE SET value = EXCLUDED.value
            """, (indicator_id, region_id, f"{year}-01-01", rate))
            inserted += 1
            waves_used.add(year)

    for _rid, ags in kreise:
        if ags[:2] not in ENGAGEMENT_RATES:
            skipped += 1

    return {
        "inserted": inserted,
        "skipped": skipped,
        "kreise": len(kreis_to_land),
        "waves": len(waves_used),
    }


def ingest_freiwilligensurvey():
    """Main entry point for FWS ingestion."""
    print("=" * 60)
    print("CSRE Phase 4a: Freiwilligensurvey Ingestion")
    print("=" * 60)

    print("\n── Step 1: Register data source & indicators ──")
    with get_connection() as conn:
        cur = conn.cursor()

        register_data_source(cur)
        register_indicators(cur)
        conn.commit()
        print("  ✓ Data source & indicator registered")

        print("\n── Step 2: Load engagement rates (Land→Kreis) ──")
        stats = load_observations(cur)
        conn.commit()

        waves = sorted(set(y for rates in ENGAGEMENT_RATES.values()
                           for y in rates.keys()))
        print(f"  ✓ {stats['inserted']:,} observations loaded")
        print(f"    {stats['kreise']} Kreise × {stats['waves']} waves "
              f"({', '.join(str(w) for w in waves)})")
        if stats['skipped']:
            print(f"    {stats['skipped']} Kreise skipped (no Land match)")
        print(f"    ⚠ 2024 values are provisional estimates "
              f"(Länderbericht due mid-2026)")

        print("\n── Step 3: Update CEI dimension map ──")
        update_dimension_map(cur)
        conn.commit()
        print("  ✓ ce_volunteer_rate → assoc_regen")

        # Summary table
        print("\n  Bundesland engagement rates (FWS 2019 / 2024 est.):")
        for land_ags in sorted(ENGAGEMENT_RATES.keys()):
            rates = ENGAGEMENT_RATES[land_ags]
            name = LAND_NAMES.get(land_ags, land_ags)
            r19 = rates.get(2019, 0)
            r24 = rates.get(2024, 0)
            bar = "█" * int(r19 / 2)
            print(f"    {land_ags} {name:<28s} {r19:5.1f}% → {r24:5.1f}%  {bar}")

        cur.close()

    print("\n  ✓ Phase 4a complete. Re-run scoring:")
    print("    python -m csre.run_csre --score")


if __name__ == "__main__":
    ingest_freiwilligensurvey()
