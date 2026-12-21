"""
Ingestion for V-Dem (Varieties of Democracy) dataset.
V-Dem provides CSV downloads — no API needed.

Download the "Country-Year: V-Dem Core" dataset from:
  https://v-dem.net/data/the-v-dem-dataset/

Place the CSV file at: data/vdem/V-Dem-CY-Core-v15.csv
(or update VDEM_CSV_PATH below)
"""
import pandas as pd
from pathlib import Path
from datetime import date

from config.settings import INDICATOR_REGISTRY
from pathlib import Path as _Path

# Resolve project root
PROJECT_ROOT = _Path(__file__).parent.parent.resolve()
from utils.db import (
    get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)

# Path to the downloaded V-Dem CSV
VDEM_DATA_DIR = PROJECT_ROOT / "data" / "vdem"
VDEM_CSV_GLOB = "V-Dem-CY-*.csv"

# Germany's V-Dem country code
GERMANY_VDEM_ID = 77
GERMANY_COUNTRY_NAME = "Germany"


def find_vdem_csv() -> Path | None:
    """Find the V-Dem CSV file in the data directory."""
    if not VDEM_DATA_DIR.exists():
        VDEM_DATA_DIR.mkdir(parents=True, exist_ok=True)
        return None

    csvs = list(VDEM_DATA_DIR.glob(VDEM_CSV_GLOB))
    if not csvs:
        # Also look for any CSV in the directory
        csvs = list(VDEM_DATA_DIR.glob("*.csv"))

    if csvs:
        # Return the most recent one
        return sorted(csvs, key=lambda p: p.stat().st_mtime, reverse=True)[0]
    return None


def ingest_vdem():
    """
    Load V-Dem CSV, filter for Germany, and ingest democracy indicators.
    """
    csv_path = find_vdem_csv()
    if not csv_path:
        print("⚠ V-Dem CSV not found!")
        print(f"  Please download from https://v-dem.net/data/the-v-dem-dataset/")
        print(f"  and place it in: {VDEM_DATA_DIR}/")
        print(f"  (Expected filename pattern: {VDEM_CSV_GLOB})")
        return

    print(f"\n{'='*60}")
    print(f"Loading V-Dem data from: {csv_path.name}")
    print(f"{'='*60}\n")

    # V-Dem CSVs can be large, so only load the columns we need
    vdem_indicators = {
        k: v for k, v in INDICATOR_REGISTRY.items()
        if v.get("source") == "vdem"
    }

    # Columns to load: identifiers + our indicator codes
    id_cols = ["country_name", "country_text_id", "country_id", "year"]
    vdem_codes = [v["vdem_code"] for v in vdem_indicators.values()]
    # Also load confidence intervals if available
    ci_cols = []
    for code in vdem_codes:
        ci_cols.extend([f"{code}_codelow", f"{code}_codehigh"])

    cols_to_load = id_cols + vdem_codes + ci_cols

    log_id = log_ingestion("vdem", parameters={"file": csv_path.name})

    try:
        # Load only needed columns (much faster)
        df_full = pd.read_csv(csv_path, usecols=lambda c: c in cols_to_load,
                              low_memory=False)

        # Filter for Germany
        # V-Dem uses country_name; handle "Germany" and historical variants
        germany_mask = (
            df_full["country_name"].str.contains("Germany", case=False, na=False) |
            (df_full["country_id"] == GERMANY_VDEM_ID)
        )
        df = df_full[germany_mask].copy()

        if df.empty:
            # Try country_text_id
            df = df_full[df_full["country_text_id"] == "DEU"].copy()

        if df.empty:
            complete_ingestion(log_id, "error",
                               error_message="No Germany data found in V-Dem CSV")
            print("  ✗ No Germany data found")
            print(f"  Available countries: {df_full['country_name'].unique()[:20]}")
            return

        print(f"  Found {len(df)} year-rows for Germany ({df['year'].min()}–{df['year'].max()})")

        national_region_id = get_region_id("00")
        total_inserted = 0

        for ind_key, ind_meta in vdem_indicators.items():
            vdem_code = ind_meta["vdem_code"]

            if vdem_code not in df.columns:
                print(f"  ⚠ Column '{vdem_code}' not in dataset — skipping {ind_key}")
                continue

            indicator_id = get_or_create_indicator(ind_key, ind_meta)

            rows = []
            for _, row in df.iterrows():
                year = int(row["year"])
                value = row.get(vdem_code)

                if pd.isna(value):
                    continue

                obs = {
                    "indicator_id": indicator_id,
                    "region_id": national_region_id,
                    "observed_date": date(year, 12, 31),  # apply_civic_pages: vdem index - V-Dem values describe the year
                    "period_type": "annual",
                    "value": float(value),
                    "raw_metadata": {
                        "vdem_code": vdem_code,
                        "country_name": row.get("country_name", "Germany"),
                    },
                }

                # Add confidence intervals if available
                low_col = f"{vdem_code}_codelow"
                high_col = f"{vdem_code}_codehigh"
                if low_col in df.columns and not pd.isna(row.get(low_col)):
                    obs["confidence_low"] = float(row[low_col])
                if high_col in df.columns and not pd.isna(row.get(high_col)):
                    obs["confidence_high"] = float(row[high_col])

                rows.append(obs)

            if rows:
                count = upsert_observations(rows)
                total_inserted += count
                print(f"  ✓ {ind_key} ({vdem_code}): {count} observations")
            else:
                print(f"  ⚠ {ind_key}: no valid data")

        complete_ingestion(log_id, "success", rows_inserted=total_inserted)
        print(f"\n  Total: {total_inserted} V-Dem observations ingested")

    except Exception as e:
        complete_ingestion(log_id, "error", error_message=str(e))
        print(f"  ✗ Error: {e}")
        raise


if __name__ == "__main__":
    ingest_vdem()
