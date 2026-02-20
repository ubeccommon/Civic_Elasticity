"""
Phase 2 — Bundeswahlleiterin Voter Turnout Ingestion.

Downloads Wahlkreis-level Bundestag election results from the
Bundeswahlleiterin open data portal, aggregates to Bundesland level,
and stores as elasticity-layer observations.

Note: The data is at Wahlkreis level (electoral districts), not at
Kreis (administrative district) level. Wahlkreise don't map 1:1 to
Kreise, so we aggregate to Bundesland level for now. A future phase
could add a Wahlkreis→Kreis crosswalk for finer granularity.

Domain change (2024): bundeswahlleiter.de → bundeswahlleiterin.de

Usage:
    python -m csre.ingestion.bundeswahlleiter_kreis
    python -m csre.ingestion.bundeswahlleiter_kreis --elections btw2025
"""
import csv
import re
import sys
import time
from datetime import date
from pathlib import Path
from collections import defaultdict

import requests

from utils.db import (
    get_connection, get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)

# ── Known Bundestag election CSV URLs (new bundeswahlleiterin.de format) ──

BUNDESTAG_ELECTIONS = {
    "btw2025": {
        "url": "https://www.bundeswahlleiterin.de/bundestagswahlen/2025/ergebnisse/opendata/btw25/csv/kerg.csv",
        "date": "2025-02-23",
        "encoding": "utf-8-sig",
        "vorperiode_date": "2021-09-26",  # BTW 2021 data embedded as Vorperiode
    },
}

# Land code → AGS code mapping (2-digit Land in kerg → 2-digit AGS)
LAND_AGS = {
    "01": "01",  # Schleswig-Holstein
    "02": "02",  # Hamburg
    "03": "03",  # Niedersachsen
    "04": "04",  # Bremen
    "05": "05",  # Nordrhein-Westfalen
    "06": "06",  # Hessen
    "07": "07",  # Rheinland-Pfalz
    "08": "08",  # Baden-Württemberg
    "09": "09",  # Bayern
    "10": "10",  # Saarland
    "11": "11",  # Berlin
    "12": "12",  # Brandenburg
    "13": "13",  # Mecklenburg-Vorpommern
    "14": "14",  # Sachsen
    "15": "15",  # Sachsen-Anhalt
    "16": "16",  # Thüringen
}

MANUAL_DIR = Path("data/turnout")


def download_csv(url: str, encoding: str = "latin-1") -> str | None:
    """Download a CSV from the Bundeswahlleiterin."""
    print(f"    Downloading: {url[:90]}...")
    try:
        resp = requests.get(url, timeout=60, allow_redirects=True)
        resp.raise_for_status()
        return resp.content.decode(encoding, errors="replace")
    except requests.RequestException as e:
        print(f"    ⚠ Download failed: {e}")
        return None


def parse_kerg_new_format(text: str, election_date: str,
                          extract_vorperiode: bool = False,
                          vorperiode_date: str | None = None) -> list[dict]:
    """
    Parse the new Bundeswahlleiterin kerg CSV format (2021+).

    Format:
        Lines 1-2: copyright/license
        Line 3: empty
        Line 4: election name
        Line 5: result status
        Line 6: main header (Nr;Gebiet;gehört zu;[Gewählt;]Wahlberechtigte;;;;Wählende;...)
        Line 7: sub-header (Erststimmen/Zweitstimmen)
        Line 8: sub-sub-header (Endgültig/Vorperiode)
        Data rows: 001;Name;LandCode;[Winner;]eligible_erst;eligible_prev;...;voters_erst;voters_prev;...

    The "Vorperiode" columns contain the previous election's data
    (e.g. BTW 2021 values in the BTW 2025 file).

    Returns per-Wahlkreis rows with turnout computed from Erststimmen.
    If extract_vorperiode=True, also returns rows for the previous election.
    """
    rows = []
    lines = text.strip().split("\n")

    # Find the main header line containing "Wahlberechtigte"
    header_idx = None
    for i, line in enumerate(lines):
        if "wahlberechtigte" in line.lower():
            header_idx = i
            break

    if header_idx is None:
        print("    ⚠ Could not find header row")
        return rows

    # Parse the header to find column positions
    header_parts = lines[header_idx].split(";")

    # Find key column indices
    eligible_col = None
    voters_col = None
    for j, h in enumerate(header_parts):
        h_clean = h.strip().lower()
        if "wahlberechtigte" in h_clean and eligible_col is None:
            eligible_col = j
        elif ("wählende" in h_clean or "wähler" in h_clean) and voters_col is None:
            voters_col = j

    if eligible_col is None or voters_col is None:
        print(f"    ⚠ Missing columns. Found headers: {header_parts[:12]}")
        return rows

    # Vorperiode columns are offset +1 from the main columns
    # Layout: Wahlberechtigte → [Erst_Endgültig, Erst_Vorperiode, Zweit_Endgültig, Zweit_Vorperiode]
    # Same for Wählende
    eligible_prev_col = eligible_col + 1
    voters_prev_col = voters_col + 1

    print(f"    Header at line {header_idx+1}: eligible={eligible_col}, voters={voters_col}")

    year = int(election_date[:4])

    # Skip to data rows (header + 2 sub-header rows)
    data_start = header_idx + 3

    for line in lines[data_start:]:
        parts = line.split(";")
        if len(parts) <= max(eligible_col, voters_col):
            continue

        nr = parts[0].strip()
        name = parts[1].strip()
        land_code = parts[2].strip()

        # Only want Wahlkreis rows (skip Bund=99, Land summaries)
        if not re.match(r"^\d{1,3}$", nr):
            continue
        if int(nr) < 1 or int(nr) > 400:
            continue
        if not land_code or not re.match(r"^\d{2}$", land_code):
            continue

        # --- Current election ---
        try:
            eligible_str = parts[eligible_col].strip()
            voters_str = parts[voters_col].strip()

            if eligible_str and voters_str and eligible_str != "0" and voters_str != "0":
                eligible = int(re.sub(r"\D", "", eligible_str))
                actual = int(re.sub(r"\D", "", voters_str))

                if eligible > 0 and actual > 0:
                    rows.append({
                        "wahlkreis_nr": nr,
                        "wahlkreis_name": name,
                        "land_code": land_code,
                        "year": year,
                        "election_date": election_date,
                        "eligible_voters": eligible,
                        "actual_voters": actual,
                        "turnout_pct": round(actual / eligible * 100, 2),
                    })
        except (ValueError, IndexError):
            pass

        # --- Vorperiode (previous election) ---
        if extract_vorperiode and vorperiode_date:
            try:
                ep_str = parts[eligible_prev_col].strip()
                vp_str = parts[voters_prev_col].strip()

                if ep_str and vp_str and ep_str != "0" and vp_str != "0":
                    ep = int(re.sub(r"\D", "", ep_str))
                    vp = int(re.sub(r"\D", "", vp_str))

                    if ep > 0 and vp > 0:
                        rows.append({
                            "wahlkreis_nr": nr,
                            "wahlkreis_name": name,
                            "land_code": land_code,
                            "year": int(vorperiode_date[:4]),
                            "election_date": vorperiode_date,
                            "eligible_voters": ep,
                            "actual_voters": vp,
                            "turnout_pct": round(vp / ep * 100, 2),
                        })
            except (ValueError, IndexError):
                pass

    n_current = sum(1 for r in rows if r["election_date"] == election_date)
    n_prev = len(rows) - n_current
    print(f"    Parsed {n_current} rows for {election_date}", end="")
    if n_prev:
        print(f" + {n_prev} Vorperiode rows for {vorperiode_date}")
    else:
        print()

    return rows


def aggregate_to_land(wahlkreis_rows: list[dict]) -> list[dict]:
    """
    Aggregate Wahlkreis-level turnout to Bundesland level.

    Computes Land-level turnout as total_voters / total_eligible
    (not the average of Wahlkreis turnout percentages).
    Groups by (land_code, election_date) to handle multiple elections.
    """
    by_key = defaultdict(lambda: {"eligible": 0, "actual": 0, "count": 0})

    for r in wahlkreis_rows:
        key = (r["land_code"], r["election_date"])
        by_key[key]["eligible"] += r["eligible_voters"]
        by_key[key]["actual"] += r["actual_voters"]
        by_key[key]["count"] += 1
        by_key[key]["year"] = r["year"]

    result = []
    for (land_code, election_date), data in sorted(by_key.items()):
        if data["eligible"] > 0:
            turnout = round(data["actual"] / data["eligible"] * 100, 2)
            ags = LAND_AGS.get(land_code, land_code)
            result.append({
                "ags": ags,
                "year": data["year"],
                "election_date": election_date,
                "eligible_voters": data["eligible"],
                "actual_voters": data["actual"],
                "turnout_pct": turnout,
                "n_wahlkreise": data["count"],
            })

    n_elections = len(set(r["election_date"] for r in result))
    print(f"    Aggregated to {len(result)} Land-level values across {n_elections} election(s)")
    return result


def load_manual_csvs() -> list[dict]:
    """Load manually prepared turnout CSVs from data/turnout/."""
    rows = []
    if not MANUAL_DIR.exists():
        return rows

    for csv_path in sorted(MANUAL_DIR.glob("*.csv")):
        print(f"    Loading manual CSV: {csv_path}")
        with open(csv_path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for r in reader:
                try:
                    turnout = float(r["turnout_pct"]) if r.get("turnout_pct") else None
                    if turnout is None:
                        continue
                    rows.append({
                        "ags":             r["ags"].strip(),
                        "year":            int(r["election_date"][:4]),
                        "election_date":   r["election_date"].strip(),
                        "eligible_voters": int(r.get("eligible_voters", 0)) or None,
                        "actual_voters":   int(r.get("actual_voters", 0)) or None,
                        "turnout_pct":     turnout,
                    })
                except (KeyError, ValueError):
                    continue

    if rows:
        print(f"    Loaded {len(rows)} manual turnout rows")
    return rows


def ingest_bundeswahlleiter_kreis(elections: list[str] | None = None):
    """
    Ingest Bundestag voter turnout into the elasticity layer.

    Downloads Wahlkreis-level data, aggregates to Bundesland level,
    and stores in dri.observations with layer='elasticity'.
    """
    print(f"\n{'='*60}")
    print(f"CSRE Phase 2: Bundeswahlleiterin turnout")
    print(f"{'='*60}\n")

    log_id = log_ingestion("bundeswahlleiter", "ce_voter_turnout_btw")

    # Register indicator
    indicator_id = get_or_create_indicator("ce_voter_turnout_btw", {
        "layer": "elasticity",
        "source": "bundeswahlleiter",
        "description": "Bundestag voter turnout (Land-level, normative renegotiation)",
        "unit": "percent",
        "direction": "positive",
        "frequency": "per_election",
    })

    # Register dimension mapping
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO dri.elasticity_dimension_map (indicator_key, dimension, notes)
            VALUES ('ce_voter_turnout_btw', 'norm_renego',
                    'Bundestag election turnout, aggregated from Wahlkreis to Land level')
            ON CONFLICT (indicator_key) DO UPDATE SET
                dimension = EXCLUDED.dimension,
                notes = EXCLUDED.notes
        """)
        conn.commit()
        cur.close()

    # Collect turnout data
    all_land_turnout = []

    targets = elections or list(BUNDESTAG_ELECTIONS.keys())
    for key in targets:
        if key not in BUNDESTAG_ELECTIONS:
            print(f"  ⚠ Unknown election key: {key}")
            continue

        meta = BUNDESTAG_ELECTIONS[key]
        text = download_csv(meta["url"], meta.get("encoding", "latin-1"))

        if text:
            wk_rows = parse_kerg_new_format(
                text,
                election_date=meta["date"],
                extract_vorperiode=bool(meta.get("vorperiode_date")),
                vorperiode_date=meta.get("vorperiode_date"),
            )
            if wk_rows:
                land_rows = aggregate_to_land(wk_rows)
                all_land_turnout.extend(land_rows)
            else:
                print(f"    ⚠ No parseable rows from {key}")
        else:
            print(f"  ⚠ {key} download failed")

        time.sleep(1)

    # Load manual CSVs as fallback
    manual = load_manual_csvs()
    all_land_turnout.extend(manual)

    if not all_land_turnout:
        print("  ⚠ No turnout data to ingest")
        complete_ingestion(log_id, "error", error_message="No data")
        return 0

    # Build observation rows
    upsert_rows = []
    for t in all_land_turnout:
        ags = t["ags"]
        region_id = get_region_id(ags)
        if region_id is None:
            print(f"    ⚠ No region for AGS {ags}, skipping")
            continue

        upsert_rows.append({
            "indicator_id": indicator_id,
            "region_id": region_id,
            "observed_date": date.fromisoformat(t["election_date"]),
            "period_type": "annual",
            "value": t["turnout_pct"],
            "raw_metadata": {
                "eligible_voters": t.get("eligible_voters"),
                "actual_voters": t.get("actual_voters"),
                "n_wahlkreise": t.get("n_wahlkreise"),
                "aggregation": "land_level",
            },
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

    n_elections = len(set(t["election_date"] for t in all_land_turnout))
    print(f"\n  ✓ {count} turnout observations across {n_elections} election(s)")
    print(f"    Level: Bundesland (aggregated from Wahlkreis)")
    print(f"    Elections: {', '.join(targets)}")
    return count


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--elections", nargs="*")
    args = parser.parse_args()
    ingest_bundeswahlleiter_kreis(args.elections)
