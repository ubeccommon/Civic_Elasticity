"""
Turnout per Kreis in Bundestag, European and Landtag elections since 1990 (roadmap step 2):
dri.turnout_election and dri.turnout_panel.

Source: GERDA, the German Election Database (Heddesheimer, Hilbig, Sichart and Wiedemann 2025,
doi:10.1038/s41597-025-04811-5), https://github.com/awiedem/german_election_data, commit 5d042a48. The files
are not part of this repository. Put them into data/gerda/ or set GERDA_DIR:

    federal_cty_harm.csv     Bundestag per Kreis         CC BY 4.0
    european_muni_harm.csv   European per Gemeinde       internal use only until the licence is clear
    state_harm_23.csv        Landtag per Gemeinde        internal use only until the licence is clear

Each file must match its sha256. Only eligible persons and voters are read, no votes for parties.

- All years are on the same 400 Kreise. Gemeinden are added up to the Kreis.
- Every election is compared with the official result in official_data/elections/official_totals.csv.
- An election or Kreis that is incomplete at the source stays in the table with counted = false.
- The CEI does not use these tables. Differences between Kreise are not causes.

Usage:
    psql -v ON_ERROR_STOP=1 -f sql/011_turnout_panel.sql     # once, on an existing database
    python -m csre.ingestion.turnout_panel --files           # read and check the files, no database
    python -m csre.ingestion.turnout_panel                   # rebuild both tables
    python -m csre.ingestion.turnout_panel --check           # compare the stored tables with the files
"""
import argparse
import csv
import hashlib
import math
import os
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOTALS_FILE = ROOT / "official_data" / "elections" / "official_totals.csv"
FILES = {   # election type: (file, column with the regional code, sha256)
    "btw": ("federal_cty_harm.csv", "county_code",
            "2f9870b10def0f369c6ccd8f35d2d951596a595fc062cee54b1ec6f81c62af3f"),
    "eu": ("european_muni_harm.csv", "ags",
           "673651b3d1c4a9867ec9176bada6da4c8ee3f6145ba1dcff2dda0698d07fbb1a"),
    "ltw": ("state_harm_23.csv", "ags",
            "7a9d350016ce373d92113dcde62b51dfb0957884423dccef3b758cf284742ccc"),
}
PUBLISHABLE = {"btw"}
FIRST_DATE = date(1990, 1, 1)
N_KREISE = 400
TOLERANCE = 0.005            # sum of the Kreise against the official result
KREIS_TOLERANCE = 0.06       # electorate of a Kreis against the Bundestag elections, see electorate_gaps()

NO_ELECTORATE = "The source has voters but no eligible persons."
NO_VALUES = "The source has neither eligible persons nor voters."
NOT_IN_SOURCE = "Not in the source."
# Incomplete at the source although both columns are filled. check() stops if one of these is complete after all.
INCOMPLETE = {
    "ltw_12_1990-10-14": "Voters incomplete: 64.7 % instead of 67.1 %, probably without postal votes.",
    "ltw_12_1994-09-11": "Voters incomplete: 71,001 fewer than the official result, probably without postal votes.",
    "ltw_12_1999-09-05": "51 of 413 Gemeinden missing; voters incomplete, probably without postal votes.",
    "ltw_13_1990-10-14": "Voters without postal votes: 62.2 % instead of 64.7 %.",
}
INCOMPLETE_KREISE = {
    ("ltw_14_2004-09-19", "14713"): "About 7 % of the eligible persons of Leipzig are missing.",
    ("ltw_14_2004-09-19", "14730"): "Schkeuditz and Taucha are missing, Rackwitz has half its eligible persons.",
}


@dataclass(frozen=True)
class Official:
    """One election with its official result."""
    type: str
    land: str | None
    day: date
    min_age: int
    eligible: int | None
    voters: int | None
    turnout: float | None        # percent

    @property
    def key(self) -> str:
        return f"{self.type}_{self.land}_{self.day}" if self.land else f"{self.type}_{self.day}"


@dataclass
class Row:
    """One Kreis in one election."""
    key: str
    ags: str
    eligible: int | None
    voters: int
    same_day: str = ""
    counted: bool = True
    reason: str = ""
    turnout: float | None = field(init=False)
    logit: float | None = field(init=False)

    def __post_init__(self):
        self.turnout = self.logit = None
        if self.eligible is None:
            return
        if not 0 < self.voters < self.eligible:
            raise ValueError(f"{self.key}, Kreis {self.ags}: {self.voters} voters, {self.eligible} eligible")
        self.turnout = 100 * self.voters / self.eligible
        self.logit = math.log(self.voters / (self.eligible - self.voters))


# ── Reading (no database) ───────────────────────────────────────────────────

def load_official(path: Path = TOTALS_FILE) -> dict[str, Official]:
    """Return {election_key: Official} for all elections since 1990."""
    with open(path, encoding="utf-8", newline="") as f:
        elections = [Official(r["type"], r["land"] or None, date.fromisoformat(r["date"]), int(r["min_age"]),
                              int(r["eligible"]) if r["eligible"] else None,
                              int(r["voters"]) if r["voters"] else None,
                              float(r["turnout_percent"]) if r["turnout_percent"] else None)
                     for r in csv.DictReader(f)]
    result = {e.key: e for e in elections}
    if len(result) != len(elections):
        raise ValueError(f"{path.name}: an election is listed twice")
    return result


def gerda_dir() -> Path:
    return Path(os.environ.get("GERDA_DIR") or ROOT / "data" / "gerda")


def check_files(folder: Path) -> None:
    """Raise ValueError if a file is missing or differs from the version this module was written for."""
    for name, _, expected in FILES.values():
        path = folder / name
        if not path.exists():
            raise ValueError(f"{path} not found, see the top of csre/ingestion/turnout_panel.py")
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            while block := f.read(1 << 20):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError(f"{path}: sha256 differs from the expected version")


def _count(text: str) -> float | None:
    return None if text in ("", "NA") else float(text)


def read_counts(path: Path, election_type: str, code_column: str) -> dict[tuple[str, str], tuple[int | None, int | None]]:
    """Add up one file to {(election_key, kreis): (eligible, voters)}.

    A Gemeinde counts only if it has both values. Where a whole Kreis has no eligible persons, the voters are kept
    and eligible is None; without voters too, both are None. Gemeinden without values are mostly those whose result
    the source reports with a neighbour.
    """
    both = defaultdict(lambda: [0.0, 0.0, 0])
    voters_only = defaultdict(float)
    seen = set()
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        head = next(reader)
        code, day, eligible, voters = (head.index(c) for c in
                                       (code_column, "election_date", "eligible_voters", "number_voters"))
        width = 5 if election_type == "btw" else 8
        for r in reader:
            if date.fromisoformat(r[day]) < FIRST_DATE:
                continue
            kreis = r[code].zfill(width)[:5]
            place = f"_{kreis[:2]}" if election_type == "ltw" else ""
            unit = (f"{election_type}{place}_{r[day]}", kreis)
            seen.add(unit)
            e, v = _count(r[eligible]), _count(r[voters])
            if e and v is not None:
                total = both[unit]
                total[0] += e
                total[1] += v
                total[2] += 1
            elif v:
                voters_only[unit] += v
    result = {}
    for unit in seen:
        if unit in both:
            result[unit] = (round(both[unit][0]), round(both[unit][1]))
        else:
            result[unit] = (None, round(voters_only[unit]) if unit in voters_only else None)
    return result


# ── Panel (no database) ─────────────────────────────────────────────────────

def same_day_types(election: Official, kreis: str, official: dict[str, Official]) -> str:
    """Types of the other elections held in the Kreis on the same day."""
    return ",".join(sorted(e.type for e in official.values()
                           if e.day == election.day and e.key != election.key and e.land in (None, kreis[:2])))


def build_rows(counts: dict, official: dict[str, Official]) -> list[Row]:
    """Turn the counts into rows, with flags. Raises ValueError for an election that is not in the register."""
    unknown = {key for key, _ in counts} - official.keys()
    if unknown:
        raise ValueError(f"not in {TOTALS_FILE.name}: {', '.join(sorted(unknown)[:5])}")
    rows = []
    for (key, kreis), (eligible, voters) in sorted(counts.items()):
        if voters is None:
            continue
        reason = (NO_ELECTORATE if eligible is None else
                  INCOMPLETE.get(key) or INCOMPLETE_KREISE.get((key, kreis), ""))
        rows.append(Row(key, kreis, eligible, voters, same_day_types(official[key], kreis, official),
                        counted=not reason, reason=reason))
    return rows


def summarise(rows: list[Row], counts: dict, official: dict[str, Official]) -> list[tuple]:
    """One row for dri.turnout_election per election in the register."""
    of_election = defaultdict(list)
    for r in rows:
        of_election[r.key].append(r)
    in_source = {key for key, _ in counts}
    result = []
    for key, e in sorted(official.items()):
        mine = of_election[key]
        counted = sum(r.counted for r in mine)
        if not mine:
            status, reason = "no_data", NO_VALUES if key in in_source else NOT_IN_SOURCE
        elif counted == len(mine):
            status, reason = "counted", ""
        else:
            status = "partly" if counted else "not_counted"
            reason = " ".join(dict.fromkeys(r.reason for r in mine if r.reason))
        eligible = [r.eligible for r in mine if r.eligible is not None]
        result.append((key, e.type, e.land, e.day, e.min_age, e.eligible, e.voters,
                       e.turnout if e.eligible is None else 100 * e.voters / e.eligible,
                       sum(eligible) if eligible else None, sum(r.voters for r in mine) if mine else None,
                       len(mine), counted, status, reason, e.type in PUBLISHABLE))
    return result


def agrees(sum_eligible: int, sum_voters: int, e: Official) -> bool:
    """Whether the sum of the Kreise equals the official result within TOLERANCE."""
    if e.eligible is None:
        return abs(100 * sum_voters / sum_eligible - e.turnout) < 0.1
    return max(abs(sum_eligible / e.eligible - 1), abs(sum_voters / e.voters - 1)) <= TOLERANCE


def electorate_gaps(rows: list[Row]) -> dict[tuple[str, str], float]:
    """Kreise whose electorate does not fit the Bundestag elections, {(election_key, kreis): deviation}.

    For every other election the electorate of a Kreis is divided by that of the Bundestag elections before and after,
    interpolated in time. The ratio must lie near the median of the Land, or a part of the Kreis is missing.
    """
    federal = defaultdict(list)
    for r in rows:
        if r.key.startswith("btw_"):
            federal[r.ags].append((date.fromisoformat(r.key[-10:]).toordinal(), r.eligible))
    ratios = defaultdict(dict)
    for r in rows:
        if r.key.startswith("btw_") or r.eligible is None or not federal[r.ags]:
            continue
        day, series = date.fromisoformat(r.key[-10:]).toordinal(), sorted(federal[r.ags])
        before = [p for p in series if p[0] <= day] or series[:1]
        after = [p for p in series if p[0] >= day] or series[-1:]
        (d0, e0), (d1, e1) = before[-1], after[0]
        expected = e0 if d0 == d1 else e0 + (e1 - e0) * (day - d0) / (d1 - d0)
        ratios[r.key, r.ags[:2]][r.ags] = r.eligible / expected
    gaps = {}
    for (key, _), ratio in ratios.items():
        middle = statistics.median(ratio.values())
        gaps.update({(key, ags): x / middle - 1 for ags, x in ratio.items() if abs(x / middle - 1) > KREIS_TOLERANCE})
    return gaps


def official_bundestag() -> dict[tuple[str, str], tuple[int, int]]:
    """Official results per Kreis in official_data/btw/, {(election_key, kreis): (eligible, voters)}."""
    from csre.ingestion.bundeswahlleiter_kreis import BTW_DIR, ELECTIONS, parse_kreis_file

    return {(f"btw_{day}", ags): (d["eligible"], d["voters"])
            for name, day, _ in ELECTIONS.values() for ags, d in parse_kreis_file(BTW_DIR / name).items()}


# Known differences to official_data/btw/: six Kreise of Thüringen exchanged Gemeinden after 2017 and GERDA moves
# them back in time; for Berlin 2021 the official file has the repeat election of 11.02.2024, GERDA the first one.
KNOWN_DIFFERENCES = {("btw_2017-09-24", k) for k in ("16054", "16063", "16066", "16070", "16072", "16073")} | {
    ("btw_2021-09-26", "11000")}


def check(rows: list[Row], official: dict[str, Official], kreis_results: dict,
          n_kreise: int = N_KREISE) -> list[tuple[str, bool, str]]:
    """Validation checks: [(name, passed, detail)]."""
    checks = []
    of_election = defaultdict(list)
    for r in rows:
        of_election[r.key].append(r)
    kreise = {r.ags for r in rows}
    in_land = defaultdict(set)
    for ags in kreise:
        in_land[ags[:2]].add(ags)

    wrong = [key for key, mine in of_election.items()
             if {r.ags for r in mine} != (in_land[official[key].land] if official[key].land else kreise)
             or len({r.ags for r in mine}) != len(mine)]
    checks.append((f"{n_kreise} Kreise, all of them in every election", len(kreise) == n_kreise and not wrong,
                   f"{len(kreise)} Kreise, {len(of_election)} elections" + (f"; {', '.join(wrong[:3])}" if wrong else "")))

    differ, exact, compared = [], 0, 0
    for key, mine in of_election.items():
        e = official[key]
        if any(r.eligible is None for r in mine):
            if sum(r.voters for r in mine) != e.voters:
                differ.append(key)
            continue
        total = sum(r.eligible for r in mine), sum(r.voters for r in mine)
        incomplete = key in INCOMPLETE or any(k == key for k, _ in INCOMPLETE_KREISE)
        if agrees(*total, e) == incomplete:
            differ.append(key)
        if not incomplete:
            compared += 1
            exact += total == (e.eligible, e.voters)
    checks.append(("Sum of the Kreise equals the official result", not differ,
                   f"{compared} elections within {TOLERANCE:.1%}, {exact} of them exactly"
                   + (f"; not: {', '.join(differ[:3])}" if differ else "")))

    gaps = {u for u, _ in electorate_gaps(rows).items() if u[0] not in INCOMPLETE}
    expected = {u for u in INCOMPLETE_KREISE if u[0] in of_election}
    checks.append(("Electorate fits the Bundestag elections", gaps == expected,
                   f"{len(gaps)} Kreise with a gap, {len(expected)} known"
                   + "".join(f"; {k} {a}" for k, a in sorted(gaps ^ expected)[:3])))

    values = {(r.key, r.ags): (r.eligible, r.voters) for r in rows}
    different = {u for u, v in kreis_results.items() if values.get(u) != v}
    checks.append(("Bundestag elections equal the official Kreis results", different <= KNOWN_DIFFERENCES,
                   f"{len(kreis_results) - len(different)} of {len(kreis_results)} exactly, "
                   f"{len(different & KNOWN_DIFFERENCES)} known differences"
                   + "".join(f"; {k} {a}" for k, a in sorted(different - KNOWN_DIFFERENCES)[:3])))

    flagged = [r for r in rows if not r.counted]
    checks.append(("Every row that does not count has a reason", all(r.reason for r in flagged),
                   f"{len(rows):,} rows, {len(rows) - len(flagged):,} counted"))
    return checks


def calculate(folder: Path | None = None) -> tuple[list[Row], list[tuple]]:
    """Read, calculate and check. Raises RuntimeError if a check fails."""
    folder = folder or gerda_dir()
    check_files(folder)
    official = load_official()
    counts = {}
    for kind, (name, column, _) in FILES.items():
        counts.update(read_counts(folder / name, kind, column))
    rows = build_rows(counts, official)
    checks = check(rows, official, official_bundestag())
    for name, passed, detail in checks:
        print(f"  {'✓' if passed else '✗'} {name}: {detail}")
    if not all(passed for _, passed, _ in checks):
        raise RuntimeError("turnout checks failed, nothing written")
    return rows, summarise(rows, counts, official)


# ── Database ────────────────────────────────────────────────────────────────

ELECTION_COLUMNS = ("election_key, election_type, land, election_date, min_age, official_eligible, official_voters, "
                    "official_turnout, sum_eligible, sum_voters, n_kreise, n_counted, status, reason, publishable")
PANEL_COLUMNS = "region_id, election_key, eligible, voters, turnout, logit, same_day, counted, reason"


def _panel_tuples(cur, rows: list[Row]) -> list[tuple]:
    """Rows for dri.turnout_panel. Raises RuntimeError if the Kreise of the database differ."""
    cur.execute("SELECT to_regclass('dri.turnout_panel') IS NOT NULL")
    if not cur.fetchone()[0]:
        raise RuntimeError("table missing, run: psql -v ON_ERROR_STOP=1 -f sql/011_turnout_panel.sql")
    cur.execute("SELECT ags_code, id FROM dri.regions WHERE level = 'kreis'")
    region = dict(cur.fetchall())
    different = region.keys() ^ {r.ags for r in rows}
    if different:
        raise RuntimeError(f"Kreise differ from dri.regions: {', '.join(sorted(different)[:5])}")
    return [(region[r.ags], r.key, r.eligible, r.voters, r.turnout, r.logit, r.same_day, r.counted, r.reason)
            for r in rows]


def load_turnout() -> int:
    """Rebuild both tables in one transaction. Returns the number of rows in the panel."""
    from psycopg2.extras import execute_values

    from utils.db import get_connection

    print("\nCSRE: turnout per Kreis and election")
    rows, elections = calculate()
    with get_connection() as conn:
        cur = conn.cursor()
        panel = _panel_tuples(cur, rows)
        cur.execute("DELETE FROM dri.turnout_panel")
        cur.execute("DELETE FROM dri.turnout_election")
        execute_values(cur, f"INSERT INTO dri.turnout_election ({ELECTION_COLUMNS}) VALUES %s", elections)
        execute_values(cur, f"INSERT INTO dri.turnout_panel ({PANEL_COLUMNS}) VALUES %s", panel, page_size=5000)
        conn.commit()
        cur.close()
    print(f"  ✓ {len(elections)} elections, {len(panel):,} rows written")
    return len(panel)


def check_turnout() -> bool:
    """Recalculate and compare with the stored tables. Writes nothing."""
    from utils.db import get_connection

    print("\nCSRE: check of the turnout panel")
    rows, elections = calculate()
    with get_connection() as conn:
        cur = conn.cursor()
        panel = _panel_tuples(cur, rows)
        cur.execute(f"SELECT {PANEL_COLUMNS} FROM dri.turnout_panel")
        stored = set(cur.fetchall())
        cur.execute(f"SELECT {ELECTION_COLUMNS} FROM dri.turnout_election")
        stored_elections = set(cur.fetchall())
        cur.close()
    n_panel, n_elections = len(stored ^ set(panel)), len(stored_elections ^ set(elections))
    ok = n_panel == n_elections == 0
    print(f"  {'✓' if ok else '✗'} Stored tables equal the calculation: {len(stored):,} rows, {n_panel} different; "
          f"{len(stored_elections)} elections, {n_elections} different")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Turnout per Kreis and election (dri.turnout_panel)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--files", action="store_true", help="read and check the files, no database")
    group.add_argument("--check", action="store_true", help="compare the stored tables with the files, write nothing")
    args = parser.parse_args()
    try:
        if args.files:
            calculate()
        elif args.check:
            return 0 if check_turnout() else 1
        else:
            load_turnout()
    except (RuntimeError, ValueError) as e:
        print(f"  ✗ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
