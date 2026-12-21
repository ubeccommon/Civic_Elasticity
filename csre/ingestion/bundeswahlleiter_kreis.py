"""
Phase 2 - Bundestag election results per Kreis and per Land (2017, 2021, 2025).

Reads the official files "Ergebnisse nach kreisfreien Staedten und Landkreisen" of
Die Bundeswahlleiterin (dl-de/by-2-0) in official_data/btw/ and writes:

    ce_voter_turnout_btw   Kreise   turnout, ninth indicator of the published CEI
    voter_turnout          Laender  turnout
    party_fragmentation    Laender  effective number of parties, all lists counted separately
    extremist_vote_share   Laender  AfD second-vote share (historical key; context only, neutral)

The Land values are sums of the Kreise. Kreise follow the boundary of 31.12.2023:
Berlin is one Kreis (11100 + 11200 -> 11000), Eisenach belongs to the Wartburgkreis
(16056 -> 16063). All second votes of a Kreis must add up to its valid votes, and the
files must match their sha256; otherwise nothing is written.

Usage:
    python -m csre.ingestion.bundeswahlleiter_kreis --check   # read and check, no database
    python -m csre.ingestion.bundeswahlleiter_kreis
"""
import argparse
import csv
import hashlib
import re
import sys
from datetime import date
from pathlib import Path

BTW_DIR = Path(__file__).resolve().parents[2] / "official_data" / "btw"
SOURCE = "Die Bundeswahlleiterin, Ergebnisse nach kreisfreien Städten und Landkreisen"
ELECTIONS = {
    2017: ("btw2017kreis.csv", date(2017, 9, 24),
           "8be8c89b030334fd9155095c07018e13654b3395663d47b718e7e5c42c73bc86"),
    2021: ("btw2021kreis.csv", date(2021, 9, 26),
           "e77c150cf2b615e2a3900661d601a4faea4bcca1d36984801b5da93a684f7ede"),
    2025: ("btw2025kreis.csv", date(2025, 2, 23),
           "5a3fe4461cd6cfad585d0dc5495d8b022d3a05909cd95c6863c6498357fdbdf1"),
}
AGS_MERGE = {"11100": "11000", "11200": "11000", "16056": "16063"}

TURNOUT_KREIS = "ce_voter_turnout_btw"
INDICATORS = {
    TURNOUT_KREIS: {
        "layer": "elasticity", "source": "bundeswahlleiter", "unit": "percent", "direction": "positive",
        "frequency": "per_election", "description": "Turnout in Bundestag elections per Kreis"},
    "voter_turnout": {
        "layer": "percolation", "source": "bundeswahlleiter", "unit": "percent", "direction": "positive",
        "frequency": "per_election", "description": "Voter turnout in Bundestag elections"},
    "party_fragmentation": {
        "layer": "percolation", "source": "bundeswahlleiter", "unit": "index", "direction": "neutral",
        "frequency": "per_election",
        "description": "Effective Number of Parliamentary Parties (Laakso-Taagepera)"},
    "extremist_vote_share": {
        "layer": "percolation", "source": "bundeswahlleiter", "unit": "percent", "direction": "neutral",
        "frequency": "per_election", "description": "AfD second-vote share"},
}


def _number(text):
    digits = re.sub(r"\D", "", text or "")
    return int(digits) if digits else 0


def parse_kreis_file(path):
    """{ags: {"eligible", "voters", "valid", "parties": {name: second votes}}}"""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")          # file of 2017
    rows = list(csv.reader(text.splitlines(), delimiter=";"))
    top = next((i for i, r in enumerate(rows[:40]) if r and r[0].strip() == "Land"), None)
    if top is None:
        raise ValueError(f"{path}: header not found")
    head = [c.strip() for c in rows[top]]
    sub = [c.strip() for c in rows[top + 1]] + [""] * len(head)
    if not head[3].startswith("Wahlberechtigte") or not re.match("Wähl(er|ende)", head[4]):
        raise ValueError(f"{path}: unexpected columns {head[3:5]}")
    # second votes: "SPD - Zweitstimmen" (2025) or "SPD" above "Zweitstimmen" (2017, 2021)
    second = {}
    for j, name in enumerate(head):
        m = re.fullmatch(r"(.+) - Zweitstimmen", name)
        if m or sub[j] == "Zweitstimmen":
            second[m[1] if m else name] = j
    valid = [n for n in second if n.startswith("Gültige")]
    parties = [n for n in second if not re.match("(Ung|G)ültige", n)]
    if len(valid) != 1 or "AfD" not in parties:
        raise ValueError(f"{path}: second votes not recognised")

    out = {}
    for r in rows[top + 1:]:
        if len(r) <= max(second.values()) or not re.fullmatch(r"\d{4,5}", r[1].strip()):
            continue
        ags = r[1].strip().zfill(5)
        votes = {p: _number(r[second[p]]) for p in parties}
        n_valid = _number(r[second[valid[0]]])
        if sum(votes.values()) != n_valid:
            raise ValueError(f"{path}: {ags} second votes {sum(votes.values())}, valid {n_valid}")
        d = out.setdefault(AGS_MERGE.get(ags, ags),
                           {"eligible": 0, "voters": 0, "valid": 0, "parties": dict.fromkeys(parties, 0)})
        d["eligible"] += _number(r[3])
        d["voters"] += _number(r[4])
        d["valid"] += n_valid
        for p, v in votes.items():
            d["parties"][p] += v
    return out


def sum_laender(kreise):
    out = {}
    for ags, k in kreise.items():
        d = out.setdefault(ags[:2], {"eligible": 0, "voters": 0, "valid": 0, "parties": {}})
        for key in ("eligible", "voters", "valid"):
            d[key] += k[key]
        for p, v in k["parties"].items():
            d["parties"][p] = d["parties"].get(p, 0) + v
    return out


def turnout(d):
    return round(100.0 * d["voters"] / d["eligible"], 3)


def share(d, party):
    return round(100.0 * d["parties"][party] / d["valid"], 3)


def fragmentation(d):
    """Laakso-Taagepera index: 1 / sum of squared shares."""
    return round(1.0 / sum((v / d["valid"]) ** 2 for v in d["parties"].values()), 3)


def read_elections(folder=BTW_DIR):
    """{year: {ags: ...}} after checking file hash and the number of Kreise."""
    out = {}
    for year, (name, _, sha) in ELECTIONS.items():
        path = Path(folder) / name
        if not path.is_file():
            raise FileNotFoundError(f"{path} missing, see official_data/btw/README.md")
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(f"{path}: sha256 differs from the expected file")
        kreise = parse_kreis_file(path)
        if len(kreise) != 400 or len(sum_laender(kreise)) != 16:
            raise ValueError(f"{path}: {len(kreise)} Kreise instead of 400")
        out[year] = kreise
    return out


def print_summary(data):
    for year, kreise in data.items():
        t = [turnout(k) for k in kreise.values()]
        whole = sum_laender({"00" + a: k for a, k in kreise.items()})["00"]
        print(f"  ✓ {year}: {len(kreise)} Kreise, turnout {min(t):.1f}-{max(t):.1f} %; "
              f"Germany {turnout(whole):.2f} %, AfD {share(whole, 'AfD'):.2f} %")


def ingest_bundeswahlleiter_kreis(folder=BTW_DIR):
    """Write turnout per Kreis and the election indicators per Land. Returns the number of rows."""
    from utils.db import (get_connection, get_or_create_indicator, upsert_observations,
                          log_ingestion, complete_ingestion)
    print(f"\n{'=' * 60}\nCSRE Phase 2: Bundestag elections per Kreis and Land\n{'=' * 60}")
    data = read_elections(folder)
    print_summary(data)

    log_id = log_ingestion("bundeswahlleiter", TURNOUT_KREIS)
    try:
        ids = {key: get_or_create_indicator(key, meta) for key, meta in INDICATORS.items()}
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE dri.indicators SET direction = 'neutral' "
                        "WHERE indicator_key = 'extremist_vote_share' AND direction <> 'neutral'")
            cur.execute("SELECT level, ags_code, id FROM dri.regions WHERE level IN ('kreis', 'land')")
            regions = {(level, ags): rid for level, ags, rid in cur.fetchall()}
            conn.commit()
            cur.close()

        rows, missing = [], set()

        def add(key, level, ags, value, year, d):
            rid = regions.get((level, ags))
            if rid is None:
                missing.add(ags)
                return
            name, day, sha = ELECTIONS[year]
            rows.append({
                "indicator_id": ids[key], "region_id": rid, "observed_date": day, "period_type": "annual",
                "value": value,
                "raw_metadata": {"election": f"Bundestag {year}", "source": SOURCE, "licence": "dl-de/by-2-0",
                                 "file": name, "sha256": sha, "eligible": d["eligible"], "voters": d["voters"]}})

        for year, kreise in data.items():
            for ags, d in kreise.items():
                add(TURNOUT_KREIS, "kreis", ags, turnout(d), year, d)
            for ags, d in sum_laender(kreise).items():
                add("voter_turnout", "land", ags, turnout(d), year, d)
                add("party_fragmentation", "land", ags, fragmentation(d), year, d)
                add("extremist_vote_share", "land", ags, share(d, "AfD"), year, d)
        if missing:
            raise ValueError(f"{len(missing)} regions missing in dri.regions, e.g. {sorted(missing)[:5]}; "
                             "load the boundaries first (run_all.py --source geo_kreise)")
        count = upsert_observations(rows)
        complete_ingestion(log_id, "success", rows_inserted=count)
    except Exception as e:
        complete_ingestion(log_id, "error", error_message=str(e))
        raise
    print(f"  ✓ {len(rows)} observations written")
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bundestag elections per Kreis and Land")
    parser.add_argument("--dir", default=str(BTW_DIR), help="folder with the three official files")
    parser.add_argument("--check", action="store_true", help="read and check the files, no database")
    args = parser.parse_args()
    if args.check:
        print_summary(read_elections(args.dir))
    else:
        ingest_bundeswahlleiter_kreis(args.dir)
    sys.exit(0)
