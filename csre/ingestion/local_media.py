"""
Phase 4c: Local Media Density — Media Pluralism Indicator.

Measures local media availability as a proxy for normative renegotiation
capacity.  A functioning local public sphere requires media outlets that
provide local political information.

Data sources (in order of preference)
--------------------------------------
1. **Manual CSV** — Researcher-compiled data on local media outlets per Kreis.
   Expected at: data/local_media/local_media_outlets.csv
   Columns: ags_kreis, newspaper_titles, local_radio, local_tv, online_portals

2. **IVW circulation data** — The Informationsgemeinschaft zur Feststellung
   der Verbreitung von Werbeträgern publishes newspaper circulation by title.
   Geographic mapping is complex (circulation areas ≠ Kreise), so this
   requires manual preprocessing.

3. **Bundesland proxy** — If no Kreis-level data is available, we derive a
   rough proxy from the number of registered local/regional radio stations
   per Bundesland (from Landesmedienanstalten annual reports).

All modes produce:
* ce_local_media_density — Number of distinct local media outlets per Kreis
  (or Land-level estimate)
  → CEI dimension: norm_renego

Note: The ce_broadband indicator (already ingested from INKAR) partially
captures digital media infrastructure.  This indicator adds the *content
provision* dimension — whether there are actual local journalism outlets
producing original local reporting.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from utils.db import get_connection

DATA_DIR = Path("data/local_media")

# ── Bundesland-level proxy data ──────────────────────────────────────
#
# Approximate count of distinct local/regional media entities per Land:
# - Regional daily newspapers (Tageszeitungen with local editions)
# - Licensed local/regional private radio stations
# - Licensed local TV stations (where applicable)
#
# Sources: BDZV Jahrbuch 2023, Landesmedienanstalten annual reports 2022,
#          ALM/KEK Medienkonzentrationsbericht 2022
#
# Format: {land_ags: (newspapers, local_radio, local_tv, pop_millions)}

# fmt: off
LAND_MEDIA_PROXY = {
    "01": (  6,  3, 1,  2.91),  # SH — sh:z, KN, Lübecker Nachrichten + R.SH, delta
    "02": (  1,  5, 1,  1.85),  # HH — Hamburger Abendblatt + multiple city radio
    "03": ( 13, 15, 0,  8.00),  # NI — diverse newspaper landscape
    "04": (  2,  2, 0,  0.68),  # HB — Weser-Kurier, Bremer Nachrichten
    "05": ( 35, 45, 9, 17.95),  # NW — largest market, many local papers + radio
    "06": ( 10, 11, 1,  6.29),  # HE — FAZ region, diverse landscape
    "07": (  8,  7, 0,  4.10),  # RP — Rhein-Zeitung, Trierischer Volksfreund etc.
    "08": ( 22, 12, 0, 11.10),  # BW — strong local press tradition
    "09": ( 28, 17, 16, 13.14),  # BY — strongest local TV (BLR model)
    "10": (  2,  3, 0,  0.98),  # SL — Saarbrücker Zeitung near-monopoly
    "11": (  3,  8, 2,  3.66),  # BE — Tagesspiegel, BZ, Berliner Zeitung
    "12": (  3,  3, 1,  2.53),  # BB — Märkische Allgemeine + Lausitzer Rundschau
    "13": (  3,  3, 1,  1.61),  # MV — Ostsee-Zeitung, Nordkurier, SVZ
    "14": (  6,  8, 3,  4.06),  # SN — Freie Presse, LVZ, SZ + local radio
    "15": (  4,  3, 1,  2.18),  # ST — MZ, Volksstimme
    "16": (  5,  5, 1,  2.12),  # TH — Thüringer Allgemeine, OTZ, Freies Wort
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
    """Register media data source."""
    cur.execute("""
        INSERT INTO dri.data_sources (source_key, name, url, license)
        VALUES ('landesmedienanstalten',
                'Landesmedienanstalten / BDZV — Local Media Density',
                'https://www.die-medienanstalten.de/',
                'Published aggregate data; individual compilations')
        ON CONFLICT (source_key) DO NOTHING
    """)


def register_indicators(cur):
    """Register local media density indicator."""
    cur.execute("""
        INSERT INTO dri.indicators
            (indicator_key, name, description, layer, direction, frequency,
             source_id)
        VALUES (
            'ce_local_media_density',
            'Local media outlet density',
            'Number of distinct local media outlets (newspapers, radio, TV) '
            'available in the Kreis. Higher values indicate richer local '
            'information ecosystem for public deliberation.',
            'elasticity', 'positive', 'annual',
            (SELECT id FROM dri.data_sources
             WHERE source_key = 'landesmedienanstalten')
        )
        ON CONFLICT (indicator_key) DO UPDATE SET
            description = EXCLUDED.description,
            layer = EXCLUDED.layer,
            direction = EXCLUDED.direction
    """)


def update_dimension_map(cur):
    """Map local media indicator to CEI dimension."""
    cur.execute("""
        INSERT INTO dri.elasticity_dimension_map
            (indicator_key, dimension, notes)
        VALUES ('ce_local_media_density', 'norm_renego',
                'Local media outlets — proxy for local public sphere quality')
        ON CONFLICT (indicator_key) DO UPDATE SET
            dimension = EXCLUDED.dimension,
            notes = EXCLUDED.notes
    """)


def try_load_csv(csv_path: Path) -> Optional[list[dict]]:
    """Attempt to load Kreis-level media outlet CSV.

    Expected columns:
      ags_kreis — 5-digit AGS code
      newspaper_titles — count of distinct local daily/weekly newspapers
      local_radio — count of local/regional radio stations
      local_tv — count of local TV stations
      online_portals — count of local online news portals (optional)
    """
    if not csv_path.exists():
        return None

    print(f"  Loading CSV from {csv_path} ...")
    rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)

    print(f"  ✓ {len(rows):,} Kreis records loaded from CSV")
    return rows


def load_observations_from_csv(cur, rows: list[dict]) -> dict:
    """Load Kreis-level media data from CSV."""
    cur.execute("""
        SELECT id FROM dri.indicators
        WHERE indicator_key = 'ce_local_media_density'
    """)
    indicator_id = cur.fetchone()[0]

    cur.execute("SELECT ags_code, id FROM dri.regions WHERE level = 'kreis'")
    ags_to_region = dict(cur.fetchall())

    inserted = 0
    for row in rows:
        ags = row.get("ags_kreis", "")
        region_id = ags_to_region.get(ags)
        if not region_id:
            continue

        # Sum all media types
        total = (
            int(row.get("newspaper_titles", 0))
            + int(row.get("local_radio", 0))
            + int(row.get("local_tv", 0))
            + int(row.get("online_portals", 0))
        )

        cur.execute("""
            INSERT INTO dri.observations
                (indicator_id, region_id, observed_date, period_type, value)
            VALUES (%s, %s, '2022-01-01', 'annual', %s)
            ON CONFLICT (indicator_id, region_id, observed_date, period_type)
            DO UPDATE SET value = EXCLUDED.value
        """, (indicator_id, region_id, float(total)))
        inserted += 1

    return {"inserted": inserted, "source": "csv_kreis"}


def load_observations_from_land_proxy(cur) -> dict:
    """Fallback: Distribute Land-level media counts to Kreise.

    We compute a per-capita media density (outlets per million population)
    and assign it uniformly to all Kreise within the Land.
    """
    cur.execute("""
        SELECT id FROM dri.indicators
        WHERE indicator_key = 'ce_local_media_density'
    """)
    indicator_id = cur.fetchone()[0]

    cur.execute("SELECT id, ags_code FROM dri.regions WHERE level = 'kreis'")
    kreise = cur.fetchall()

    inserted = 0
    for region_id, ags in kreise:
        land_prefix = ags[:2]
        proxy = LAND_MEDIA_PROXY.get(land_prefix)
        if not proxy:
            continue

        newspapers, radio, tv, pop_m = proxy
        total_outlets = newspapers + radio + tv
        # Per-million density, assigned to each Kreis
        density_per_m = total_outlets / pop_m

        cur.execute("""
            INSERT INTO dri.observations
                (indicator_id, region_id, observed_date, period_type, value)
            VALUES (%s, %s, '2022-01-01', 'annual', %s)
            ON CONFLICT (indicator_id, region_id, observed_date, period_type)
            DO UPDATE SET value = EXCLUDED.value
        """, (indicator_id, region_id, round(density_per_m, 2)))
        inserted += 1

    return {"inserted": inserted, "source": "land_proxy"}


def ingest_local_media(csv_path: Optional[Path] = None):
    """Main entry point for local media density ingestion."""
    print("=" * 60)
    print("CSRE Phase 4c: Local Media Density Ingestion")
    print("=" * 60)

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if csv_path is None:
        csv_path = DATA_DIR / "local_media_outlets.csv"

    print("\n── Step 1: Register data source & indicators ──")
    with get_connection() as conn:
        cur = conn.cursor()

        register_data_source(cur)
        register_indicators(cur)
        conn.commit()
        print("  ✓ Data source & indicator registered")

        print("\n── Step 2: Load observations ──")

        csv_rows = try_load_csv(csv_path)
        if csv_rows:
            stats = load_observations_from_csv(cur, csv_rows)
            print(f"  ✓ {stats['inserted']:,} Kreis observations (CSV)")
        else:
            print(f"  ⚠ No CSV at {csv_path}")
            print("    Using Bundesland proxy data (BDZV/Landesmedienanstalten)")
            stats = load_observations_from_land_proxy(cur)
            print(f"  ✓ {stats['inserted']:,} Kreis observations (Land proxy)")

        conn.commit()

        print("\n── Step 3: Update CEI dimension map ──")
        update_dimension_map(cur)
        conn.commit()
        print("  ✓ ce_local_media_density → norm_renego")

        # Summary
        if stats["source"] == "land_proxy":
            print("\n  Local media density by Land (outlets per million pop.):")
            for land_ags in sorted(LAND_MEDIA_PROXY.keys()):
                news, radio, tv, pop_m = LAND_MEDIA_PROXY[land_ags]
                total = news + radio + tv
                density = total / pop_m
                name = LAND_NAMES.get(land_ags, land_ags)
                bar = "█" * int(density)
                print(f"    {land_ags} {name:<28s} {total:3d} outlets  "
                      f"({density:5.1f}/M)  {bar}")

        cur.close()

    print("\n  ✓ Phase 4c complete. Re-run scoring:")
    print("    python -m csre.run_csre --score")


if __name__ == "__main__":
    ingest_local_media()
