"""
Ingestion client for Regionalstatistik GENESIS REST API.
Fetches Kreis-level statistics from the regional database.

Same API protocol as Destatis GENESIS but at:
    https://www.regionalstatistik.de/genesisWS/rest/2020

Requires separate registration at: https://www.regionalstatistik.de
Set REGIO_USERNAME and REGIO_PASSWORD in .env

Key tables for democratic resilience:
    AI0506   - Unemployment rate by Kreise
    12411    - Population by Kreise (various tables)
    12612    - Population density
    73111    - GDP per capita by Kreise
    21311    - Students in higher education
    AI-S-01  - SGB II benefit recipients
"""
import requests
import zipfile
import io
import re
import pandas as pd
import time
from datetime import date
from config.settings import INDICATOR_REGISTRY
from utils.db import (
    get_or_create_indicator, get_region_id, get_connection,
    upsert_observations, log_ingestion, complete_ingestion
)
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

REGIO_BASE_URL = "https://www.regionalstatistik.de/genesisWS/rest/2020"
REGIO_USERNAME = os.getenv("REGIO_USERNAME", "")
REGIO_PASSWORD = os.getenv("REGIO_PASSWORD", "")

# ─── Kreis-level indicator definitions ────────────────────────────────────────
KREIS_INDICATORS = {
    "kreis_unemployment_rate": {
        "regio_table": "AI0506",
        "layer": "deep",
        "source": "regionalstatistik",
        "description": "Unemployment rate by Kreis",
        "unit": "percent",
        "direction": "negative",
        "frequency": "annual",
        "value_column": None,  # auto-detect numeric
        "ags_length": 5,
    },
    "kreis_gdp_per_capita": {
        "regio_table": "AI0901",
        "layer": "deep",
        "source": "regionalstatistik",
        "description": "GDP per capita by Kreis",
        "unit": "euro",
        "direction": "positive",
        "frequency": "annual",
        "value_column": None,
        "ags_length": 5,
    },
    "kreis_population": {
        "regio_table": "AI0102",
        "layer": "deep",
        "source": "regionalstatistik",
        "description": "Population by Kreis",
        "unit": "persons",
        "direction": "neutral",
        "frequency": "annual",
        "value_column": None,
        "ags_length": 5,
    },
    "kreis_sgb2_recipients": {
        "regio_table": "AI-S-01",
        "layer": "deep",
        "source": "regionalstatistik",
        "description": "SGB II welfare recipients per 100 inhabitants",
        "unit": "per_100",
        "direction": "negative",
        "frequency": "annual",
        "value_column": None,
        "ags_length": 5,
    },
}


class RegioClient:
    """Client for the Regionalstatistik GENESIS REST API."""

    def __init__(self):
        self.base_url = REGIO_BASE_URL
        self.username = REGIO_USERNAME
        self.password = REGIO_PASSWORD
        self.session = requests.Session()

    def _auth_headers(self) -> dict:
        return {
            "Content-Type": "application/x-www-form-urlencoded",
            "username": self.username,
            "password": self.password,
        }

    def _post(self, endpoint: str, **params) -> requests.Response:
        params.setdefault("language", "de")
        return self.session.post(
            f"{self.base_url}/{endpoint}",
            headers=self._auth_headers(),
            data=params,
            timeout=120,
        )

    def check_login(self) -> bool:
        """Verify API credentials."""
        try:
            resp = self.session.post(
                f"{self.base_url}/helloworld/logincheck",
                data={
                    "username": self.username,
                    "password": self.password,
                    "language": "de",
                },
                timeout=30,
            )
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    status = data.get("Status", "")
                    print(f"  Regionalstatistik: {status[:80]}")
                    return "erfolgreich" in status.lower() or "successfully" in status.lower()
                except:
                    pass
        except Exception as e:
            print(f"  Regionalstatistik login error: {e}")
        return False

    def fetch_table(self, table_name: str, startyear: str = "2000",
                    endyear: str = "2024", regionalschluessel: str = "") -> pd.DataFrame | None:
        """
        Fetch a table from Regionalstatistik.
        Returns DataFrame parsed from the ZIP→CSV response.
        """
        print(f"    Fetching table {table_name}...")

        resp = self._post(
            "data/tablefile",
            name=table_name,
            startyear=startyear,
            endyear=endyear,
            regionalschluessel=regionalschluessel,
            format="ffcsv",
            compress="true",
        )

        if resp.status_code != 200:
            print(f"    ✗ HTTP {resp.status_code}")
            return None

        content_type = resp.headers.get("Content-Type", "")

        # If response is JSON, it's an error
        if "json" in content_type or resp.content[:1] == b"{":
            try:
                data = resp.json()
                msg = data.get("Status", data.get("Content", str(data)))
                print(f"    ✗ API error: {str(msg)[:120]}")
            except:
                print(f"    ✗ Unexpected response: {resp.text[:200]}")
            return None

        # Extract CSV from ZIP
        try:
            z = zipfile.ZipFile(io.BytesIO(resp.content))
            csv_name = z.namelist()[0]
            csv_bytes = z.read(csv_name)
            csv_text = csv_bytes.decode("utf-8", errors="replace")
        except zipfile.BadZipFile:
            # Maybe it's raw CSV
            csv_text = resp.content.decode("utf-8", errors="replace")

        if not csv_text.strip():
            print(f"    ✗ Empty CSV response")
            return None

        # Parse flat CSV (semicolon-separated, German format)
        try:
            df = pd.read_csv(
                io.StringIO(csv_text),
                sep=";",
                dtype=str,
                on_bad_lines="skip",
            )
            print(f"    ✓ {len(df)} rows, columns: {list(df.columns[:8])}")
            return df
        except Exception as e:
            print(f"    ✗ CSV parse error: {e}")
            return None


def extract_kreis_observations(df: pd.DataFrame, indicator_meta: dict) -> list[dict]:
    """
    Parse Regionalstatistik flat CSV into observation dicts.
    
    The flat CSV format has columns like:
    - time / Zeit: year or date
    - Various attribute columns with region codes
    - value: numeric value
    
    We need to identify which column has the 5-digit AGS code and which has values.
    """
    if df is None or df.empty:
        return []

    rows = []
    cols = list(df.columns)
    cols_lower = [c.lower() for c in cols]

    # ── Find time column ──────────────────────────────────────────────
    time_col = None
    for candidate in ["time", "zeit", "Jahr", "Stichtag"]:
        matches = [c for c in cols if candidate.lower() in c.lower()]
        if matches:
            time_col = matches[0]
            break

    if time_col is None:
        # Look for a column with year-like values
        for c in cols:
            sample = df[c].dropna().head(5).tolist()
            if any(re.match(r"^(19|20)\d{2}", str(s)) for s in sample):
                time_col = c
                break

    if time_col is None:
        print(f"      ✗ Cannot find time column in: {cols}")
        return []

    # ── Find AGS code column ──────────────────────────────────────────
    ags_col = None
    ags_length = indicator_meta.get("ags_length", 5)

    for c in cols:
        sample = df[c].dropna().head(20).tolist()
        ags_matches = [s for s in sample if re.match(r"^\d{5}$", str(s).strip())]
        if len(ags_matches) >= 3:
            ags_col = c
            break

    # Also check for columns named with "schluessel" or "code"
    if ags_col is None:
        for candidate in ["1_Auspraegung_Code", "Kreisschluessel", "id",
                          "1_variable_attribute_code", "Regionalschluessel"]:
            matches = [c for c in cols if candidate.lower() in c.lower()]
            if matches:
                ags_col = matches[0]
                break

    # ── Find value column ─────────────────────────────────────────────
    value_col = None
    for candidate in ["value", "wert", indicator_meta.get("value_column") or "___"]:
        matches = [c for c in cols if candidate.lower() in c.lower()]
        if matches:
            value_col = matches[0]
            break

    if value_col is None:
        # Find first numeric-looking column (not time, not code)
        for c in cols:
            if c == time_col or c == ags_col:
                continue
            sample = df[c].dropna().head(10).tolist()
            numeric_count = sum(1 for s in sample
                                if re.match(r"^-?[\d,\.]+$", str(s).strip().replace(",", ".")))
            if numeric_count >= 5:
                value_col = c
                break

    if value_col is None:
        # Take the last column as value
        value_col = cols[-1]

    print(f"      Columns: time={time_col}, ags={ags_col}, value={value_col}")

    # ── Extract observations ──────────────────────────────────────────
    for _, row in df.iterrows():
        try:
            # Parse time
            time_str = str(row.get(time_col, "")).strip()
            year_match = re.match(r"(19|20)\d{2}", time_str)
            if not year_match:
                continue
            year = int(year_match.group(0))
            obs_date = date(year, 1, 1)

            # Parse AGS
            ags = str(row.get(ags_col, "")).strip() if ags_col else None
            if not ags or not re.match(r"^\d{5}$", ags):
                continue

            # Parse value
            val_str = str(row.get(value_col, "")).strip()
            val_str = val_str.replace(",", ".").replace(" ", "")
            if val_str in ("", "-", ".", "...", "/", "x", "X"):
                continue
            value = float(val_str)

            rows.append({
                "ags": ags,
                "observed_date": obs_date,
                "value": value,
            })
        except (ValueError, TypeError):
            continue

    return rows


def ensure_kreis_region(ags: str, conn) -> int | None:
    """Get or create a Kreis region, return region_id."""
    cur = conn.cursor()
    cur.execute("SELECT id FROM dri.regions WHERE ags_code = %s", (ags,))
    row = cur.fetchone()
    if row:
        cur.close()
        return row[0]

    # Auto-create without geometry
    parent_ags = ags[:2]
    cur.execute("""
        INSERT INTO dri.regions (ags_code, name, level, parent_ags)
        VALUES (%s, %s, 'kreis', %s)
        ON CONFLICT (ags_code) DO NOTHING
        RETURNING id
    """, (ags, f"Kreis {ags}", parent_ags))

    result = cur.fetchone()
    conn.commit()
    cur.close()
    return result[0] if result else None


def ingest_kreis_indicator(indicator_key: str, meta: dict, client: RegioClient):
    """Ingest a single Kreis-level indicator from Regionalstatistik."""
    table_name = meta["regio_table"]
    print(f"\n  ── {indicator_key} (table: {table_name}) ──")

    log_id = log_ingestion("regionalstatistik", indicator_key)

    # Ensure indicator in DB
    indicator_id = get_or_create_indicator(indicator_key, meta)

    # Fetch table
    df = client.fetch_table(table_name)
    if df is None or df.empty:
        complete_ingestion(log_id, "error", error_message="Empty or failed fetch")
        return 0

    # Extract observations
    obs_list = extract_kreis_observations(df, meta)
    print(f"      Extracted {len(obs_list)} observations")

    if not obs_list:
        complete_ingestion(log_id, "error", error_message="No parseable observations")
        return 0

    # Resolve region IDs and build upsert rows
    with get_connection() as conn:
        # Cache region lookups
        region_cache = {}
        upsert_rows = []

        for obs in obs_list:
            ags = obs["ags"]
            if ags not in region_cache:
                region_cache[ags] = ensure_kreis_region(ags, conn)

            region_id = region_cache[ags]
            if region_id is None:
                continue

            upsert_rows.append({
                "indicator_id": indicator_id,
                "region_id": region_id,
                "observed_date": obs["observed_date"],
                "period_type": "annual",
                "value": obs["value"],
            })

    # Deduplicate
    seen = {}
    for row in upsert_rows:
        key = (row["indicator_id"], row["region_id"],
               row["observed_date"], row["period_type"])
        seen[key] = row
    deduped = list(seen.values())

    count = upsert_observations(deduped)
    complete_ingestion(log_id, "success", rows_inserted=count)
    print(f"      ✓ Upserted {count} observations across {len(region_cache)} Kreise")
    return count


def ingest_regionalstatistik():
    """Ingest all Kreis-level indicators from Regionalstatistik."""
    print(f"\n{'='*60}")
    print(f"Ingesting Kreis-level data from Regionalstatistik")
    print(f"{'='*60}")

    # Ensure data source exists
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO dri.data_sources (source_key, name, url, license, description)
            VALUES ('regionalstatistik', 'Regionaldatenbank Deutschland',
                    'https://www.regionalstatistik.de',
                    'Datenlizenz Deutschland - Namensnennung - Version 2.0',
                    'Kreis-level statistics from German regional statistical database')
            ON CONFLICT (source_key) DO NOTHING
        """)
        conn.commit()
        cur.close()

    client = RegioClient()

    if not REGIO_USERNAME:
        print("  ⚠ REGIO_USERNAME not set in .env")
        print("  Register at: https://www.regionalstatistik.de")
        print("  Then add REGIO_USERNAME and REGIO_PASSWORD to .env")
        return

    # Check login
    if not client.check_login():
        print("  ⚠ Login failed — check credentials")
        print("  Continuing anyway (some tables may be accessible)...")

    total = 0
    for key, meta in KREIS_INDICATORS.items():
        try:
            count = ingest_kreis_indicator(key, meta, client)
            total += count
        except Exception as e:
            print(f"    ✗ {key} failed: {e}")

        # Rate limiting
        time.sleep(2)

    print(f"\n  Total: {total} Kreis-level observations ingested")


if __name__ == "__main__":
    ingest_regionalstatistik()
