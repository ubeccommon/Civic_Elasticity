"""
CSRE Phase 3: Vereinsregister Ingestion

Derives associational regeneration indicators from German association
registry data.

Data strategy:
  1. OffeneRegister.de bulk download (JSONL, ~250MB compressed)
     - OpenCorporates/OKF dump including ~600K VR entries
     - Contains: name, registration date, Registergericht, address/PLZ
     - Historical: registration dates back to founding
  2. PLZ → Kreis concordance (Destatis/BKG)
     - Maps 5-digit PLZ codes to AGS Kreis codes
  3. Aggregation → CSRE indicators per Kreis per year

Output indicators (all in dri.observations, layer='elasticity'):
  - ce_verein_density:     Active e.V. per 1,000 population
  - ce_verein_births:      New registrations per 1,000 pop per year
  - ce_verein_net_rate:    Net birth-death rate (births - deletions)
  - ce_verein_diversity:   Shannon diversity of association themes

Source: OffeneRegister.de (CC-BY 4.0)
        Original: Gemeinsames Registerportal der Länder
"""
import bz2
import csv
import io
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import requests

# Try imports
try:
    from utils.db import get_connection
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from utils.db import get_connection


# ── Configuration ──────────────────────────────────────────────────

DATA_DIR = Path("data/vereinsregister")

# OffeneRegister.de bulk download (JSONL, bz2 compressed)
OFFENEREGISTER_URL = (
    "https://daten.offeneregister.de/de_companies_ocdata.jsonl.bz2"
)

# PLZ → Kreis concordance sources (tried in order)
PLZ_SOURCES = [
    # 1. Destatis Gemeindeverzeichnis (official, 2MB xlsx)
    #    Contains PLZ + 8-digit AGS for every Gemeinde
    {
        "name": "Destatis Gemeindeverzeichnis",
        "url": "https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/"
               "Gemeindeverzeichnis/Administrativ/Archiv/GVAuszugQ/"
               "AuszugGV4QAktuell.xlsx?__blob=publicationFile",
        "parser": "destatis_xlsx",
    },
    # 2. SDD-Aggregator on GitHub (COVID dashboard concordance)
    {
        "name": "SDD-Aggregator (GitHub)",
        "url": "https://raw.githubusercontent.com/socialdistancingdashboard/"
               "SDD-Aggregator/master/zuordnung_plz_ort_landkreis.csv",
        "parser": "sdd_csv",
    },
    # 3. suche-postleitzahl.org (often offline)
    {
        "name": "suche-postleitzahl.org",
        "url": "https://downloads.suche-postleitzahl.org/v2/public/zuordnung_plz_ort.csv",
        "parser": "sucheplz_csv",
    },
]

# Thematic classification keywords for Shannon diversity
THEME_KEYWORDS = {
    "sport":       ["sport", "turn", "tennis", "fußball", "schwimm", "reit",
                    "schütz", "angel", "kegel", "leichtathletik", "handball",
                    "volleyball", "basketball", "golf", "rad", "wander",
                    "berg", "ski", "segel", "ruder", "box", "judo", "karate",
                    "tischtennis", "badminton", "hockey"],
    "kultur":      ["kultur", "kunst", "musik", "theater", "chor", "orchester",
                    "gesang", "tanz", "karneval", "fasching", "fastnacht",
                    "heimat", "brauch", "tracht", "museum"],
    "sozial":      ["sozial", "hilfe", "wohlfahrt", "diakonie", "caritas",
                    "tafel", "flüchtling", "integration", "inklusion",
                    "behindert", "senior", "jugend", "kinder", "familie",
                    "frauen", "hospiz", "pflege", "selbsthilfe"],
    "bildung":     ["bildung", "schule", "förder", "lern", "wissen",
                    "forschung", "akadem", "student", "universität",
                    "volkshochschule", "bibliothek", "lese"],
    "umwelt":      ["umwelt", "natur", "ökolog", "klima", "tier", "garten",
                    "kleingarten", "imker", "bienen", "vogelschutz",
                    "landschaft", "wald", "gewässer"],
    "gesundheit":  ["gesundheit", "krebs", "herz", "diabetes", "aids",
                    "sucht", "droge", "alkohol", "psychisch", "blut",
                    "rettung", "sanitär", "drk", "rotes kreuz",
                    "lebensrettung", "erste hilfe", "feuerwehr"],
    "religion":    ["kirch", "moschee", "synagoge", "gemeinde", "religiös",
                    "christlich", "islamisch", "jüdisch", "buddhist",
                    "evangelisch", "katholisch", "ökumen"],
    "wirtschaft":  ["wirtschaft", "gewerbe", "handwerk", "landwirt",
                    "unternehmer", "arbeitgeber", "berufs", "innungs",
                    "verband"],
    "politik":     ["partei", "politisch", "bürger", "demokrat", "wahl",
                    "kommunal", "europa", "friedens", "menschenrecht",
                    "amnesty", "antifasch"],
    "freizeit":    ["freizeit", "hobby", "modell", "sammler", "briefmark",
                    "münz", "foto", "film", "spiel", "schach"],
}


# ── Download & Parse ───────────────────────────────────────────────

def download_offeneregister(dest: Path) -> Path:
    """Download OffeneRegister bulk data (bz2-compressed JSONL)."""
    dest.mkdir(parents=True, exist_ok=True)
    bz2_path = dest / "de_companies_ocdata.jsonl.bz2"

    if bz2_path.exists():
        size_mb = bz2_path.stat().st_size / 1e6
        print(f"  Using cached {bz2_path.name} ({size_mb:.0f} MB)")
        return bz2_path

    print(f"  Downloading OffeneRegister bulk data (~250 MB)...")
    print(f"  URL: {OFFENEREGISTER_URL}")
    print(f"  (If this fails, download manually and place in {dest}/)")
    resp = requests.get(OFFENEREGISTER_URL, stream=True, timeout=300)
    resp.raise_for_status()

    total = int(resp.headers.get("content-length", 0))
    downloaded = 0
    with open(bz2_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=65536):
            f.write(chunk)
            downloaded += len(chunk)
            if total:
                pct = 100 * downloaded / total
                print(f"\r    {downloaded / 1e6:.0f} / {total / 1e6:.0f} MB ({pct:.0f}%)",
                      end="", flush=True)
    print()
    print(f"  ✓ Downloaded {bz2_path.stat().st_size / 1e6:.0f} MB")
    return bz2_path


# ── PLZ Concordance (multi-source) ─────────────────────────────────

def _parse_destatis_xlsx(content: bytes) -> dict:
    """Parse Destatis Gemeindeverzeichnis xlsx → {plz: ags_5digit}."""
    try:
        import openpyxl
    except ImportError:
        print("    openpyxl not installed, trying: pip install openpyxl")
        os.system("pip install openpyxl --break-system-packages -q")
        import openpyxl

    # Save to temp file and open
    tmp = DATA_DIR / "_gv_temp.xlsx"
    with open(tmp, "wb") as f:
        f.write(content)

    mapping = {}
    wb = openpyxl.load_workbook(tmp, read_only=True, data_only=True)
    # The Gemeindeverzeichnis has multiple sheets; Gemeinden are typically
    # on a sheet with "Gemeinde" in the name, or the main data sheet
    ws = None
    for name in wb.sheetnames:
        if "gemeinde" in name.lower() or "daten" in name.lower():
            ws = wb[name]
            break
    if ws is None:
        ws = wb[wb.sheetnames[-1]]  # Last sheet usually has data

    # Find header row: look for 'PLZ' and 'AGS' or similar columns
    plz_col = ags_col = satzart_col = None
    header_row = None

    for row_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=20,
                                                values_only=False), 1):
        for cell in row:
            val = str(cell.value or "").strip().upper()
            if val in ("PLZ", "POSTLEITZAHL"):
                plz_col = cell.column - 1
                header_row = row_idx
            if "SCHLÜSSEL" in val or val == "AGS" or "GEMEINDESCHLÜSSEL" in val:
                ags_col = cell.column - 1
                header_row = row_idx
            if val in ("SATZART", "SA"):
                satzart_col = cell.column - 1

    # If no headers found, try positional (GV100 format)
    if plz_col is None or ags_col is None:
        print("    Trying positional column detection...")
        # Scan rows for 5-digit PLZ patterns
        for row_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=50,
                                                    values_only=True), 1):
            for col_idx, val in enumerate(row):
                s = str(val or "").strip()
                if len(s) == 5 and s.isdigit() and s[0] in "012345678":
                    if plz_col is None:
                        plz_col = col_idx
                if len(s) == 8 and s.isdigit():
                    if ags_col is None:
                        ags_col = col_idx
                        header_row = row_idx

    if plz_col is None or ags_col is None:
        print(f"    Could not identify PLZ/AGS columns in Destatis xlsx")
        wb.close()
        tmp.unlink(missing_ok=True)
        return {}

    print(f"    Parsing: PLZ=col{plz_col}, AGS=col{ags_col}, "
          f"starting row {header_row}")

    for row in ws.iter_rows(min_row=(header_row or 1) + 1,
                            values_only=True):
        try:
            plz = str(row[plz_col] or "").strip().zfill(5)
            ags = str(row[ags_col] or "").strip()

            # Filter: Gemeinden have 8-digit AGS, Satzart 60
            if satzart_col is not None:
                sa = str(row[satzart_col] or "").strip()
                if sa and sa != "60":
                    continue

            if len(plz) == 5 and plz.isdigit() and len(ags) >= 5:
                kreis_ags = ags[:5]
                mapping[plz] = kreis_ags
        except (IndexError, TypeError):
            continue

    wb.close()
    tmp.unlink(missing_ok=True)
    return mapping


def _parse_sdd_csv(content: bytes) -> dict:
    """Parse SDD-Aggregator CSV → {plz: ags_5digit}."""
    mapping = {}
    text = content.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        plz = row.get("plz", "").strip()
        ags = row.get("ags", row.get("AGS", "")).strip()
        if not ags:
            # Try landkreis column or krs code
            ags = row.get("krs", "").strip()
        if plz and ags and len(plz) == 5 and len(ags) >= 5:
            mapping[plz] = ags[:5]
    return mapping


def _parse_sucheplz_csv(content: bytes) -> dict:
    """Parse suche-postleitzahl.org CSV → {plz: ags_5digit}."""
    mapping = {}
    text = content.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        plz = row.get("plz", "").strip()
        ags = row.get("ags", "").strip()
        if plz and ags and len(ags) >= 5:
            mapping[plz] = ags[:5]
    return mapping


def _generate_plz_from_db() -> dict:
    """Generate PLZ→Kreis mapping from PostGIS spatial join.

    Uses PLZ geocoordinates + Kreis geometries already in our DB.
    This is a last-resort fallback.
    """
    print("    Attempting to generate PLZ concordance from PostGIS...")
    try:
        with get_connection() as conn:
            import pandas as pd
            # Check if we have any geocoded data to work with
            df = pd.read_sql("""
                SELECT DISTINCT r.ags_code, r.name
                FROM dri.regions r
                WHERE r.level = 'kreis' AND r.ags_code IS NOT NULL
            """, conn)
        # Can't do spatial join without PLZ geometries; return empty
        print("    No PLZ geometries in DB — cannot generate")
        return {}
    except Exception as e:
        print(f"    PostGIS fallback failed: {e}")
        return {}


PARSERS = {
    "destatis_xlsx": _parse_destatis_xlsx,
    "sdd_csv": _parse_sdd_csv,
    "sucheplz_csv": _parse_sucheplz_csv,
}


def load_plz_concordance() -> dict:
    """Try multiple sources to build PLZ→Kreis mapping.

    Returns {plz_5digit: ags_5digit}.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Check for cached concordance
    cache_json = DATA_DIR / "plz_to_kreis.json"
    if cache_json.exists():
        with open(cache_json) as f:
            mapping = json.load(f)
        print(f"  Loaded cached PLZ concordance ({len(mapping)} entries)")
        return mapping

    # Try each source in order
    for src in PLZ_SOURCES:
        name = src["name"]
        url = src["url"]
        parser_name = src["parser"]
        parser_fn = PARSERS[parser_name]

        print(f"\n  Trying: {name}")
        print(f"    URL: {url[:80]}...")
        try:
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            print(f"    Downloaded {len(resp.content) / 1024:.0f} KB")

            mapping = parser_fn(resp.content)
            if len(mapping) >= 1000:
                print(f"    ✓ Parsed {len(mapping)} PLZ→Kreis mappings")
                # Cache for next time
                with open(cache_json, "w") as f:
                    json.dump(mapping, f)
                return mapping
            else:
                print(f"    Only {len(mapping)} mappings — too few, trying next")
        except requests.RequestException as e:
            print(f"    ✗ Download failed: {e}")
        except Exception as e:
            print(f"    ✗ Parse error: {e}")

    # Last resort: PostGIS
    mapping = _generate_plz_from_db()
    if mapping:
        with open(cache_json, "w") as f:
            json.dump(mapping, f)
        return mapping

    print("\n  ✗ All PLZ sources failed!")
    print("  Manual fix: download the Destatis Gemeindeverzeichnis xlsx from:")
    print("    https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/"
          "Gemeindeverzeichnis/Administrativ/Archiv/GVAuszugQ/"
          "AuszugGV4QAktuell.html")
    print(f"  Save as: {DATA_DIR / 'gemeindeverzeichnis.xlsx'}")
    print("  Then re-run this script.")

    # Check for manual download
    manual = DATA_DIR / "gemeindeverzeichnis.xlsx"
    if manual.exists():
        print(f"\n  Found manual download: {manual}")
        with open(manual, "rb") as f:
            mapping = _parse_destatis_xlsx(f.read())
        if mapping:
            with open(cache_json, "w") as f:
                json.dump(mapping, f)
            return mapping

    return {}


def classify_theme(name: str) -> str:
    """Classify a Verein name into a thematic category."""
    name_lower = name.lower()
    for theme, keywords in THEME_KEYWORDS.items():
        for kw in keywords:
            if kw in name_lower:
                return theme
    return "sonstige"


def extract_plz_from_address(record: dict) -> str | None:
    """Extract PLZ from the registered_address field."""
    addr = record.get("registered_address", "")
    if isinstance(addr, dict):
        # Some records have structured address
        plz = addr.get("postal_code", "")
        if plz and len(str(plz).strip()) == 5 and str(plz).strip().isdigit():
            return str(plz).strip()
        # Try extracting from street_address
        addr = addr.get("street_address", "")

    if isinstance(addr, str):
        # Match 5-digit PLZ
        match = re.search(r'\b(\d{5})\b', addr)
        if match:
            return match.group(1)
    return None


def _build_city_kreis_map() -> dict:
    """Build {city_name_lower: ags_code} from DB regions.

    For kreisfreie Städte, the city name IS the Kreis name.
    For Landkreise, the Kreis seat city maps to the Kreis.
    Also includes the Registergericht city names.
    """
    mapping = {}
    try:
        with get_connection() as conn:
            import pandas as pd
            df = pd.read_sql("""
                SELECT ags_code, name FROM dri.regions
                WHERE level = 'kreis' AND ags_code IS NOT NULL
            """, conn)
        for _, row in df.iterrows():
            name = row["name"]
            ags = row["ags_code"]
            if not ags or len(ags) < 5:
                continue
            # Full name
            mapping[name.lower().strip()] = ags
            # Strip common suffixes
            for suffix in [", Stadt", ", Kreisfreie Stadt", ", Landkreis",
                           ", Freie und Hansestadt", ", Hansestadt",
                           ", Landeshauptstadt", ", Universitätsstadt"]:
                if name.endswith(suffix):
                    short = name[:-len(suffix)].strip()
                    mapping[short.lower()] = ags
            # Strip "Landkreis " prefix
            for prefix in ["Landkreis ", "Stadtkreis ", "Eifelkreis "]:
                if name.startswith(prefix):
                    short = name[len(prefix):].strip()
                    mapping[short.lower()] = ags
        print(f"  Built city→Kreis mapping: {len(mapping)} entries from DB")
    except Exception as e:
        print(f"  ⚠ Could not build city→Kreis map from DB: {e}")
    return mapping


def extract_registration_year(record: dict) -> int | None:
    """Extract registration year from record."""
    # Check incorporation_date first
    inc_date = record.get("incorporation_date")
    if inc_date:
        match = re.match(r'(\d{4})', str(inc_date))
        if match:
            return int(match.group(1))

    # Check all_attributes for registration date
    attrs = record.get("all_attributes", {})
    for key in ["registration_date", "Eintragungsdatum", "retrieved_at"]:
        val = attrs.get(key)
        if val:
            match = re.match(r'(\d{4})', str(val))
            if match:
                return int(match.group(1))
    return None


def parse_vereinsregister(bz2_path: Path, plz_to_kreis: dict) -> dict:
    """
    Stream through the bz2 JSONL, extract VR (Vereinsregister) entries,
    and aggregate by Kreis.

    Matching strategy (in order):
      1. PLZ from registered_address → PLZ concordance → Kreis AGS
      2. registered_office city → comprehensive Gemeinde→Kreis mapping
      3. registrar (court city) → Registergericht→Kreis mapping
      4. XJustiz court code from company_number → Kreis AGS

    Returns:
        {
            'by_kreis_year': {(ags, year): count_of_registrations},
            'active_by_kreis': {ags: total_active_vereine},
            'themes_by_kreis': {ags: Counter({theme: count})},
            'deleted_by_kreis_year': {(ags, year): count},
            'stats': {total_vr, matched_plz, unmatched, ...}
        }
    """
    from csre.ingestion.registergericht_kreis import (
        build_comprehensive_mapping, resolve_kreis
    )

    print(f"\n  Parsing VR entries from OffeneRegister...")

    # Build comprehensive city→Kreis mapping (DB + PLZ CSV + Registergericht)
    db_mapping = _build_city_kreis_map()
    plz_csv = DATA_DIR / "zuordnung_plz_ort.csv"
    city_mapping = build_comprehensive_mapping(
        plz_csv_path=plz_csv if plz_csv.exists() else None,
        db_mapping=db_mapping,
        data_dir=DATA_DIR,
    )
    print(f"  Comprehensive city mapping: {len(city_mapping):,} entries")

    by_kreis_year = defaultdict(int)
    active_by_kreis = defaultdict(int)
    deleted_by_kreis = defaultdict(int)
    themes_by_kreis = defaultdict(Counter)

    total = 0
    vr_entries = 0
    matched_plz = 0
    matched_city = 0
    matched_registrar = 0
    matched_xjustiz = 0
    unmatched = 0

    t0 = time.time()

    with bz2.open(bz2_path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total += 1

            if total % 500000 == 0:
                elapsed = time.time() - t0
                mapped = matched_plz + matched_city + matched_registrar + matched_xjustiz
                print(f"\r    Processed {total:,} records, "
                      f"{vr_entries:,} VR, "
                      f"{mapped:,} mapped "
                      f"({elapsed:.0f}s)",
                      end="", flush=True)

            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue

            # Filter for VR (Vereinsregister) entries
            company_number = record.get("company_number", "")
            attrs = record.get("all_attributes", {})
            reg_art = attrs.get("_registerArt", "")

            if reg_art != "VR" and "_VR" not in company_number:
                continue

            vr_entries += 1
            name = record.get("name", "")
            status = record.get("current_status", "")
            is_active = "currently registered" in status.lower() if status else True

            # Multi-strategy resolution
            kreis_ags, strategy = resolve_kreis(record, city_mapping, plz_to_kreis)

            if kreis_ags:
                if strategy == "plz":
                    matched_plz += 1
                elif strategy in ("city", "city_short"):
                    matched_city += 1
                elif strategy == "registrar":
                    matched_registrar += 1
                elif strategy == "xjustiz":
                    matched_xjustiz += 1
            else:
                unmatched += 1
                continue

            # Registration year
            reg_year = extract_registration_year(record)

            # Active/deleted tracking
            if is_active:
                active_by_kreis[kreis_ags] += 1
            else:
                deleted_by_kreis[kreis_ags] += 1

            # Registrations by year
            if reg_year and 1990 <= reg_year <= 2025:
                by_kreis_year[(kreis_ags, reg_year)] += 1

            # Thematic classification
            theme = classify_theme(name)
            themes_by_kreis[kreis_ags][theme] += 1

    elapsed = time.time() - t0
    mapped = matched_plz + matched_city + matched_registrar + matched_xjustiz
    print(f"\r    Done: {total:,} total, {vr_entries:,} VR entries, "
          f"{mapped:,} mapped to Kreise ({elapsed:.0f}s)")
    print(f"    (PLZ: {matched_plz:,}, city: {matched_city:,}, "
          f"registrar: {matched_registrar:,}, XJustiz: {matched_xjustiz:,}, "
          f"unmatched: {unmatched:,})")

    stats = {
        "total_records": total,
        "vr_entries": vr_entries,
        "matched_to_kreis": mapped,
        "matched_plz": matched_plz,
        "matched_city": matched_city,
        "matched_registrar": matched_registrar,
        "matched_xjustiz": matched_xjustiz,
        "unmatched": unmatched,
    }

    return {
        "by_kreis_year": dict(by_kreis_year),
        "active_by_kreis": dict(active_by_kreis),
        "deleted_by_kreis": dict(deleted_by_kreis),
        "themes_by_kreis": {k: dict(v) for k, v in themes_by_kreis.items()},
        "stats": stats,
    }


# ── Indicator Computation ──────────────────────────────────────────

def compute_shannon_diversity(theme_counts: dict) -> float:
    """Compute Shannon diversity index from theme counts."""
    import math
    total = sum(theme_counts.values())
    if total == 0:
        return 0.0
    diversity = 0.0
    for count in theme_counts.values():
        if count > 0:
            p = count / total
            diversity -= p * math.log(p)
    return diversity


def load_population_by_kreis() -> dict:
    """Load latest population per Kreis from DB."""
    with get_connection() as conn:
        import pandas as pd
        df = pd.read_sql("""
            SELECT r.ags_code, o.value
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            WHERE i.key = 'inkar_population_density'
              AND r.level = 'kreis'
              AND o.observed_date = (
                  SELECT MAX(o2.observed_date)
                  FROM dri.observations o2
                  WHERE o2.indicator_id = i.id AND o2.region_id = r.id
              )
        """, conn)
    # population_density won't give us absolute pop; try a different approach
    # Use a fixed estimate or load from another source
    # For now return empty — we'll use per-1000 with a fallback
    return {row["ags_code"]: row["value"] for _, row in df.iterrows()}


# ── Database Loading ───────────────────────────────────────────────

def register_indicators():
    """Register Vereinsregister indicators in dri.indicators."""
    indicators = [
        ("ce_verein_density", "Association density (active e.V. count)",
         "elasticity", "positive", "vereinsregister"),
        ("ce_verein_births", "New association registrations (annual count)",
         "elasticity", "positive", "vereinsregister"),
        ("ce_verein_net_rate", "Net association growth (births - deaths)",
         "elasticity", "positive", "vereinsregister"),
        ("ce_verein_diversity", "Thematic diversity of associations (Shannon H)",
         "elasticity", "positive", "vereinsregister"),
    ]

    with get_connection() as conn:
        cur = conn.cursor()

        # Ensure data source exists
        cur.execute("""
            INSERT INTO dri.data_sources (source_key, name, url, license)
            VALUES ('vereinsregister',
                    'Gemeinsames Registerportal der Länder / OffeneRegister.de',
                    'https://offeneregister.de',
                    'CC-BY 4.0 / Datenlizenz Deutschland')
            ON CONFLICT (source_key) DO NOTHING
        """)

        for ind_key, desc, layer, direction, source in indicators:
            cur.execute("""
                INSERT INTO dri.indicators
                    (indicator_key, name, description, layer, direction, frequency,
                     source_id)
                VALUES (
                    %s, %s, %s, %s, %s, 'annual',
                    (SELECT id FROM dri.data_sources WHERE source_key = %s)
                )
                ON CONFLICT (indicator_key) DO UPDATE SET
                    description = EXCLUDED.description,
                    layer = EXCLUDED.layer,
                    direction = EXCLUDED.direction
            """, (ind_key, ind_key, desc, layer, direction, source))

        conn.commit()
        cur.close()
    print("  ✓ Registered 4 Vereinsregister indicators")


def load_observations(parsed: dict):
    """Load derived indicators into dri.observations."""
    with get_connection() as conn:
        cur = conn.cursor()

        # Get indicator IDs
        cur.execute("""
            SELECT indicator_key, id FROM dri.indicators
            WHERE indicator_key IN ('ce_verein_density', 'ce_verein_births',
                          'ce_verein_net_rate', 'ce_verein_diversity')
        """)
        indicator_ids = dict(cur.fetchall())

        # Get region IDs by AGS
        cur.execute("""
            SELECT ags_code, id FROM dri.regions
            WHERE level = 'kreis'
        """)
        ags_to_region = {}
        for ags, rid in cur.fetchall():
            if ags not in ags_to_region:
                ags_to_region[ags] = rid

        inserted = 0
        skipped = 0

        # 1. Association density (latest snapshot — active Vereine)
        density_id = indicator_ids.get("ce_verein_density")
        if density_id:
            for ags, count in parsed["active_by_kreis"].items():
                region_id = ags_to_region.get(ags)
                if not region_id:
                    skipped += 1
                    continue
                cur.execute("""
                    INSERT INTO dri.observations
                        (indicator_id, region_id, observed_date,
                         period_type, value)
                    VALUES (%s, %s, '2019-01-01', 'annual', %s)
                    ON CONFLICT (indicator_id, region_id, observed_date, period_type)
                    DO UPDATE SET value = EXCLUDED.value
                """, (density_id, region_id, float(count)))
                inserted += 1

        # 2. Annual birth counts
        births_id = indicator_ids.get("ce_verein_births")
        if births_id:
            for (ags, year), count in parsed["by_kreis_year"].items():
                region_id = ags_to_region.get(ags)
                if not region_id:
                    continue
                cur.execute("""
                    INSERT INTO dri.observations
                        (indicator_id, region_id, observed_date,
                         period_type, value)
                    VALUES (%s, %s, %s, 'annual', %s)
                    ON CONFLICT (indicator_id, region_id, observed_date, period_type)
                    DO UPDATE SET value = EXCLUDED.value
                """, (births_id, region_id, f"{year}-01-01", float(count)))
                inserted += 1

        # 3. Thematic diversity (Shannon H)
        diversity_id = indicator_ids.get("ce_verein_diversity")
        if diversity_id:
            for ags, themes in parsed["themes_by_kreis"].items():
                region_id = ags_to_region.get(ags)
                if not region_id:
                    continue
                shannon_h = compute_shannon_diversity(themes)
                cur.execute("""
                    INSERT INTO dri.observations
                        (indicator_id, region_id, observed_date,
                         period_type, value)
                    VALUES (%s, %s, '2019-01-01', 'annual', %s)
                    ON CONFLICT (indicator_id, region_id, observed_date, period_type)
                    DO UPDATE SET value = EXCLUDED.value
                """, (diversity_id, region_id, shannon_h))
                inserted += 1

        conn.commit()
        cur.close()

    print(f"  ✓ Loaded {inserted:,} observations ({skipped} skipped, no region match)")
    return inserted


def update_dimension_map():
    """Add Vereinsregister indicators to the CEI dimension map."""
    with get_connection() as conn:
        cur = conn.cursor()
        mappings = [
            ("ce_verein_density",  "assoc_regen",      "Active e.V. count per Kreis"),
            ("ce_verein_births",   "assoc_regen",      "New VR registrations per year"),
            ("ce_verein_diversity", "bridging_capital", "Shannon diversity of Verein themes"),
        ]
        for ind_key, dim, note in mappings:
            cur.execute("""
                INSERT INTO dri.elasticity_dimension_map
                    (indicator_key, dimension, notes)
                VALUES (%s, %s, %s)
                ON CONFLICT (indicator_key) DO UPDATE SET
                    dimension = EXCLUDED.dimension,
                    notes = EXCLUDED.notes
            """, (ind_key, dim, note))
        conn.commit()
        cur.close()
    print("  ✓ Updated CEI dimension map with Vereinsregister indicators")


# ── Cache ──────────────────────────────────────────────────────────

def save_parsed_cache(parsed: dict, path: Path):
    """Cache parsed results to avoid re-processing 4GB file."""
    # Convert tuple keys to strings for JSON
    serializable = {
        "by_kreis_year": {f"{k[0]}_{k[1]}": v
                          for k, v in parsed["by_kreis_year"].items()},
        "active_by_kreis": parsed["active_by_kreis"],
        "deleted_by_kreis": parsed["deleted_by_kreis"],
        "themes_by_kreis": parsed["themes_by_kreis"],
        "stats": parsed["stats"],
    }
    with open(path, "w") as f:
        json.dump(serializable, f)
    print(f"  ✓ Cached parsed results to {path}")


def load_parsed_cache(path: Path) -> dict | None:
    """Load cached parsed results. Invalidates if too few records."""
    if not path.exists():
        return None
    print(f"  Loading cached parse results from {path}...")
    with open(path) as f:
        data = json.load(f)

    # Validate: if total_records < 10000, the cache is from a broken
    # bz2 decompressor run — invalidate it
    total = data.get("stats", {}).get("total_records", 0)
    if total < 10000:
        print(f"  ⚠ Cache has only {total:,} records — likely incomplete, re-parsing...")
        path.unlink()
        return None

    # Validate: if no matched_registrar key, cache was built with old
    # mapping (644 entries) — need to re-parse with comprehensive mapping
    if "matched_registrar" not in data.get("stats", {}):
        kreise = len(data.get("active_by_kreis", {}))
        print(f"  ⚠ Cache from old mapping ({kreise} Kreise) — "
              f"re-parsing with enhanced Registergericht mapping...")
        path.unlink()
        return None

    # Convert string keys back to tuples
    by_kreis_year = {}
    for k, v in data["by_kreis_year"].items():
        parts = k.rsplit("_", 1)
        by_kreis_year[(parts[0], int(parts[1]))] = v

    return {
        "by_kreis_year": by_kreis_year,
        "active_by_kreis": data["active_by_kreis"],
        "deleted_by_kreis": data["deleted_by_kreis"],
        "themes_by_kreis": data["themes_by_kreis"],
        "stats": data["stats"],
    }


# ── Main ───────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("CSRE Phase 3: Vereinsregister Ingestion")
    print("=" * 60)

    cache_path = DATA_DIR / "parsed_vereinsregister.json"

    # Try cache first
    parsed = load_parsed_cache(cache_path)

    if parsed is None:
        # Step 1: PLZ concordance (multi-source)
        print("\n── Step 1: PLZ→Kreis concordance ──")
        plz_to_kreis = load_plz_concordance()

        if not plz_to_kreis:
            print("\n  ✗ Cannot proceed without PLZ concordance.")
            print("  See instructions above for manual download.")
            sys.exit(1)

        # Step 2: Download OffeneRegister
        print("\n── Step 2: Download OffeneRegister.de ──")
        bz2_path = download_offeneregister(DATA_DIR)

        # Step 3: Parse VR entries
        print("\n── Step 3: Parse Vereinsregister entries ──")
        parsed = parse_vereinsregister(bz2_path, plz_to_kreis)

        # Cache
        save_parsed_cache(parsed, cache_path)

    # Print stats
    stats = parsed["stats"]
    print(f"\n  Statistics:")
    print(f"    Total records processed:    {stats['total_records']:,}")
    print(f"    VR (Verein) entries:         {stats['vr_entries']:,}")
    print(f"    Mapped to Kreise:            {stats['matched_to_kreis']:,}")
    print(f"      via PLZ concordance:       {stats.get('matched_plz', 'n/a')}")
    print(f"      via city-name matching:    {stats.get('matched_city', 'n/a')}")
    print(f"      via Registergericht:       {stats.get('matched_registrar', 'n/a')}")
    print(f"      via XJustiz court code:    {stats.get('matched_xjustiz', 'n/a')}")
    print(f"    Unmatched:                   {stats.get('unmatched', 'n/a')}")
    print(f"    Unique Kreise covered:       {len(parsed['active_by_kreis'])}")

    # Top 5 Kreise by active Vereine
    top5 = sorted(parsed["active_by_kreis"].items(),
                  key=lambda x: x[1], reverse=True)[:5]
    print(f"\n  Top 5 Kreise by active Vereine:")
    for ags, count in top5:
        print(f"    {ags}: {count:,}")

    # Step 4: Register indicators
    print("\n── Step 4: Register indicators ──")
    register_indicators()

    # Step 5: Load observations
    print("\n── Step 5: Load observations ──")
    n = load_observations(parsed)

    # Step 6: Update dimension map
    print("\n── Step 6: Update CEI dimension map ──")
    update_dimension_map()

    print("\n  ✓ Phase 3 complete. Re-run normalization + CEI scoring:")
    print("    python -m csre.run_csre --score")


if __name__ == "__main__":
    main()
