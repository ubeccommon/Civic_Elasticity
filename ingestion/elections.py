"""
Ingestion for Bundeswahlleiter (Federal Returning Officer) election data.

Election results are published as CSVs at:
  https://www.bundeswahlleiter.de/en/bundestagwahlen.html

For the prototype, we use hardcoded historical data for key elections.
This can be extended to scrape/download full CSVs per election.
"""
from datetime import date
from utils.db import (
    get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)

# ── Historical Bundestag election data ────────────────────────────────────────
# Source: bundeswahlleiter.de
BUNDESTAG_ELECTIONS = [
    # (year, election_date, turnout_pct, {party: zweitstimme_pct})
    (1990, "1990-12-02", 77.8, {
        "CDU/CSU": 43.8, "SPD": 33.5, "FDP": 11.0, "Grüne": 3.8,
        "PDS": 2.4, "Sonstige": 5.5,
    }),
    (1994, "1994-10-16", 79.0, {
        "CDU/CSU": 41.4, "SPD": 36.4, "FDP": 6.9, "Grüne": 7.3,
        "PDS": 4.4, "Sonstige": 3.6,
    }),
    (1998, "1998-09-27", 82.2, {
        "CDU/CSU": 35.1, "SPD": 40.9, "FDP": 6.2, "Grüne": 6.7,
        "PDS": 5.1, "Sonstige": 6.0,
    }),
    (2002, "2002-09-22", 79.1, {
        "CDU/CSU": 38.5, "SPD": 38.5, "FDP": 7.4, "Grüne": 8.6,
        "PDS": 4.0, "Sonstige": 3.0,
    }),
    (2005, "2005-09-18", 77.7, {
        "CDU/CSU": 35.2, "SPD": 34.2, "FDP": 9.8, "Grüne": 8.1,
        "Linke": 8.7, "Sonstige": 4.0,
    }),
    (2009, "2009-09-27", 70.8, {
        "CDU/CSU": 33.8, "SPD": 23.0, "FDP": 14.6, "Grüne": 10.7,
        "Linke": 11.9, "Sonstige": 6.0,
    }),
    (2013, "2013-09-22", 71.5, {
        "CDU/CSU": 41.5, "SPD": 25.7, "FDP": 4.8, "Grüne": 8.4,
        "Linke": 8.6, "AfD": 4.7, "Sonstige": 6.3,
    }),
    (2017, "2017-09-24", 76.2, {
        "CDU/CSU": 32.9, "SPD": 20.5, "FDP": 10.7, "Grüne": 8.9,
        "Linke": 9.2, "AfD": 12.6, "Sonstige": 5.2,
    }),
    # with the partial repeat election in Berlin (11.02.2024), as the results per Kreis and Land
    (2021, "2021-09-26", 76.4, {
        "CDU/CSU": 24.1, "SPD": 25.7, "FDP": 11.4, "Grüne": 14.7,
        "Linke": 4.9, "AfD": 10.4, "Sonstige": 8.8,
    }),
    (2025, "2025-02-23", 82.5, {
        "CDU/CSU": 28.5, "SPD": 16.4, "FDP": 4.3, "Grüne": 11.6,
        "Linke": 8.8, "AfD": 20.8, "BSW": 4.98, "Sonstige": 4.62,  # apply_civic_pages: btw2025 (final result)
    }),
]


def compute_enpp(party_shares: dict) -> float:
    """
    Compute the Effective Number of Parliamentary Parties (ENPP).
    Laakso-Taagepera index: 1 / sum(p_i^2)
    where p_i is each party's vote share as a proportion (0-1).
    """
    proportions = [v / 100.0 for v in party_shares.values() if v > 0]
    sum_sq = sum(p ** 2 for p in proportions)
    if sum_sq == 0:
        return 0.0
    return 1.0 / sum_sq


def compute_extremist_share(party_shares: dict) -> float:
    """
    Compute share of votes going to parties classified as extremist/populist radical right.
    For Germany prototype: AfD is the primary indicator.
    This is a simplification — a proper analysis would include additional parties.
    """
    extremist_parties = {"AfD", "NPD", "Die Rechte", "III. Weg"}
    return sum(
        v for k, v in party_shares.items()
        if k in extremist_parties
    )


def ingest_election_data():
    """
    Ingest Bundestag election results: turnout, party fragmentation, extremist share.
    """
    print(f"\n{'='*60}")
    print(f"Ingesting Bundestag election data")
    print(f"{'='*60}\n")

    log_id = log_ingestion("bundeswahlleiter")
    national_region_id = get_region_id("00")
    total_inserted = 0

    try:
        # ── Voter turnout ─────────────────────────────────────────────────
        turnout_id = get_or_create_indicator("voter_turnout", {
            "layer": "percolation",
            "source": "bundeswahlleiter",
            "description": "Voter turnout in Bundestag elections",
            "unit": "percent",
            "direction": "positive",
            "frequency": "per_election",
        })

        turnout_rows = []
        for year, election_date, turnout, parties in BUNDESTAG_ELECTIONS:
            ed = date.fromisoformat(election_date)
            turnout_rows.append({
                "indicator_id": turnout_id,
                "region_id": national_region_id,
                "observed_date": ed,
                "period_type": "annual",
                "value": turnout,
                "raw_metadata": {"election": f"Bundestag {year}"},
            })

        count = upsert_observations(turnout_rows)
        total_inserted += count
        print(f"  ✓ voter_turnout: {count} observations")

        # ── Party fragmentation (ENPP) ────────────────────────────────────
        enpp_id = get_or_create_indicator("party_fragmentation", {
            "layer": "percolation",
            "source": "bundeswahlleiter",
            "description": "Effective Number of Parliamentary Parties (Laakso-Taagepera)",
            "unit": "index",
            "direction": "neutral",
            "frequency": "per_election",
        })

        enpp_rows = []
        for year, election_date, turnout, parties in BUNDESTAG_ELECTIONS:
            ed = date.fromisoformat(election_date)
            enpp = compute_enpp(parties)
            enpp_rows.append({
                "indicator_id": enpp_id,
                "region_id": national_region_id,
                "observed_date": ed,
                "period_type": "annual",
                "value": round(enpp, 3),
                "raw_metadata": {"election": f"Bundestag {year}", "parties": parties},
            })
            print(f"    {year}: ENPP = {enpp:.2f}")

        count = upsert_observations(enpp_rows)
        total_inserted += count
        print(f"  ✓ party_fragmentation: {count} observations")

        # ── Extremist/radical right vote share ────────────────────────────
        extremist_id = get_or_create_indicator("extremist_vote_share", {
            "layer": "percolation",
            "source": "bundeswahlleiter",
            "description": "AfD second-vote share",
            "unit": "percent",
            "direction": "neutral",  # apply_civic1: context only
            "frequency": "per_election",
        })

        extremist_rows = []
        for year, election_date, turnout, parties in BUNDESTAG_ELECTIONS:
            ed = date.fromisoformat(election_date)
            ext_share = compute_extremist_share(parties)
            extremist_rows.append({
                "indicator_id": extremist_id,
                "region_id": national_region_id,
                "observed_date": ed,
                "period_type": "annual",
                "value": round(ext_share, 1),
                "raw_metadata": {"election": f"Bundestag {year}"},
            })

        count = upsert_observations(extremist_rows)
        total_inserted += count
        print(f"  ✓ extremist_vote_share: {count} observations")

        complete_ingestion(log_id, "success", rows_inserted=total_inserted)
        print(f"\n  Total: {total_inserted} election observations ingested")

    except Exception as e:
        complete_ingestion(log_id, "error", error_message=str(e))
        print(f"  ✗ Error: {e}")
        raise


if __name__ == "__main__":
    ingest_election_data()
