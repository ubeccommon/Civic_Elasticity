"""Tests of csre/models/shock.py. No database needed."""
import numpy as np
import pytest

from csre.models import shock as sh
from csre.models.shock import INDICATORS, SHOCKS, Panel, measures, ordinary_periods, share_above

UNEMPLOYMENT, GDP = INDICATORS
CRISIS, COVID = SHOCKS
KREISE = tuple(f"{land:02d}{i:03d}" for land in range(1, 17) for i in range(5))
N = len(KREISE)


def panel(indicator=GDP, own=0.03, hit=None, trend=0.01, seed=1) -> Panel:
    """Random walks; hit: {year: change of the logarithm or logit per Kreis}."""
    rng = np.random.default_rng(seed)
    years = tuple(range(indicator.first_year, 2024 if indicator is UNEMPLOYMENT else 2023))
    steps = rng.normal(trend, own, (len(years), N))
    for year, x in (hit or {}).items():
        steps[years.index(year)] += x
    start = np.linspace(-3, -1.5, N) if indicator is UNEMPLOYMENT else np.linspace(3, 4, N)
    x = rng.permutation(start) + steps.cumsum(axis=0)
    value = 100 / (1 + np.exp(-x)) if indicator is UNEMPLOYMENT else np.exp(x)
    density = np.exp(rng.normal(5.5, 1, N))
    return Panel(indicator, years, KREISE, value, 100 * x, {2008: density, 2019: density * 1.02})


def turnout(seed=5) -> dict[int, np.ndarray]:
    rng = np.random.default_rng(seed)
    return {y: rng.normal(100, 20, N) for y in (2005, 2009, 2013, 2017, 2021, 2025)}


def row(rows, *start):
    found = [r for r in rows if r[:len(start)] == start]
    assert len(found) == 1
    return found[0]


# ── Measures ──────────────────────────────────────────────────────────

def test_negative_is_worse_for_both_indicators():
    for indicator, step in ((GDP, -0.2), (UNEMPLOYMENT, 0.2)):
        p = panel(indicator, own=0.001, hit={2009: step})
        assert measures(p, 2008, 2009)["response"].mean() < -15


def test_adjusted_does_not_depend_on_the_level():
    p = panel(own=0.0, trend=0.0)
    level = (np.log(p.at(2008, "value")) - 3.5) * 0.3
    hit = panel(own=0.0, trend=0.0, hit={2009: level})
    m = measures(hit, 2008, 2009)
    assert np.abs(m["relative"]).max() > 5 and np.abs(m["adjusted"]).max() < 0.2


def test_controls_use_only_the_state_before_the_shock():
    a, b = panel(hit={2009: 0.0}), panel(hit={2009: -0.3})
    assert np.array_equal(sh.controls(a, 2008), sh.controls(b, 2008))


# ── Ordinary years ────────────────────────────────────────────────────

def test_ordinary_periods_never_touch_a_shock():
    p = panel()
    for length in range(1, 9):
        for before, year in ordinary_periods(p, length):
            assert year - before == length and not sh.DISTURBED & set(range(before + 1, year + 1))
    assert (2008, 2009) not in ordinary_periods(p, 1) and (2012, 2013) in ordinary_periods(p, 1)
    assert ordinary_periods(p, 1, sh.RECENT) == [(y, y + 1) for y in range(2012, 2019)]
    assert ordinary_periods(panel(UNEMPLOYMENT), 8) == []


def test_share_is_0_without_a_shock_and_high_with_one():
    rng = np.random.default_rng(3)
    quiet = [share_above(panel(seed=s), CRISIS, 2009, "adjusted")[0] for s in range(20)]
    loud = [share_above(panel(seed=s, hit={2009: rng.normal(0, 0.09, N)}), CRISIS, 2009, "adjusted")[0] for s in range(20)]
    assert np.mean(quiet) < 0.15
    assert np.mean(loud) == pytest.approx(0.9, abs=0.05)              # 0.09 ** 2 / (0.09 ** 2 + 0.03 ** 2)


# ── Estimates per Kreis ───────────────────────────────────────────────

def test_estimates_are_better_than_the_measured_values():
    rng, raw, pulled, inside = np.random.default_rng(4), [], [], []
    for seed in range(40):
        true = rng.normal(0, 0.03, N)
        p = panel(seed=seed, hit={2009: true})
        z = sh.controls(p, 2008)
        true = 100 * (true - z @ np.linalg.lstsq(z, true, rcond=None)[0])
        rows = [r for r in sh.kreis_rows(p, CRISIS) if r[3] == 2009]
        measured, estimate, low, high = (np.array([r[i] for r in rows]) for i in (7, 8, 9, 10))
        raw.append(np.mean((measured - true) ** 2))
        pulled.append(np.mean((estimate - true) ** 2))
        inside.append(np.mean((low <= true) & (true <= high)))
    assert np.mean(pulled) < 0.7 * np.mean(raw)
    assert 0.78 < np.mean(inside) < 0.95                              # 80 % or somewhat more: the wide choice


def test_a_share_of_0_keeps_an_interval():
    rows = [r for r in sh.kreis_rows(panel(own=0.05, hit={2009: 0.0}, seed=2), CRISIS) if r[3] == 2009]
    assert all(r[10] >= r[9] for r in rows)


def test_years_that_do_not_measure_the_shock_are_marked():
    rows = sh.kreis_rows(panel(UNEMPLOYMENT), COVID)
    assert {r[3]: r[11] for r in rows} == {2020: True, 2021: True, 2022: False, 2023: False}
    assert all(bool(r[12]) != r[11] for r in rows)
    assert all(r[11] for r in sh.kreis_rows(panel(GDP), COVID))


# ── Areas and outcomes ────────────────────────────────────────────────

def test_one_land_that_is_hit_harder_stands_out():
    extra = np.array([-0.2 if k[:2] == "05" else 0.0 for k in KREISE])
    rows = [r for r in sh.area_rows(panel(own=0.02, hit={2009: extra}), CRISIS) if r[4] == 2009 and r[2] == "land"]
    assert max(rows, key=lambda r: abs(r[8]))[3] == "05" and row(rows, "crisis_2009", "gdp_real", "land", "05")[10]


def test_without_a_shock_few_laender_stand_out():
    out = [r[10] for seed in range(30) for r in sh.area_rows(panel(seed=seed), CRISIS) if r[4] == 2009 and r[2] == "land"]
    assert np.mean(out) == pytest.approx(0.05, abs=0.03)


def test_groups_cover_all_kreise():
    found = sh.areas(panel(), 2008)
    for start in ("gdp_real", "density"):
        assert sum(int(use.sum()) for kind, name, use in found if kind == "group" and name.startswith(start)) == N
    assert sum(int(use.sum()) for kind, name, use in found if name in ("East", "West")) == N


def test_recovery_on_known_values():
    p = panel(own=0.0, trend=0.0, hit={2009: -0.10, 2010: 0.04, 2011: 0.07, 2014: -0.3})
    _, _, _, _, n, first, against_trend, back, last, left, worse, recovered = row(
        sh.outcome_rows(p, CRISIS), "crisis_2009", "gdp_real", "germany")
    assert first == pytest.approx(100 * (np.exp(-0.10) - 1)) and against_trend == pytest.approx(first)
    assert (back, last, n, worse, recovered) == (2011, 2016, N, N, N)
    assert left == pytest.approx(100 * (np.exp(-0.29) - 1))


def test_recovery_ends_with_the_last_year_that_counts():
    p = panel(UNEMPLOYMENT, own=0.0, trend=0.0, hit={2020: 0.2, 2022: -0.5})
    r = row(sh.outcome_rows(p, COVID), "covid_2020", "unemployment", "germany")
    assert r[7] is None and r[8] == 2021 and r[11] == 0                # back in 2022, but that year does not count


# ── Tests and checks ──────────────────────────────────────────────────

def test_a_response_that_repeats_is_found():
    trait = np.random.default_rng(6).normal(0, 0.08, N)
    same = sh.test_rows([panel(hit={2009: trait, 2020: trait})], turnout())
    none = sh.test_rows([panel(hit={2009: trait, 2020: np.random.default_rng(7).permutation(trait)})], turnout())
    assert row(same, "repeats", "both", "gdp_real", "adjusted")[6] > 0.5
    assert row(none, "repeats", "both", "gdp_real", "adjusted")[6] < 0.2


def test_checks_pass_and_find_errors():
    panels = [panel(UNEMPLOYMENT), panel(GDP)]
    t = sh.calculate(panels, turnout())
    assert len(t.kreise) == 23 * N and len(t.tests) == 36
    assert all(passed for _, passed, _ in sh.check(t, panels, N))
    t.kreise[0] = (*t.kreise[0][:7], 50.0, *t.kreise[0][8:])
    assert [name for name, passed, _ in sh.check(t, panels, N) if not passed] == ["Relative and adjusted responses have mean 0"]
