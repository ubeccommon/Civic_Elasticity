"""
INKAR (Indikatoren und Karten zur Raum- und Stadtentwicklung) data client.
Fetches Kreis-level indicators from BBSR's regional indicator database.

The old undocumented JSON API (/WS/Rest/...) was retired circa 2024 when
INKAR migrated to Azure hosting.  This module uses the official bulk
download ZIP (Gesamtdatei) instead.

Data source:
    https://www.bbr-server.de/imagemap/inkar/download/inkar_2025.zip

The ZIP contains a single ~6.6 GB CSV in long format:
    Bereich;ID;Kuerzel;Indikator;Raumbezug;Kennziffer;Name;Zeitbezug;Wert

    - Bereich:    theme (EU, Arbeitsmarkt, ...)
    - ID:         INKAR indicator ID (integer, not stable across editions)
    - Kuerzel:    short code (stable, used for matching)
    - Indikator:  human-readable indicator name
    - Raumbezug:  geography level (EU27, NUTS0, Kreise, Gemeinden, ...)
    - Kennziffer:  AGS code (5-digit for Kreise)
    - Name:       region name
    - Zeitbezug:  year
    - Wert:       value (comma as decimal separator)

The ZIP uses Deflate64 compression, which Python's zipfile cannot handle.
We use the system `7z` command to stream-extract.

Usage:
    # Explore: list available Kreise indicators
    python3 ingestion/inkar.py --explore

    # Ingest all configured indicators
    python3 ingestion/inkar.py

    # Ingest from a pre-downloaded ZIP
    python3 ingestion/inkar.py --zip data/inkar/inkar_2025.zip

    # Ingest a specific indicator
    python3 ingestion/inkar.py --indicator inkar_unemployment

    # Dry run — parse and count but don't write to DB
    python3 ingestion/inkar.py --dry-run
"""
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

# Add project root to path (so `utils.db` resolves when run directly)
sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

# DB imports are lazy — only needed for ingestion, not for --explore
_db = None


def _get_db():
    """Lazy-load DB utilities (avoids import errors in explore-only mode)."""
    global _db
    if _db is None:
        from utils.db import (
            get_or_create_indicator, get_connection,
            upsert_observations, log_ingestion, complete_ingestion
        )
        _db = {
            "get_or_create_indicator": get_or_create_indicator,
            "get_connection": get_connection,
            "upsert_observations": upsert_observations,
            "log_ingestion": log_ingestion,
            "complete_ingestion": complete_ingestion,
        }
    return _db


# ─── INKAR bulk download URLs ──────────────────────────────────────────
INKAR_DOWNLOADS = {
    "2025": "https://www.bbr-server.de/imagemap/inkar/download/inkar_2025.zip",
    "2024": "https://www.bbr-server.de/imagemap/inkar/download/inkar_2024.zip",
    "2022": "https://www.bbr-server.de/imagemap/inkar/download/inkar_2022.zip",
}
DEFAULT_EDITION = "2025"
CACHE_DIR = Path(__file__).parent.parent / "data" / "inkar"
CSV_FILENAME = "inkar_2025.csv"  # name inside the ZIP

# ─── Indicator configuration ──────────────────────────────────────────
# Maps our indicator_key → INKAR Kuerzel + metadata.
# Kuerzel values discovered from the actual inkar_2025.csv.
# Some Kuerzel appear under multiple IDs (different Bereiche); we accept all.

INKAR_INDICATORS = {
    "inkar_unemployment": {
        "kuerzel": "q_alo",
        "inkar_name": "Arbeitslosenquote",
        "layer": "deep",
        "source": "inkar",
        "description": "Unemployment rate by Kreis (%)",
        "unit": "percent",
        "direction": "negative",
        "frequency": "annual",
    },
    "inkar_gdp_per_capita": {
        "kuerzel": "q_bip_ew",
        "inkar_name": "Bruttoinlandsprodukt je Einwohner",
        "layer": "deep",
        "source": "inkar",
        "description": "GDP per capita by Kreis (thousand EUR)",
        "unit": "thousand_eur",
        "direction": "positive",
        "frequency": "annual",
    },
    "inkar_population_density": {
        "kuerzel": "q_bev_fl",
        "inkar_name": "Einwohnerdichte",
        "layer": "deep",
        "source": "inkar",
        "description": "Population density by Kreis (persons/km²)",
        "unit": "persons_per_km2",
        "direction": "neutral",
        "frequency": "annual",
    },
    "inkar_migration_balance": {
        "kuerzel": "i_wans_b",
        "inkar_name": "Binnenwanderungssaldo",
        "layer": "deep",
        "source": "inkar",
        "description": "Internal net migration balance per 1000 inhabitants",
        "unit": "per_1000",
        "direction": "neutral",
        "frequency": "annual",
    },
    "inkar_child_poverty": {
        "kuerzel": "q_newfBGu15_bev",
        "inkar_name": "Kinderarmut",
        "layer": "deep",
        "source": "inkar",
        "description": "Children in SGB II households (% under 15)",
        "unit": "percent",
        "direction": "negative",
        "frequency": "annual",
    },
    "inkar_physician_density": {
        "kuerzel": "q_hausarzt_bev",
        "inkar_name": "Hausärzte",
        "layer": "deep",
        "source": "inkar",
        "description": "GPs (Hausärzte) per 10,000 inhabitants",
        "unit": "per_10k",
        "direction": "positive",
        "frequency": "annual",
    },
    "inkar_broadband": {
        "kuerzel": "a_bb_50Mbits",
        "inkar_name": "Bandbreitenverfügbarkeit mindestens 50 Mbit/s",
        "layer": "deep",
        "source": "inkar",
        "description": "Broadband availability >= 50 Mbit/s (%)",
        "unit": "percent",
        "direction": "positive",
        "frequency": "annual",
    },
    "inkar_sgb2_rate": {
        "kuerzel": "q_SGBII",
        "inkar_name": "SGB II - Quote",
        "layer": "deep",
        "source": "inkar",
        "description": "SGB II welfare recipients rate (%)",
        "unit": "percent",
        "direction": "negative",
        "frequency": "annual",
    },
}

# Reverse map: kuerzel → list of our indicator keys
_KUERZEL_MAP = {}
for _key, _meta in INKAR_INDICATORS.items():
    _k = _meta["kuerzel"]
    _KUERZEL_MAP.setdefault(_k, []).append(_key)

# Set of target kuerzel for fast filtering during streaming parse
_TARGET_KUERZEL = set(_KUERZEL_MAP.keys())


# ─── ZIP download ─────────────────────────────────────────────────────

def download_inkar_zip(edition: str = DEFAULT_EDITION,
                       force: bool = False) -> Path:
    """Download INKAR Gesamtdatei ZIP, caching locally."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    local_path = CACHE_DIR / f"inkar_{edition}.zip"

    if local_path.exists() and not force:
        size_mb = local_path.stat().st_size / (1024 * 1024)
        print(f"  Using cached {local_path} ({size_mb:.1f} MB)")
        return local_path

    url = INKAR_DOWNLOADS.get(edition)
    if not url:
        raise ValueError(f"No download URL for INKAR edition {edition}. "
                         f"Available: {list(INKAR_DOWNLOADS.keys())}")

    print(f"  Downloading INKAR {edition} from {url} ...")
    resp = requests.get(url, stream=True, timeout=120, verify=False)
    resp.raise_for_status()

    total = int(resp.headers.get("content-length", 0))
    downloaded = 0
    with open(local_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=64 * 1024):
            f.write(chunk)
            downloaded += len(chunk)
            if total:
                pct = downloaded / total * 100
                print(f"\r  {downloaded / 1024 / 1024:.1f} / "
                      f"{total / 1024 / 1024:.1f} MB ({pct:.0f}%)", end="")
    print()
    size_mb = local_path.stat().st_size / (1024 * 1024)
    print(f"  ✓ Saved to {local_path} ({size_mb:.1f} MB)")
    return local_path


# ─── 7z stream extraction ────────────────────────────────────────────

def _find_7z() -> str:
    """Find 7z binary."""
    for name in ("7z", "7za", "7zz"):
        path = shutil.which(name)
        if path:
            return path
    raise FileNotFoundError(
        "7z not found. Install with: sudo apt-get install -y p7zip-full"
    )


def stream_csv_lines(zip_path: Path, csv_name: str = None):
    """
    Stream lines from a CSV inside a Deflate64 ZIP via 7z.

    Yields decoded text lines (without newline).
    """
    if csv_name is None:
        csv_name = CSV_FILENAME

    cmd_7z = _find_7z()
    proc = subprocess.Popen(
        [cmd_7z, "e", "-so", str(zip_path), csv_name],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    # Read in 4 MB chunks, split into lines
    remainder = b""
    for chunk in iter(lambda: proc.stdout.read(4 * 1024 * 1024), b""):
        data = remainder + chunk
        lines = data.split(b"\n")
        remainder = lines.pop()  # incomplete last line
        for raw_line in lines:
            try:
                yield raw_line.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                try:
                    yield raw_line.decode("latin-1").strip()
                except Exception:
                    continue
    # Final remainder
    if remainder.strip():
        try:
            yield remainder.decode("utf-8-sig").strip()
        except Exception:
            pass
    proc.stdout.close()
    proc.wait()


def parse_kreise_observations(zip_path: Path,
                              target_kuerzel: set = None,
                              max_rows: int = None) -> dict:
    """
    Stream-parse the INKAR CSV, filtering for Kreise + target indicators.

    Returns: {kuerzel: [{ags, name, year, value}, ...]}
    """
    if target_kuerzel is None:
        target_kuerzel = _TARGET_KUERZEL

    results = {k: [] for k in target_kuerzel}
    row_count = 0
    match_count = 0

    for line in stream_csv_lines(zip_path):
        if not line:
            continue
        # Skip header
        if line.startswith("Bereich;"):
            continue

        row_count += 1

        # Fast pre-filter: ";Kreise;" must appear before full split
        if ";Kreise;" not in line:
            continue

        parts = line.split(";")
        if len(parts) < 9:
            continue

        # Columns: Bereich;ID;Kuerzel;Indikator;Raumbezug;Kennziffer;Name;Zeitbezug;Wert
        raumbezug = parts[4]
        if raumbezug != "Kreise":
            continue

        kuerzel = parts[2]
        if kuerzel not in target_kuerzel:
            continue

        kennziffer = parts[5].strip()
        # INKAR uses 8-digit Gemeindeschlüssel even for Kreise
        # (5-digit AGS + '000'). Accept both 5 and 8 digit codes.
        if re.match(r"^\d{8}$", kennziffer):
            kennziffer = kennziffer[:5]  # truncate to Kreis AGS
        elif not re.match(r"^\d{5}$", kennziffer):
            continue

        name = parts[6].strip()
        zeitbezug = parts[7].strip()
        wert_str = parts[8].strip().replace(",", ".")

        # Parse year
        try:
            year = int(zeitbezug)
        except ValueError:
            continue

        # Parse value — skip missing markers
        if wert_str in ("", "-", ".", "...", "/", "x"):
            continue
        try:
            value = float(wert_str)
        except ValueError:
            continue

        results[kuerzel].append({
            "ags": kennziffer,
            "name": name,
            "year": year,
            "value": value,
        })
        match_count += 1

        if max_rows and match_count >= max_rows:
            break

        # Progress every 5M rows
        if row_count % 5_000_000 == 0:
            print(f"\r    ... {row_count / 1_000_000:.0f}M rows scanned, "
                  f"{match_count:,} matches", end="", flush=True)

    if row_count > 1_000_000:
        print(f"\r    Scanned {row_count / 1_000_000:.1f}M rows, "
              f"{match_count:,} Kreise observations matched")

    return results


# ─── Explore mode ─────────────────────────────────────────────────────

def explore_kreise_indicators(zip_path: Path):
    """List all indicators available at Kreise level."""
    print(f"\n{'='*70}")
    print(f"Scanning INKAR for Kreise-level indicators ...")
    print(f"(This streams ~6.6 GB — may take a few minutes)")
    print(f"{'='*70}\n")

    indicators = {}  # kuerzel → {name, id, bereich, kreise, years}
    row_count = 0

    for line in stream_csv_lines(zip_path):
        if not line or line.startswith("Bereich;"):
            continue
        row_count += 1
        if ";Kreise;" not in line:
            continue

        parts = line.split(";")
        if len(parts) < 9 or parts[4] != "Kreise":
            continue

        kuerzel = parts[2]
        kennziffer = parts[5].strip()
        if re.match(r"^\d{8}$", kennziffer):
            kennziffer = kennziffer[:5]
        elif not re.match(r"^\d{5}$", kennziffer):
            continue

        try:
            year = int(parts[7].strip())
        except ValueError:
            continue

        if kuerzel not in indicators:
            indicators[kuerzel] = {
                "name": parts[3].strip(),
                "id": parts[1].strip(),
                "bereich": parts[0].strip(),
                "kreise": set(),
                "years": set(),
            }
        indicators[kuerzel]["kreise"].add(kennziffer)
        indicators[kuerzel]["years"].add(year)

        if row_count % 5_000_000 == 0:
            print(f"\r  ... {row_count / 1_000_000:.0f}M rows, "
                  f"{len(indicators)} indicators found", end="", flush=True)

    print(f"\r  Scanned {row_count / 1_000_000:.1f}M rows total")
    print(f"\n  {len(indicators)} unique Kreise-level indicators\n")

    print(f"  {'Kuerzel':<25} {'Name':<50} {'Kreise':>6} {'Years':>12}")
    print(f"  {'─'*25} {'─'*50} {'─'*6} {'─'*12}")

    for k in sorted(indicators.keys()):
        info = indicators[k]
        years = sorted(info["years"])
        yr_range = f"{min(years)}-{max(years)}" if years else "?"
        print(f"  {k:<25} {info['name'][:50]:<50} "
              f"{len(info['kreise']):>6} {yr_range:>12}")

    # Match our targets
    print(f"\n{'='*70}")
    print(f"Target indicator matching")
    print(f"{'='*70}")
    for key, meta in INKAR_INDICATORS.items():
        kuerzel = meta["kuerzel"]
        if kuerzel in indicators:
            info = indicators[kuerzel]
            years = sorted(info["years"])
            print(f"  ✓ {key:<30} → {kuerzel:<20} "
                  f"{len(info['kreise'])} Kreise, {min(years)}-{max(years)}")
        else:
            print(f"  ✗ {key:<30} → {kuerzel:<20} NOT FOUND")


# ─── Region helpers ───────────────────────────────────────────────────

def ensure_kreis_region(ags: str, name: str, conn) -> int:
    """Get or create a Kreis region, return region_id."""
    cur = conn.cursor()
    cur.execute("SELECT id FROM dri.regions WHERE ags_code = %s", (ags,))
    row = cur.fetchone()
    if row:
        cur.close()
        return row[0]

    parent_ags = ags[:2]
    cur.execute("""
        INSERT INTO dri.regions (ags_code, name, level, parent_ags)
        VALUES (%s, %s, 'kreis', %s)
        ON CONFLICT (ags_code) DO NOTHING
        RETURNING id
    """, (ags, name, parent_ags))
    result = cur.fetchone()
    conn.commit()

    if result is None:
        cur.execute("SELECT id FROM dri.regions WHERE ags_code = %s", (ags,))
        result = cur.fetchone()

    cur.close()
    return result[0] if result else None


# ─── Ingestion ────────────────────────────────────────────────────────

def ingest_inkar(zip_path: Path = None, edition: str = DEFAULT_EDITION,
                 only_indicator: str = None, dry_run: bool = False):
    """Ingest INKAR indicators from bulk ZIP into the database."""
    print(f"\n{'='*60}")
    print(f"Ingesting Kreis-level data from INKAR (BBSR)")
    print(f"{'='*60}")

    # Resolve ZIP
    if zip_path is None:
        zip_path = download_inkar_zip(edition)
    if not zip_path.exists():
        print(f"  ✗ ZIP not found: {zip_path}")
        return

    # Check 7z
    try:
        _find_7z()
    except FileNotFoundError as e:
        print(f"  ✗ {e}")
        return

    # Determine which indicators to ingest
    indicators = INKAR_INDICATORS
    if only_indicator:
        if only_indicator not in indicators:
            print(f"  ✗ Unknown indicator: {only_indicator}")
            print(f"    Available: {', '.join(indicators.keys())}")
            return
        indicators = {only_indicator: indicators[only_indicator]}

    target_kuerzel = {meta["kuerzel"] for meta in indicators.values()}

    # Stream-parse the CSV in one pass (~6.6 GB)
    print(f"\n  Streaming CSV for {len(target_kuerzel)} indicator(s) "
          f"at Kreise level ...")
    t0 = time.time()
    raw_data = parse_kreise_observations(zip_path, target_kuerzel)
    elapsed = time.time() - t0
    print(f"  Parsing completed in {elapsed:.0f}s")

    if dry_run:
        print(f"\n  DRY RUN — no database writes")
        for key, meta in indicators.items():
            kuerzel = meta["kuerzel"]
            records = raw_data.get(kuerzel, [])
            if records:
                kreise = set(r["ags"] for r in records)
                years = sorted(set(r["year"] for r in records))
                print(f"    {key}: {len(records)} obs, "
                      f"{len(kreise)} Kreise, {min(years)}-{max(years)}")
            else:
                print(f"    {key}: 0 observations")
        return

    # Register data source
    db = _get_db()
    with db["get_connection"]() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO dri.data_sources (source_key, name, url, license, description)
            VALUES ('inkar', 'INKAR (BBSR)',
                    'https://www.inkar.de',
                    'Datenlizenz Deutschland - Namensnennung - Version 2.0',
                    'BBSR regional indicators at Kreis/Gemeinde level')
            ON CONFLICT (source_key) DO NOTHING
        """)
        conn.commit()
        cur.close()

    # Ingest each indicator
    grand_total = 0
    BATCH_SIZE = 1000

    for key, meta in indicators.items():
        kuerzel = meta["kuerzel"]
        records = raw_data.get(kuerzel, [])

        print(f"\n  ── {key} ({kuerzel}) ──")
        if not records:
            print(f"    ⚠ No Kreise data found")
            continue

        kreise = set(r["ags"] for r in records)
        years = sorted(set(r["year"] for r in records))
        print(f"    {len(records)} records: {len(kreise)} Kreise × "
              f"{len(years)} years ({min(years)}–{max(years)})")

        log_id = db["log_ingestion"]("inkar", key)
        indicator_id = db["get_or_create_indicator"](key, meta)

        # Phase 1: resolve all regions (with progress)
        region_cache = {}
        with db["get_connection"]() as conn:
            unique_kreise = {r["ags"]: r["name"] for r in records}
            for i, (ags, name) in enumerate(unique_kreise.items()):
                region_cache[ags] = ensure_kreis_region(ags, name, conn)
            print(f"    {len(region_cache)} regions resolved")

        # Phase 2: build rows
        upsert_rows = []
        for record in records:
            region_id = region_cache.get(record["ags"])
            if region_id is None:
                continue
            upsert_rows.append({
                "indicator_id": indicator_id,
                "region_id": region_id,
                "observed_date": date(record["year"], 1, 1),
                "period_type": "annual",
                "value": record["value"],
            })

        # Deduplicate: keep last occurrence per (indicator, region, date)
        seen = {}
        for row in upsert_rows:
            dedup_key = (row["indicator_id"], row["region_id"],
                         row["observed_date"], row["period_type"])
            seen[dedup_key] = row
        deduped = list(seen.values())

        # Phase 3: batch upsert with progress
        count = 0
        for i in range(0, len(deduped), BATCH_SIZE):
            batch = deduped[i:i + BATCH_SIZE]
            count += db["upsert_observations"](batch)
            print(f"\r    Upserting: {min(i + BATCH_SIZE, len(deduped))}"
                  f"/{len(deduped)}", end="", flush=True)
        print()

        db["complete_ingestion"](log_id, "success", rows_inserted=count)
        print(f"    ✓ {count} observations upserted")
        grand_total += count

    print(f"\n  Total: {grand_total} INKAR observations ingested")


# ─── Legacy API client (deprecated) ──────────────────────────────────

class InkarClient:
    """DEPRECATED: old INKAR JSON API (returning 404 since ~2024)."""

    def __init__(self):
        self.base = "https://www.inkar.de"
        self.session = requests.Session()
        self.session.verify = False

    def get_geographies(self):
        resp = self.session.get(
            f"{self.base}/WS/Rest/Gebiete/GetGebietstypen", timeout=30)
        resp.raise_for_status()
        return resp.json()

    def get_themes(self, geography="KRE"):
        resp = self.session.get(
            f"{self.base}/WS/Rest/Indikatoren/GetBereiche",
            params={"gebietstyp": geography}, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def get_variables(self, theme, geography="KRE"):
        resp = self.session.get(
            f"{self.base}/WS/Rest/Indikatoren/GetIndikatorenliste",
            params={"gebietstyp": geography, "bereich": theme}, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def get_data(self, variable, geography="KRE", years=None, regions=None):
        resp = self.session.get(
            f"{self.base}/WS/Rest/Indikatoren/GetIndikator",
            params={"indikator": variable, "gebietstyp": geography},
            timeout=60)
        resp.raise_for_status()
        data = resp.json()
        if years and isinstance(data, list):
            data = [d for d in data if int(d.get("Zeit", 0)) in years]
        return data

    def get_metadata(self, variable):
        resp = self.session.get(
            f"{self.base}/WS/Rest/Indikatoren/GetIndikatorinfo",
            params={"indikator": variable}, timeout=30)
        resp.raise_for_status()
        return resp.json()


# ─── CLI ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="INKAR data ingestion — bulk ZIP edition"
    )
    parser.add_argument("--explore", action="store_true",
                        help="List all Kreise-level indicators in the ZIP")
    parser.add_argument("--zip", type=Path, default=None,
                        help="Path to pre-downloaded INKAR ZIP")
    parser.add_argument("--edition", default=DEFAULT_EDITION,
                        choices=list(INKAR_DOWNLOADS.keys()),
                        help="INKAR edition year (default: 2025)")
    parser.add_argument("--indicator", type=str, default=None,
                        help="Ingest only this indicator key")
    parser.add_argument("--dry-run", action="store_true",
                        help="Parse and count, but don't write to database")
    parser.add_argument("--force-download", action="store_true",
                        help="Re-download even if cached")

    args = parser.parse_args()

    # Resolve ZIP path
    if args.zip:
        zip_path = args.zip
    else:
        zip_path = download_inkar_zip(args.edition, force=args.force_download)

    if args.explore:
        explore_kreise_indicators(zip_path)
    else:
        ingest_inkar(zip_path=zip_path, edition=args.edition,
                     only_indicator=args.indicator, dry_run=args.dry_run)
