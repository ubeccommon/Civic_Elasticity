"""
Phase 1 — Derive civic elasticity proxy indicators from existing INKAR data.

Maps already-ingested INKAR observations to new 'elasticity' layer
indicators. Uses the existing normalized schema: dri.indicators →
dri.observations.

Mapping:
    inkar_unemployment      → ce_unemployment_inv       (assoc_regen, inverted)
    inkar_gdp_per_capita    → ce_gdp_capacity           (assoc_regen)
    inkar_population_density→ ce_pop_density             (assoc_regen)
    inkar_sgb2_rate         → ce_sgb2_inv               (bridging_capital, inverted)
    inkar_child_poverty     → ce_child_poverty_inv       (bridging_capital, inverted)
    inkar_migration_balance → ce_net_migration           (bridging_capital)
    inkar_broadband         → ce_broadband               (norm_renego)
    inkar_physician_density → ce_physician_density       (norm_renego)

Usage:
    python ingestion/phase1_proxies.py
"""
from datetime import date
from utils.db import (
    get_connection, get_or_create_indicator,
    upsert_observations, log_ingestion, complete_ingestion
)

# ── Source indicator → elasticity indicator mapping ─────────────────────────
# Each entry: source_key → (new_key, dimension, direction, description)
PROXY_MAP = {
    "inkar_unemployment": (
        "ce_unemployment_inv", "assoc_regen", "negative",
        "Unemployment rate (inverse proxy for associational capacity)"
    ),
    "inkar_gdp_per_capita": (
        "ce_gdp_capacity", "assoc_regen", "positive",
        "GDP per capita (economic capacity for civic investment)"
    ),
    "inkar_population_density": (
        "ce_pop_density", "assoc_regen", "positive",
        "Population density (associational opportunity density)"
    ),
    "inkar_sgb2_rate": (
        "ce_sgb2_inv", "bridging_capital", "negative",
        "SGB II welfare rate (inverse proxy for socioeconomic bridging)"
    ),
    "inkar_child_poverty": (
        "ce_child_poverty_inv", "bridging_capital", "negative",
        "Child poverty rate (inverse proxy for inequality/bridging)"
    ),
    "inkar_migration_balance": (
        "ce_net_migration", "bridging_capital", "positive",
        "Net migration rate (population dynamics / openness)"
    ),
    "inkar_broadband": (
        "ce_broadband", "norm_renego", "positive",
        "Broadband availability >= 50 Mbit/s (digital participation capacity)"
    ),
    "inkar_physician_density": (
        "ce_physician_density", "norm_renego", "positive",
        "GPs per 10,000 inhabitants (public service infrastructure proxy)"
    ),
}


def register_elasticity_indicators() -> dict:
    """
    Register all civic elasticity indicators in dri.indicators
    and their dimension mapping. Returns {indicator_key: indicator_id}.
    """
    indicator_ids = {}

    for source_key, (new_key, dimension, direction, description) in PROXY_MAP.items():
        ind_id = get_or_create_indicator(new_key, {
            "layer": "elasticity",
            "source": "csre",
            "description": description,
            "unit": "derived",
            "direction": direction,
            "frequency": "annual",
        })
        indicator_ids[new_key] = ind_id

    # Register dimension mappings
    with get_connection() as conn:
        cur = conn.cursor()
        for source_key, (new_key, dimension, direction, description) in PROXY_MAP.items():
            cur.execute("""
                INSERT INTO dri.elasticity_dimension_map (indicator_key, dimension, notes)
                VALUES (%s, %s, %s)
                ON CONFLICT (indicator_key) DO UPDATE SET
                    dimension = EXCLUDED.dimension,
                    notes = EXCLUDED.notes
            """, (new_key, dimension, f"Derived from {source_key}"))
        conn.commit()
        cur.close()

    print(f"  Registered {len(indicator_ids)} elasticity indicators")
    return indicator_ids


def fetch_source_observations(source_key: str) -> list[dict]:
    """Fetch existing observations for a source INKAR indicator."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT o.region_id, o.observed_date, o.period_type, o.value
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            WHERE i.indicator_key = %s
              AND o.region_id IS NOT NULL
        """, (source_key,))
        rows = [
            {"region_id": r[0], "observed_date": r[1], "period_type": r[2], "value": r[3]}
            for r in cur.fetchall()
        ]
        cur.close()
    return rows


def ingest_phase1():
    """Derive elasticity proxies from existing INKAR observations."""
    print(f"\n{'='*60}")
    print(f"CSRE Phase 1: Deriving elasticity proxies from INKAR data")
    print(f"{'='*60}\n")

    log_id = log_ingestion("csre", "phase1_proxies")

    # Register indicators
    indicator_ids = register_elasticity_indicators()

    total = 0
    for source_key, (new_key, dimension, direction, description) in PROXY_MAP.items():
        source_obs = fetch_source_observations(source_key)

        if not source_obs:
            print(f"  ⚠ No data for {source_key} — skipping")
            continue

        target_id = indicator_ids[new_key]

        # Build observation rows (same values, new indicator_id)
        rows = []
        for obs in source_obs:
            rows.append({
                "indicator_id": target_id,
                "region_id": obs["region_id"],
                "observed_date": obs["observed_date"],
                "period_type": obs["period_type"],
                "value": obs["value"],
            })

        count = upsert_observations(rows)
        total += count
        print(f"  ✓ {source_key} → {new_key} ({dimension}): {count} observations")

    complete_ingestion(log_id, "success", rows_inserted=total)
    print(f"\n  Total: {total} elasticity proxy observations derived")
    return total


if __name__ == "__main__":
    ingest_phase1()
