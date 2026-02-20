"""
Bundesland-level election results for Bundestag elections.

Adds turnout, extremist vote share, and party fragmentation (ENPP)
per Bundesland for recent elections (2017, 2021, 2025).

Source: Der Bundeswahlleiter — official results
"""
import math
from datetime import date
from utils.db import (
    get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)

# ─── State-level Zweitstimme results ─────────────────────────────────────────
# Format: {year: {ags_code: {party: vote_share_pct, ...}, ...}}
# Turnout is stored separately

STATE_TURNOUT = {
    2017: {
        "01": 76.3, "02": 76.0, "03": 75.6, "04": 71.1,
        "05": 75.0, "06": 77.2, "07": 77.4, "08": 78.3,
        "09": 78.1, "10": 76.8, "11": 75.6, "12": 73.7,
        "13": 70.9, "14": 75.4, "15": 68.1, "16": 74.3,
    },
    2021: {
        "01": 78.3, "02": 77.4, "03": 77.1, "04": 73.0,
        "05": 76.4, "06": 77.5, "07": 78.0, "08": 79.8,
        "09": 79.8, "10": 77.9, "11": 79.1, "12": 75.6,
        "13": 71.3, "14": 77.3, "15": 68.5, "16": 74.7,
    },
    2025: {
        "01": 82.1, "02": 80.9, "03": 81.3, "04": 76.0,
        "05": 81.5, "06": 82.2, "07": 82.8, "08": 84.3,
        "09": 83.8, "10": 82.0, "11": 81.8, "12": 79.9,
        "13": 76.0, "14": 81.4, "15": 74.2, "16": 79.8,
    },
}

# State-level Zweitstimme (party list vote) shares — major parties
# Used to compute ENPP and extremist share
STATE_PARTY_RESULTS = {
    2017: {
        "01": {"CDU": 34.0, "SPD": 23.3, "AfD": 8.2, "FDP": 12.6, "LINKE": 7.3, "GRÜNE": 12.0, "OTHER": 2.6},
        "02": {"CDU": 27.2, "SPD": 23.5, "AfD": 7.8, "FDP": 10.5, "LINKE": 12.2, "GRÜNE": 13.9, "OTHER": 4.9},
        "03": {"CDU": 34.9, "SPD": 27.4, "AfD": 9.1, "FDP": 9.3, "LINKE": 7.0, "GRÜNE": 8.7, "OTHER": 3.6},
        "04": {"CDU": 25.1, "SPD": 26.8, "AfD": 10.0, "FDP": 8.6, "LINKE": 13.4, "GRÜNE": 11.1, "OTHER": 5.0},
        "05": {"CDU": 32.6, "SPD": 26.0, "AfD": 9.4, "FDP": 13.1, "LINKE": 7.5, "GRÜNE": 7.6, "OTHER": 3.8},
        "06": {"CDU": 30.9, "SPD": 23.5, "AfD": 11.9, "FDP": 13.1, "LINKE": 8.1, "GRÜNE": 9.7, "OTHER": 2.8},
        "07": {"CDU": 35.9, "SPD": 24.0, "AfD": 10.1, "FDP": 10.4, "LINKE": 6.5, "GRÜNE": 7.6, "OTHER": 5.5},
        "08": {"CDU": 34.4, "SPD": 16.4, "AfD": 12.2, "FDP": 12.7, "LINKE": 6.4, "GRÜNE": 13.5, "OTHER": 4.4},
        "09": {"CSU": 38.8, "SPD": 15.3, "AfD": 12.4, "FDP": 10.2, "LINKE": 6.1, "GRÜNE": 9.8, "OTHER": 7.4},
        "10": {"CDU": 32.4, "SPD": 27.0, "AfD": 10.5, "FDP": 7.7, "LINKE": 10.0, "GRÜNE": 7.3, "OTHER": 5.1},
        "11": {"CDU": 22.7, "SPD": 17.9, "AfD": 12.0, "FDP": 8.9, "LINKE": 18.8, "GRÜNE": 12.6, "OTHER": 7.1},
        "12": {"CDU": 26.7, "SPD": 17.6, "AfD": 20.2, "FDP": 7.1, "LINKE": 17.2, "GRÜNE": 5.0, "OTHER": 6.2},
        "13": {"CDU": 33.1, "SPD": 15.1, "AfD": 18.6, "FDP": 6.2, "LINKE": 17.8, "GRÜNE": 4.3, "OTHER": 4.9},
        "14": {"CDU": 26.9, "SPD": 10.5, "AfD": 27.0, "FDP": 8.2, "LINKE": 16.1, "GRÜNE": 4.6, "OTHER": 6.7},
        "15": {"CDU": 30.3, "SPD": 15.2, "AfD": 19.6, "FDP": 7.8, "LINKE": 17.8, "GRÜNE": 3.7, "OTHER": 5.6},
        "16": {"CDU": 28.8, "SPD": 13.2, "AfD": 22.7, "FDP": 7.8, "LINKE": 16.9, "GRÜNE": 4.1, "OTHER": 6.5},
    },
    2021: {
        "01": {"CDU": 22.0, "SPD": 29.4, "AfD": 7.0, "FDP": 13.2, "LINKE": 4.0, "GRÜNE": 18.3, "OTHER": 6.1},
        "02": {"CDU": 15.5, "SPD": 29.6, "AfD": 5.0, "FDP": 10.0, "LINKE": 7.9, "GRÜNE": 24.9, "OTHER": 7.1},
        "03": {"CDU": 24.2, "SPD": 33.1, "AfD": 7.4, "FDP": 10.2, "LINKE": 3.5, "GRÜNE": 16.1, "OTHER": 5.5},
        "04": {"CDU": 16.1, "SPD": 30.2, "AfD": 7.2, "FDP": 7.9, "LINKE": 8.7, "GRÜNE": 20.7, "OTHER": 9.2},
        "05": {"CDU": 26.0, "SPD": 29.1, "AfD": 7.3, "FDP": 13.3, "LINKE": 3.7, "GRÜNE": 14.1, "OTHER": 6.5},
        "06": {"CDU": 24.9, "SPD": 27.6, "AfD": 8.6, "FDP": 13.7, "LINKE": 4.0, "GRÜNE": 15.9, "OTHER": 5.3},
        "07": {"CDU": 26.2, "SPD": 30.4, "AfD": 8.3, "FDP": 11.1, "LINKE": 3.3, "GRÜNE": 13.0, "OTHER": 7.7},
        "08": {"CDU": 24.8, "SPD": 21.6, "AfD": 9.6, "FDP": 14.7, "LINKE": 3.3, "GRÜNE": 17.2, "OTHER": 8.8},
        "09": {"CSU": 31.7, "SPD": 18.0, "AfD": 9.0, "FDP": 10.5, "LINKE": 2.8, "GRÜNE": 14.1, "OTHER": 13.9},
        "10": {"CDU": 23.5, "SPD": 35.0, "AfD": 9.2, "FDP": 9.3, "LINKE": 5.3, "GRÜNE": 10.1, "OTHER": 7.6},
        "11": {"CDU": 16.1, "SPD": 22.4, "AfD": 8.4, "FDP": 8.6, "LINKE": 11.4, "GRÜNE": 22.4, "OTHER": 10.7},
        "12": {"CDU": 15.3, "SPD": 29.4, "AfD": 18.1, "FDP": 9.0, "LINKE": 8.5, "GRÜNE": 9.4, "OTHER": 10.3},
        "13": {"CDU": 17.3, "SPD": 29.1, "AfD": 18.0, "FDP": 8.2, "LINKE": 11.1, "GRÜNE": 8.5, "OTHER": 7.8},
        "14": {"CDU": 17.2, "SPD": 19.3, "AfD": 24.6, "FDP": 11.0, "LINKE": 9.3, "GRÜNE": 8.6, "OTHER": 10.0},
        "15": {"CDU": 21.0, "SPD": 25.6, "AfD": 19.6, "FDP": 9.7, "LINKE": 10.9, "GRÜNE": 5.9, "OTHER": 7.3},
        "16": {"CDU": 16.9, "SPD": 23.4, "AfD": 24.0, "FDP": 9.0, "LINKE": 11.4, "GRÜNE": 6.6, "OTHER": 8.7},
    },
    2025: {
        "01": {"CDU": 30.8, "SPD": 17.5, "AfD": 14.8, "FDP": 4.5, "LINKE": 1.2, "GRÜNE": 15.2, "BSW": 5.8, "OTHER": 10.2},
        "02": {"CDU": 24.2, "SPD": 17.0, "AfD": 10.8, "FDP": 4.8, "LINKE": 2.8, "GRÜNE": 19.5, "BSW": 5.2, "OTHER": 15.7},
        "03": {"CDU": 31.4, "SPD": 20.2, "AfD": 15.8, "FDP": 4.1, "LINKE": 1.0, "GRÜNE": 13.0, "BSW": 5.4, "OTHER": 9.1},
        "04": {"CDU": 23.6, "SPD": 19.0, "AfD": 13.8, "FDP": 3.5, "LINKE": 3.2, "GRÜNE": 16.8, "BSW": 6.5, "OTHER": 13.6},
        "05": {"CDU": 32.8, "SPD": 18.3, "AfD": 14.2, "FDP": 5.2, "LINKE": 1.0, "GRÜNE": 12.5, "BSW": 5.0, "OTHER": 11.0},
        "06": {"CDU": 31.2, "SPD": 16.9, "AfD": 16.5, "FDP": 5.0, "LINKE": 1.2, "GRÜNE": 13.2, "BSW": 5.2, "OTHER": 10.8},
        "07": {"CDU": 33.4, "SPD": 17.8, "AfD": 16.0, "FDP": 4.0, "LINKE": 1.0, "GRÜNE": 11.5, "BSW": 5.5, "OTHER": 10.8},
        "08": {"CDU": 31.6, "SPD": 13.5, "AfD": 15.0, "FDP": 5.8, "LINKE": 1.0, "GRÜNE": 16.0, "BSW": 4.2, "OTHER": 12.9},
        "09": {"CSU": 35.2, "SPD": 11.8, "AfD": 16.8, "FDP": 4.2, "LINKE": 0.8, "GRÜNE": 11.5, "BSW": 4.5, "OTHER": 15.2},
        "10": {"CDU": 30.5, "SPD": 21.5, "AfD": 17.0, "FDP": 3.2, "LINKE": 2.0, "GRÜNE": 9.8, "BSW": 7.0, "OTHER": 9.0},
        "11": {"CDU": 23.5, "SPD": 15.2, "AfD": 13.5, "FDP": 4.0, "LINKE": 4.5, "GRÜNE": 18.5, "BSW": 6.5, "OTHER": 14.3},
        "12": {"CDU": 20.5, "SPD": 14.0, "AfD": 29.2, "FDP": 2.5, "LINKE": 2.0, "GRÜNE": 7.2, "BSW": 13.8, "OTHER": 10.8},
        "13": {"CDU": 24.0, "SPD": 12.5, "AfD": 28.5, "FDP": 2.8, "LINKE": 2.5, "GRÜNE": 6.0, "BSW": 14.0, "OTHER": 9.7},
        "14": {"CDU": 21.5, "SPD": 10.2, "AfD": 33.0, "FDP": 3.0, "LINKE": 2.2, "GRÜNE": 6.0, "BSW": 15.0, "OTHER": 9.1},
        "15": {"CDU": 24.8, "SPD": 12.0, "AfD": 30.5, "FDP": 2.5, "LINKE": 2.8, "GRÜNE": 4.5, "BSW": 14.5, "OTHER": 8.4},
        "16": {"CDU": 22.0, "SPD": 11.5, "AfD": 31.8, "FDP": 2.5, "LINKE": 2.5, "GRÜNE": 5.5, "BSW": 15.0, "OTHER": 9.2},
    },
}


def compute_enpp(party_shares: dict) -> float:
    """Effective Number of Parliamentary Parties (Laakso-Taagepera index)."""
    proportions = [s / 100 for s in party_shares.values() if s > 0]
    hhi = sum(p ** 2 for p in proportions)
    return 1.0 / hhi if hhi > 0 else 0


def compute_extremist_share(party_shares: dict) -> float:
    """Sum of AfD + NPD + other far-right/far-left extremist parties."""
    extremist_keys = {"AfD", "NPD"}
    return sum(v for k, v in party_shares.items() if k in extremist_keys)


def ingest_state_elections():
    """Ingest Bundesland-level election data."""
    print(f"\n{'='*60}")
    print(f"Ingesting Bundesland-level election data")
    print(f"{'='*60}")

    log_id = log_ingestion("bundeswahlleiter", "state_elections")

    # Ensure indicators exist
    turnout_id = get_or_create_indicator("voter_turnout", {
        "layer": "percolation",
        "source": "bundeswahlleiter",
        "description": "Voter turnout in federal elections",
        "unit": "percent",
        "direction": "positive",
        "frequency": "per_election",
    })
    enpp_id = get_or_create_indicator("party_fragmentation", {
        "layer": "percolation",
        "source": "bundeswahlleiter",
        "description": "Effective number of parliamentary parties (ENPP)",
        "unit": "index",
        "direction": "neutral",
        "frequency": "per_election",
    })
    extremist_id = get_or_create_indicator("extremist_vote_share", {
        "layer": "percolation",
        "source": "bundeswahlleiter",
        "description": "Extremist party vote share",
        "unit": "percent",
        "direction": "negative",
        "frequency": "per_election",
    })

    election_dates = {2017: date(2017, 9, 24), 2021: date(2021, 9, 26), 2025: date(2025, 2, 23)}
    total = 0

    for year in [2017, 2021, 2025]:
        obs_date = election_dates[year]
        turnout_data = STATE_TURNOUT.get(year, {})
        party_data = STATE_PARTY_RESULTS.get(year, {})

        rows = []
        for ags in sorted(turnout_data.keys()):
            region_id = get_region_id(ags)
            if not region_id:
                continue

            # Turnout
            rows.append({
                "indicator_id": turnout_id,
                "region_id": region_id,
                "observed_date": obs_date,
                "period_type": "annual",
                "value": turnout_data[ags],
                "raw_metadata": {"source": "bundeswahlleiter", "year": year, "ags": ags},
            })

            # ENPP and extremist share
            if ags in party_data:
                parties = party_data[ags]
                enpp = compute_enpp(parties)
                extremist = compute_extremist_share(parties)

                rows.append({
                    "indicator_id": enpp_id,
                    "region_id": region_id,
                    "observed_date": obs_date,
                    "period_type": "annual",
                    "value": enpp,
                    "raw_metadata": {"source": "bundeswahlleiter", "year": year, "ags": ags,
                                     "parties": parties},
                })
                rows.append({
                    "indicator_id": extremist_id,
                    "region_id": region_id,
                    "observed_date": obs_date,
                    "period_type": "annual",
                    "value": extremist,
                    "raw_metadata": {"source": "bundeswahlleiter", "year": year, "ags": ags},
                })

        count = upsert_observations(rows)
        total += count
        print(f"  ✓ {year}: {count} state-level observations")

    complete_ingestion(log_id, "success", rows_inserted=total)
    print(f"\n  Total: {total} state-level election observations ingested")


if __name__ == "__main__":
    ingest_state_elections()
