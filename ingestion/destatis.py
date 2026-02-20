"""
Ingestion client for Destatis GENESIS REST API.
Fetches German federal statistics: demographics, economics, education.

API pattern (as of 2025):
- POST requests with credentials in HTTP HEADERS (not body)
- Parameters in request body (application/x-www-form-urlencoded)
- tablefile responses are ZIP archives containing a flat CSV
- CSV uses ';' separator, English column names when language=en

Requires registered account at: https://www-genesis.destatis.de
Set GENESIS_USERNAME and GENESIS_PASSWORD in .env
"""
import requests
import zipfile
import io
import pandas as pd
import time
from datetime import date

from config.settings import (
    GENESIS_BASE_URL, GENESIS_USERNAME, GENESIS_PASSWORD,
    INDICATOR_REGISTRY
)
from utils.db import (
    get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)


class GenesisClient:
    """Client for the GENESIS REST API v2020 (POST with header auth)."""

    def __init__(self):
        self.base_url = GENESIS_BASE_URL
        self.username = GENESIS_USERNAME
        self.password = GENESIS_PASSWORD
        self.session = requests.Session()

    def _auth_headers(self) -> dict:
        """HTTP headers with credentials for POST endpoints."""
        return {
            "Content-Type": "application/x-www-form-urlencoded",
            "username": self.username,
            "password": self.password,
        }

    def _post(self, endpoint: str, **params) -> requests.Response:
        """POST with credentials in headers, params in body."""
        params.setdefault("language", "en")
        return self.session.post(
            f"{self.base_url}/{endpoint}",
            headers=self._auth_headers(),
            data=params,
            timeout=60,
        )

    def _post_login(self, endpoint: str, **params) -> requests.Response:
        """POST with credentials in body (only for helloworld endpoints)."""
        params["username"] = self.username
        params["password"] = self.password
        params.setdefault("language", "en")
        return self.session.post(
            f"{self.base_url}/{endpoint}",
            data=params,
            timeout=60,
        )

    def check_login(self) -> bool:
        """Verify API credentials."""
        try:
            resp = self._post_login("helloworld/logincheck")
            if resp.status_code == 200 and resp.text.strip().startswith("{"):
                data = resp.json()
                status = data.get("Status", "")
                print(f"  GENESIS: {status[:80]}")
                return "successfully" in status.lower() or "erfolgreich" in status.lower()
        except Exception as e:
            print(f"  GENESIS login error: {e}")
        print("  ⚠ GENESIS login failed")
        return False

    def get_table_csv(self, table_name: str, startyear: str = "1900",
                      endyear: str = "2100") -> str | None:
        """
        Download a table as flat CSV.
        The API returns a ZIP file containing one CSV; we extract it.
        """
        try:
            resp = self._post(
                "data/tablefile",
                name=table_name,
                area="all",
                format="ffcsv",
                compress="false",
                startyear=startyear,
                endyear=endyear,
            )

            if resp.status_code != 200:
                print(f"    HTTP {resp.status_code}")
                return None

            # Check for JSON error response
            content = resp.content
            if content[:1] == b"{":
                try:
                    err = resp.json()
                    msg = err.get("Content", err.get("Status", "Unknown error"))
                    print(f"    API error: {msg}")
                except Exception:
                    pass
                return None

            # Check for HTML redirect (shouldn't happen with header auth, but just in case)
            if content[:9] == b"<!DOCTYPE" or content[:5] == b"<html":
                print(f"    Got HTML redirect instead of data")
                return None

            # Extract CSV from ZIP
            try:
                z = zipfile.ZipFile(io.BytesIO(content))
                csv_name = z.namelist()[0]
                csv_text = z.read(csv_name).decode("utf-8")
                return csv_text
            except zipfile.BadZipFile:
                # Maybe it's already plain CSV
                try:
                    csv_text = content.decode("utf-8")
                    if ";" in csv_text and "\n" in csv_text:
                        return csv_text
                except Exception:
                    pass
                print(f"    Response is not a valid ZIP or CSV")
                return None

        except requests.RequestException as e:
            print(f"    Request error: {e}")
            return None

    def parse_flat_csv(self, csv_text: str) -> pd.DataFrame:
        """Parse GENESIS flat-file CSV (semicolon-separated)."""
        try:
            df = pd.read_csv(
                io.StringIO(csv_text),
                sep=";",
                decimal=",",
                encoding="utf-8",
                na_values=["-", ".", "...", "/", "x"],
                dtype=str,
            )
            df = df.dropna(axis=1, how="all")
            return df
        except Exception as e:
            print(f"    CSV parse error: {e}")
            return pd.DataFrame()


def ingest_destatis_indicators():
    """Fetch all Destatis-sourced indicators from GENESIS."""
    client = GenesisClient()

    print(f"\n{'='*60}")
    print(f"Connecting to GENESIS API...")
    print(f"{'='*60}")

    if not client.check_login():
        print("  Cannot proceed without valid credentials.")
        print("  Register at https://www-genesis.destatis.de")
        print("  Then set GENESIS_USERNAME and GENESIS_PASSWORD in .env")
        return

    destatis_indicators = {
        k: v for k, v in INDICATOR_REGISTRY.items()
        if v.get("source") == "destatis" and v.get("genesis_table")
    }

    print(f"\nFetching {len(destatis_indicators)} indicators from GENESIS\n")

    succeeded = 0
    failed = 0

    for ind_key, ind_meta in destatis_indicators.items():
        table_name = ind_meta["genesis_table"]
        print(f"→ {ind_key} (table: {table_name})")

        log_id = log_ingestion(
            "destatis", ind_key,
            parameters={"table": table_name}
        )

        try:
            indicator_id = get_or_create_indicator(ind_key, ind_meta)

            csv_text = client.get_table_csv(table_name)
            if not csv_text:
                complete_ingestion(log_id, "error",
                                   error_message="No data returned from API")
                failed += 1
                print(f"  ✗ No data\n")
                continue

            df = client.parse_flat_csv(csv_text)
            if df.empty:
                complete_ingestion(log_id, "error", error_message="Empty dataframe")
                failed += 1
                print(f"  ✗ Could not parse CSV\n")
                continue

            # Apply pre-filters if defined (to select specific variable breakdowns)
            genesis_filter = ind_meta.get("genesis_filter", {})
            if genesis_filter:
                for col, val in genesis_filter.items():
                    if col in df.columns:
                        df = df[df[col] == val]
                print(f"  Filter (equals): {genesis_filter} → {len(df)} rows")

            # Apply NA filters (keep rows where specified columns ARE null)
            genesis_filter_na = ind_meta.get("genesis_filter_na", [])
            if genesis_filter_na:
                for col in genesis_filter_na:
                    if col in df.columns:
                        df = df[df[col].isna() | (df[col].str.strip() == "")]
                print(f"  Filter (is NA): {genesis_filter_na} → {len(df)} rows")

            print(f"  Downloaded: {len(df)} rows, {len(df.columns)} columns")
            print(f"  Columns: {list(df.columns)}")

            rows_to_insert = _extract_observations(df, indicator_id, ind_key)

            if rows_to_insert:
                # Deduplicate: keep last value per (indicator, region, date, period)
                seen = {}
                for row in rows_to_insert:
                    key = (row["indicator_id"], row.get("region_id"),
                           row["observed_date"], row.get("period_type", "annual"))
                    seen[key] = row
                deduped = list(seen.values())

                if len(deduped) < len(rows_to_insert):
                    print(f"  Deduplicated: {len(rows_to_insert)} → {len(deduped)} rows")

                count = upsert_observations(deduped)
                complete_ingestion(log_id, "success", rows_inserted=count)
                succeeded += 1
                print(f"  ✓ {count} observations\n")
            else:
                complete_ingestion(log_id, "partial",
                                   error_message="Could not map columns to observations")
                failed += 1
                print(f"  ⚠ No observations extracted\n")

        except Exception as e:
            complete_ingestion(log_id, "error", error_message=str(e))
            failed += 1
            print(f"  ✗ Error: {e}\n")

        time.sleep(1.5)

    print(f"\nGENESIS summary: {succeeded} succeeded, {failed} failed")


def _extract_observations(df: pd.DataFrame, indicator_id: int,
                          indicator_key: str) -> list[dict]:
    """
    Extract time-series observations from a GENESIS flat CSV.

    Standard GENESIS ffcsv columns (English):
        statistics_code, statistics_label, time_code, time_label, time,
        1_variable_code, 1_variable_label, 1_variable_attribute_code,
        1_variable_attribute_label, value, value_unit,
        value_variable_code, value_variable_label
    """
    observations = []

    # ── Find time column ──────────────────────────────────────────────
    time_col = None
    for candidate in ["time", "Time", "Zeit", "STAG", "time_label"]:
        if candidate in df.columns:
            time_col = candidate
            break
    if time_col is None:
        for col in df.columns:
            if "time" in col.lower() or "zeit" in col.lower():
                time_col = col
                break
    if time_col is None:
        print(f"    ⚠ No time column found")
        return []

    # ── Find value column ─────────────────────────────────────────────
    val_col = None
    for candidate in ["value", "Value", "Wert"]:
        if candidate in df.columns:
            val_col = candidate
            break
    if val_col is None:
        # Fall back to columns with '__' (older format)
        for col in df.columns:
            if "__" in col:
                val_col = col
                break
    if val_col is None:
        print(f"    ⚠ No value column found")
        return []

    # ── Find region column ────────────────────────────────────────────
    region_col = None
    for candidate in ["1_variable_attribute_code", "2_variable_attribute_code",
                       "1_Auspraegung_Code", "DLAND"]:
        if candidate in df.columns:
            region_col = candidate
            break

    national_region_id = get_region_id("00")

    print(f"  Mapping: time='{time_col}', value='{val_col}', region='{region_col}'")

    for _, row in df.iterrows():
        try:
            # ── Parse time ────────────────────────────────────────────
            time_val = str(row[time_col]).strip()
            obs_date = None
            period = "annual"

            # Handle formats: "2021-12-31", "2021-12", "2021", "D31.12.2021", "2021-P1Y"
            time_clean = time_val.replace("D", "").strip()

            # ISO 8601 period format: "2021-P1Y" means year 2021
            if "-P" in time_clean:
                year_part = time_clean.split("-P")[0]
                if year_part.isdigit():
                    obs_date = date(int(year_part), 1, 1)
                    period = "annual"
            elif "-" in time_clean:
                parts = time_clean.split("-")
                if len(parts) == 3:
                    obs_date = date(int(parts[0]), int(parts[1]), int(parts[2]))
                    period = "annual"  # treat daily snapshots as annual
                elif len(parts) == 2:
                    obs_date = date(int(parts[0]), int(parts[1]), 1)
                    period = "monthly"
            elif len(time_clean) == 4 and time_clean.isdigit():
                obs_date = date(int(time_clean), 1, 1)
                period = "annual"
            elif len(time_clean) == 6 and time_clean.isdigit():
                obs_date = date(int(time_clean[:4]), int(time_clean[4:6]), 1)
                period = "monthly"

            if obs_date is None:
                continue

            # ── Parse value ───────────────────────────────────────────
            val_str = str(row[val_col]).strip().replace(",", ".")
            if val_str in ("", "-", ".", "...", "/", "x", "nan", "None", "NaN"):
                continue
            value = float(val_str)

            # ── Determine region ──────────────────────────────────────
            region_id = national_region_id
            if region_col and region_col in row.index:
                code = str(row[region_col]).strip()
                # Check if it's a 2-digit Bundesland AGS code
                if len(code) == 2 and code.isdigit():
                    rid = get_region_id(code)
                    if rid:
                        region_id = rid
                # DG = Deutschland gesamt
                elif code == "DG":
                    region_id = national_region_id

            observations.append({
                "indicator_id": indicator_id,
                "region_id": region_id,
                "observed_date": obs_date,
                "period_type": period,
                "value": value,
                "raw_metadata": {
                    "source_col": val_col,
                    "time_raw": time_val,
                    "table": str(row.get("statistics_code", "")),
                },
            })

        except (ValueError, TypeError, KeyError):
            continue

    return observations


if __name__ == "__main__":
    ingest_destatis_indicators()
