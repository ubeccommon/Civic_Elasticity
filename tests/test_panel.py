"""
Tests for the Kreis panel on fixed scales. No database is needed:

    python -m pytest tests/
"""
import math
import statistics

import pytest

from csre.ingestion.phase1_proxies import PROXY_MAP
from csre.models.panel import (
    GDP,
    REF_YEAR,
    SPECS,
    back_transform,
    build_panel,
    check_rows,
    load_deflator,
    to_constant_prices,
    transform,
)
from ingestion.inkar import INKAR_INDICATORS

MIGRATION = "inkar_migration_balance"
FLAT = dict.fromkeys(range(1995, 2026), 100.0)      # no inflation


def small_panel(years=(2016, REF_YEAR, 2018), n: int = 4) -> list[tuple]:
    """n Kreise, all indicators, values that differ between Kreise and rise by 2 % a year."""
    return [(region, key, year, (10.0 + region) * 1.02 ** (year - REF_YEAR))
            for key in SPECS for region in range(n) for year in years]


def z_of(rows: list[tuple], key: str, year: int) -> list[float]:
    return [r[6] for r in rows if r[1] == key and r[2] == year]


# ── Indicators and deflator ───────────────────────────────────────────

def test_panel_covers_the_inkar_indicators_of_the_cei():
    assert set(SPECS) == set(INKAR_INDICATORS) == set(PROXY_MAP)


def test_deflator_file_covers_all_gdp_years():
    index = load_deflator()
    assert set(range(1995, 2024)) <= set(index)
    assert index[1995] == pytest.approx(74.2, abs=0.1)      # national currency; 77.4 would be the EUR series
    assert all(0.99 < index[y] / index[y - 1] < 1.08 for y in range(1996, 2026))


def test_constant_prices():
    assert to_constant_prices(50.0, 2020, load_deflator()) == 50.0
    assert to_constant_prices(20.0, 2000, {2000: 80.0}) == 25.0
    with pytest.raises(ValueError, match="no GDP deflator for 1990"):
        to_constant_prices(1.0, 1990, {2000: 80.0})


# ── Transforms ────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,value", [("identity", -31.5), ("log", 0.4), ("log", 195.8),
                                        ("logit", 1.05), ("logit", 99.8)])
def test_transform_can_be_undone(kind, value):
    value_t, clipped = transform(value, kind)
    assert not clipped
    assert back_transform(value_t, kind) == pytest.approx(value, rel=1e-12)


def test_share_of_100_percent_is_moved_to_the_limit():
    value_t, clipped = transform(100.0, "logit")
    assert clipped and back_transform(value_t, "logit") == pytest.approx(99.9)
    assert transform(0.0, "logit")[1]


@pytest.mark.parametrize("kind,value", [("log", 0.0), ("log", -1.0), ("logit", 100.1), ("logit", -0.1),
                                        ("identity", math.nan), ("sqrt", 1.0)])
def test_impossible_values_stop_the_calculation(kind, value):
    with pytest.raises(ValueError):
        transform(value, kind)


# ── Panel ─────────────────────────────────────────────────────────────

def test_reference_year_has_mean_0_and_sd_1():
    rows, _ = build_panel(small_panel(), set(), FLAT)
    for key in SPECS:
        z = z_of(rows, key, REF_YEAR)
        assert statistics.fmean(z) == pytest.approx(0, abs=1e-12)
        assert statistics.stdev(z) == pytest.approx(1)


def test_a_common_change_is_visible():
    """The reason for the panel: if all Kreise rise alike, ranks stay the same and z rises."""
    rows, _ = build_panel(small_panel(), set(), FLAT)
    for key in SPECS:
        before, after = z_of(rows, key, 2016), z_of(rows, key, 2018)
        assert sorted(range(4), key=before.__getitem__) == sorted(range(4), key=after.__getitem__)
        assert all(b < a for b, a in zip(before, after, strict=True))


def test_later_years_do_not_change_earlier_values():
    short, _ = build_panel(small_panel((2016, REF_YEAR)), set(), FLAT)
    long, _ = build_panel(small_panel((2016, REF_YEAR, 2018, 2019)), set(), FLAT)
    assert set(short) <= set(long)


def test_inflation_alone_does_not_raise_gdp():
    deflator = {2016: 98.0, REF_YEAR: 100.0, 2018: 105.0}
    obs = [(region, GDP, year, (30.0 + region) * deflator[year] / 100) for region in range(4) for year in deflator]
    rows, _ = build_panel(obs, set(), deflator)
    assert z_of(rows, GDP, 2018) == pytest.approx(z_of(rows, GDP, 2016))


def test_only_gdp_is_deflated():
    rows, _ = build_panel(small_panel(), set(), dict.fromkeys(FLAT, 50.0))
    assert all((r[4] == r[3]) == (r[1] != GDP) for r in rows)


def test_missing_years_stay_missing():
    obs = [o for o in small_panel() if not (o[1] == "inkar_broadband" and o[2] == 2018)]
    rows, _ = build_panel(obs, set(), FLAT)
    assert len(rows) == len(obs) and z_of(rows, "inkar_broadband", 2018) == []


def test_excluded_kreis_is_kept_but_does_not_move_the_scale():
    obs = small_panel()
    extreme = [(r, k, y, -250.0 if (r, k) == (0, MIGRATION) else v) for r, k, y, v in obs]
    rows, scales = build_panel(extreme, {(0, MIGRATION)}, FLAT)
    _, without = build_panel([o for o in obs if (o[0], o[1]) != (0, MIGRATION)], set(), FLAT)
    assert scales[MIGRATION] == without[MIGRATION]
    assert {r[2] for r in rows if not r[7]} == {2016, REF_YEAR, 2018}
    assert all(r[:2] == (0, MIGRATION) for r in rows if not r[7])


def test_no_reference_year_stops_the_calculation():
    with pytest.raises(ValueError, match="no usable reference values"):
        build_panel(small_panel((2015, 2016)), set(), FLAT)


# ── Checks ────────────────────────────────────────────────────────────

def failed(rows, excluded=frozenset()) -> list[str]:
    return [name for name, passed, _ in check_rows(rows, set(excluded), n_kreise=4) if not passed]


def test_checks_pass_on_a_complete_panel():
    excluded = {(0, MIGRATION)}
    rows, _ = build_panel(small_panel(), excluded, FLAT)
    assert failed(rows, excluded) == []


def test_checks_find_errors():
    rows, _ = build_panel(small_panel(), set(), FLAT)
    assert failed(rows[1:]) and "4 Kreise in every indicator-year" in failed(rows[1:])
    assert "One row per Kreis, indicator and year" in failed(rows + rows[:1])
    assert "All eight indicators" in failed([r for r in rows if r[1] != GDP])
    assert "Values that do not count" in failed(rows, {(0, MIGRATION)})
    shifted = [(*r[:6], r[6] + 0.1, *r[7:]) for r in rows]
    assert failed(shifted) == ["2017: mean 0 and standard deviation 1"]
