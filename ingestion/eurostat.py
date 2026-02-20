"""
Ingestion for Eurostat-sourced indicators.

For the prototype, Gini coefficient data is hardcoded from Eurostat's
ilc_di12 indicator (equivalised disposable income).

Source: https://ec.europa.eu/eurostat/databrowser/view/ilc_di12/
Future: can be automated via Eurostat's bulk download or SDMX API.
"""
from datetime import date
from utils.db import (
    get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)

# Gini coefficient of equivalised disposable income — Germany
# Source: Eurostat [ilc_di12], scale 0–100
GINI_GERMANY = {
    2005: 26.1,
    2006: 26.8,
    2007: 30.4,
    2008: 30.2,
    2009: 29.1,
    2010: 29.3,
    2011: 29.0,
    2012: 28.3,
    2013: 29.7,
    2014: 30.7,
    2015: 30.1,
    2016: 29.5,
    2017: 29.1,
    2018: 31.1,
    2019: 29.7,
    2020: 30.5,
    2021: 30.9,
    2022: 28.2,
    2023: 29.2,
    2024: 29.5,
}


def ingest_eurostat_indicators():
    """Ingest Eurostat-sourced indicators."""
    print(f"\n{'='*60}")
    print(f"Ingesting Eurostat indicators")
    print(f"{'='*60}\n")

    log_id = log_ingestion("eurostat", "gini_coefficient")
    national_region_id = get_region_id("00")
    total_inserted = 0

    try:
        # ── Gini coefficient ─────────────────────────────────────────
        gini_id = get_or_create_indicator("gini_coefficient", {
            "layer": "deep",
            "source": "eurostat",
            "description": "Gini coefficient of equivalised disposable income (Eurostat)",
            "unit": "index_0_100",
            "direction": "negative",
            "frequency": "annual",
        })

        rows = []
        for year, value in GINI_GERMANY.items():
            rows.append({
                "indicator_id": gini_id,
                "region_id": national_region_id,
                "observed_date": date(year, 1, 1),
                "period_type": "annual",
                "value": value,
                "raw_metadata": {"source": "eurostat", "indicator": "ilc_di12"},
            })

        count = upsert_observations(rows)
        total_inserted += count
        print(f"  ✓ gini_coefficient: {count} observations ({min(GINI_GERMANY)}–{max(GINI_GERMANY)})")

        complete_ingestion(log_id, "success", rows_inserted=total_inserted)
        print(f"\n  Total: {total_inserted} Eurostat observations ingested")

    except Exception as e:
        complete_ingestion(log_id, "error", error_message=str(e))
        print(f"  ✗ Error: {e}")
        raise


if __name__ == "__main__":
    ingest_eurostat_indicators()
