"""Tests of csre/ingestion/turnout_panel.py. No database and no GERDA files needed."""
import csv
import math
from datetime import date

import pytest

from csre.ingestion import turnout_panel as tp
from csre.ingestion.turnout_panel import Official, Row, build_rows, check, load_official, read_counts, summarise

BTW = ("2017-09-24", "2021-09-26", "2025-02-23")
KREISE = ("01001", "01002", "01003", "02000")


def official(land: str | None, day: str, eligible: int, voters: int, kind: str = "btw", min_age: int = 18) -> Official:
    return Official(kind, land, date.fromisoformat(day), min_age, eligible, voters, None)


def small_panel() -> tuple[dict, dict]:
    """Three Bundestag elections in four Kreise and one Landtag election in Land 01, on the day of the second."""
    counts = {(f"btw_{day}", k): (1000, 700 + 10 * i) for day in BTW for i, k in enumerate(KREISE)}
    counts |= {("ltw_01_2021-09-26", k): (1100, 600) for k in KREISE[:3]}
    register = [official(None, day, 4000, 2860) for day in BTW] + [official("01", "2021-09-26", 3300, 1800, "ltw", 16)]
    return counts, {e.key: e for e in register}


def write(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([header, *rows])
    return path


# ── Register of official results ──────────────────────────────────────

def test_register_is_complete_and_plausible():
    elections = load_official().values()
    assert [sum(e.type == t for e in elections) for t in ("btw", "eu", "ltw")] == [10, 7, 136]
    assert len({e.land for e in elections if e.land}) == 16
    for e in elections:
        turnout = e.turnout if e.eligible is None else 100 * e.voters / e.eligible
        assert 40 < turnout < 85, e.key


def test_minimum_age_never_rises_again():
    for land in {e.land for e in load_official().values() if e.land}:
        ages = [e.min_age for e in sorted(load_official().values(), key=lambda e: e.day) if e.land == land]
        assert ages == sorted(ages, reverse=True)
    assert sum(e.min_age == 16 for e in load_official().values()) == 16


def test_known_gaps_are_in_the_register():
    assert set(tp.INCOMPLETE) | {key for key, _ in tp.INCOMPLETE_KREISE} <= load_official().keys()


# ── Reading ───────────────────────────────────────────────────────────

def test_gemeinden_are_added_up(tmp_path):
    path = write(tmp_path / "f.csv", ["ags", "election_date", "number_voters", "eligible_voters"], [
        ["1001001", "2022-05-08", "50", "100"],          # leading zero lost in the file
        ["01001002", "2022-05-08", "30.0", "60"],
        ["01001003", "2022-05-08", "NA", "NA"],          # reported with a neighbour
        ["01001004", "2022-05-08", "9", "NA"],           # half a value does not count
        ["01002001", "2022-05-08", "70", "NA"],          # Kreis without eligible persons
        ["01003001", "2022-05-08", "", ""],              # Kreis without values
        ["01001001", "1987-09-13", "50", "100"]])        # before 1990
    key = "ltw_01_2022-05-08"
    assert read_counts(path, "ltw", "ags") == {(key, "01001"): (160, 80), (key, "01002"): (None, 70),
                                               (key, "01003"): (None, None)}


def test_nationwide_elections_have_one_key(tmp_path):
    path = write(tmp_path / "f.csv", ["county_code", "election_date", "number_voters", "eligible_voters"],
                 [["1001", "2021-09-26", "50", "100"], ["16077", "2021-09-26", "60", "100"]])
    assert read_counts(path, "btw", "county_code") == {("btw_2021-09-26", "01001"): (100, 50),
                                                       ("btw_2021-09-26", "16077"): (100, 60)}


def test_other_file_versions_are_refused(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        tp.check_files(tmp_path)
    for name, _, _ in tp.FILES.values():
        (tmp_path / name).write_text("ags\n")
    with pytest.raises(ValueError, match="sha256 differs"):
        tp.check_files(tmp_path)


# ── Rows ──────────────────────────────────────────────────────────────

def test_turnout_and_logit():
    r = Row("btw_2021-09-26", "01001", 1000, 750)
    assert r.turnout == 75 and r.logit == pytest.approx(math.log(3))
    empty = Row("btw_2021-09-26", "01001", None, 750)
    assert empty.turnout is None and empty.logit is None


@pytest.mark.parametrize("eligible,voters", [(100, 101), (100, 100), (100, 0)])
def test_impossible_turnout_stops_the_calculation(eligible, voters):
    with pytest.raises(ValueError, match="Kreis 01001"):
        Row("btw_2021-09-26", "01001", eligible, voters)


def test_same_day_is_flagged_only_where_both_elections_take_place():
    rows = build_rows(*small_panel())
    flags = {(r.key, r.ags): r.same_day for r in rows}
    assert flags["btw_2021-09-26", "01001"] == "ltw" and flags["ltw_01_2021-09-26", "01001"] == "btw"
    assert flags["btw_2021-09-26", "02000"] == "" and flags["btw_2017-09-24", "01001"] == ""


def test_voters_without_eligible_persons_do_not_count():
    counts, register = small_panel()
    counts["ltw_01_2021-09-26", "01001"] = (None, 600)
    counts["ltw_01_2021-09-26", "01002"] = (None, None)
    rows = [r for r in build_rows(counts, register) if r.key.startswith("ltw")]
    assert [(r.ags, r.counted) for r in rows] == [("01001", False), ("01003", True)]
    assert rows[0].reason == tp.NO_ELECTORATE


def test_election_that_is_not_in_the_register_stops_the_calculation():
    counts, register = small_panel()
    counts["ltw_01_2022-05-08", "01001"] = (100, 50)
    with pytest.raises(ValueError, match="ltw_01_2022-05-08"):
        build_rows(counts, register)


def test_summary_covers_every_election_of_the_register():
    counts, register = small_panel()
    missing = official("01", "1992-04-05", 100, 70, "ltw")
    register[missing.key] = missing
    summary = {s[0]: s for s in summarise(build_rows(counts, register), counts, register)}
    assert summary.keys() == register.keys()
    assert summary[missing.key][8:14] == (None, None, 0, 0, "no_data", tp.NOT_IN_SOURCE)
    assert summary["ltw_01_2021-09-26"][8:14] == (3300, 1800, 3, 3, "counted", "")
    assert [s[14] for s in summary.values()].count(True) == 3        # only the Bundestag elections


# ── Checks ────────────────────────────────────────────────────────────

def failed(counts, register, kreis_results=None) -> list[str]:
    return [name for name, passed, _ in check(build_rows(counts, register), register, kreis_results or {}, n_kreise=4)
            if not passed]


def test_checks_pass_on_a_complete_panel():
    counts, register = small_panel()
    assert failed(counts, register, {k: v for k, v in counts.items() if k[0].startswith("btw")}) == []


def test_checks_find_errors():
    counts, register = small_panel()
    without = {k: v for k, v in counts.items() if k != ("btw_2021-09-26", "02000")}
    assert "4 Kreise, all of them in every election" in failed(without, register)

    fewer = counts | {("ltw_01_2021-09-26", "01001"): (1000, 540)}
    assert "Sum of the Kreise equals the official result" in failed(fewer, register)
    assert "Electorate fits the Bundestag elections" in failed(fewer, register)

    assert failed(counts, register, {("btw_2021-09-26", "01001"): (1000, 701)}) == [
        "Bundestag elections equal the official Kreis results"]


def test_an_exclusion_must_be_needed(monkeypatch):
    """A complete election may not stay excluded, for example after an update of the source."""
    counts, register = small_panel()
    monkeypatch.setitem(tp.INCOMPLETE, "ltw_01_2021-09-26", "test")
    assert failed(counts, register) == ["Sum of the Kreise equals the official result"]


def test_electorate_is_interpolated_between_bundestag_elections():
    rows = [Row("btw_2017-09-24", k, 1000, 700) for k in KREISE[:3]]
    rows += [Row("btw_2021-09-26", k, 1200, 700) for k in KREISE[:3]]
    rows += [Row("ltw_01_2019-09-25", k, n, 500) for k, n in zip(KREISE[:3], (1100, 1100, 990), strict=True)]
    gaps = tp.electorate_gaps(rows)
    assert gaps == {("ltw_01_2019-09-25", "01003"): pytest.approx(-0.1)}
