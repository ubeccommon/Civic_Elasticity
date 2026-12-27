"""Tests of csre/models/backtest.py. No database needed."""
import math
from datetime import date

import numpy as np
import pytest
from scipy.stats import norm

from csre.models import backtest as bt
from csre.models.backtest import (
    BASELINES,
    TARGETS,
    Past,
    Series,
    backtest,
    election_series,
    verdict,
    wins_needed,
    yearly_series,
)

KREISE = tuple(f"{land:02d}{i:03d}" for land in (1, 2, 3) for i in range(4))
YEAR = TARGETS["unemployment"]


def series(values: np.ndarray, first: int = 2005) -> list[Series]:
    """One national series with a value per year."""
    n = len(values)
    return [Series("DE", tuple(date(first + i, 12, 31) for i in range(n)), KREISE, np.asarray(values, float), np.zeros(n))]


def noise(years: int = 12, common: float = 0.2, own: float = 0.05, seed: int = 1) -> np.ndarray:
    """Random walks with a part that all Kreise share."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(0, common, (years, 1)) + rng.normal(0, own, (years, len(KREISE)))
    return -2 + np.linspace(-0.5, 0.5, len(KREISE)) + steps.cumsum(axis=0)


def pick(rows, method, horizon=1):
    return [r for r in rows if r["method"] == method and r["horizon"] == horizon]


# ── No look into the future ───────────────────────────────────────────

def test_a_method_sees_nothing_after_the_origin():
    data, seen = series(noise()), []

    def spy(past: Past):
        assert all(s.dates[-1] == past.current.dates[-1] for s in past.series)
        assert all(len(s.values) == len(s.dates) == len(s.offset) for s in past.series)
        seen.append(past.current.dates[-1])
        past.current.values[:] = 99                       # a copy: this must not reach the data
        return np.zeros(len(KREISE))

    rows = backtest(YEAR, data, {"spy": spy})
    assert {r["origin"] for r in rows} <= set(seen)
    assert np.array_equal(data[0].values, noise())
    assert all((r["target_date"].year - r["origin"].year) == r["horizon"] for r in rows)


def test_later_values_do_not_change_earlier_forecasts():
    a, b = noise(), noise()
    b[8:] += 5
    for x, y in zip(backtest(YEAR, series(a)), backtest(YEAR, series(b)), strict=True):
        if x["origin"].year < 2005 + 8:
            assert np.array_equal(x["point"], y["point"])
            assert x["lower"] is None or np.array_equal(x["lower"], y["lower"])


def test_the_check_finds_a_leak(monkeypatch):
    data = {key: series(noise(), 1995) for key in TARGETS}
    rows, _ = bt.calculate(data)
    assert all(passed for _, passed, _ in bt.check(rows, data, n_kreise=len(KREISE)))
    # the last value of the whole series instead of the last value at the origin
    monkeypatch.setitem(BASELINES, "last", lambda past: LEAK[past.series[0].values.shape[1]][-1])
    LEAK = {len(KREISE): data["unemployment"][0].values}
    real = bt.backtest

    def leaking(target, changed, models=None):
        LEAK[len(KREISE)] = changed[0].values
        return real(target, changed, models)

    monkeypatch.setattr(bt, "backtest", leaking)
    rows, _ = bt.calculate(data)
    failed = [name for name, passed, _ in bt.check(rows, data, n_kreise=len(KREISE)) if not passed]
    assert failed == ["Later values do not change earlier forecasts"]


# ── Baselines ─────────────────────────────────────────────────────────

def test_baselines_on_known_values():
    x = np.array([[0.0, 1.0], [0.5, 1.0], [1.0, 1.5]])
    s = Series("DE", tuple(date(2020 + i, 12, 31) for i in range(3)), ("01001", "02001"), x, np.zeros(3))
    past = Past((s,), s, 1)
    assert BASELINES["last"](past).tolist() == [1.0, 1.5]
    assert BASELINES["mean"](past) == pytest.approx([0.5, 3.5 / 3])
    assert BASELINES["drift"](past) == pytest.approx([1.375, 1.875])         # mean change: (0.5 + 0 + 0.5 + 0.5) / 4
    assert BASELINES["same"](past).tolist() == [0.0, 0.0]


def test_ar1_finds_the_two_parameters():
    x = [np.linspace(-1, 1, len(KREISE))]
    for _ in range(5):
        x.append(0.3 + 0.8 * x[-1])
    s = series(np.array(x))[0]
    assert BASELINES["ar1"](Past((s,), s, 1)) == pytest.approx(0.3 + 0.8 * x[-1])
    assert BASELINES["ar1"](Past((s,), s, 2)) == pytest.approx(0.3 + 0.8 * (0.3 + 0.8 * x[-1]))
    assert BASELINES["ar1"](Past((s.until(s.dates[0]),), s, 1)) is None


def test_a_land_that_is_left_out_has_no_influence():
    a, b = noise(), noise()
    b[:, :4] = b[:, :4] * 3 + 7                                              # Land 01
    fits = [BASELINES["ar1"](Past(tuple(series(x)), series(a)[0], 1, "01")) for x in (a, b)]
    assert np.array_equal(*fits)
    assert not np.allclose(BASELINES["ar1"](Past(tuple(series(b)), series(a)[0], 1)), fits[0])


# ── Scores and intervals ──────────────────────────────────────────────

def test_errors_are_in_the_unit_of_the_target():
    logit = np.log(0.1 / 0.9), np.log(0.2 / 0.8)
    x = np.array([[logit[0]] * len(KREISE)] * 5 + [[logit[1]] * len(KREISE)])
    x += np.linspace(0, 1e-9, len(KREISE))
    latest = pick(backtest(YEAR, series(x)), "last")[-1]
    assert latest["mae"] == pytest.approx(10) and latest["bias"] == pytest.approx(10)


def test_crps_equals_the_formula_for_a_normal_distribution():
    observed = np.array([-1.5, 0.0, 0.7])
    q = np.repeat(norm.ppf(bt.QUANTILES)[:, None], 3, axis=1)
    exact = observed * (2 * norm.cdf(observed) - 1) + 2 * norm.pdf(observed) - 1 / math.sqrt(math.pi)
    assert bt.crps(q, observed) == pytest.approx(exact, rel=0.01)


def test_intervals_need_two_earlier_errors_and_keep_their_promise():
    rows = pick(backtest(YEAR, series(noise())), "last")
    assert [r["lower"] is None for r in rows[:3]] == [True, True, False]
    coverage = [r["coverage80"] for seed in range(150)
                for r in pick(backtest(YEAR, series(noise(9, seed=seed))), "last") if r["coverage80"] is not None]
    assert np.mean(coverage) == pytest.approx(0.8, abs=0.05)


def test_all_methods_have_the_same_targets():
    rows = backtest(YEAR, series(noise()))
    for h in YEAR.horizons:
        assert len({tuple(r["target_date"] for r in pick(rows, m, h)) for m in YEAR.baselines}) == 1


def test_a_model_may_not_skip_targets_or_take_the_name_of_a_baseline():
    with pytest.raises(ValueError, match="no forecast where the baselines have one"):
        backtest(YEAR, series(noise()), {"lazy": lambda past: None if len(past.current.dates) < 6 else past.current.values[-1]})
    with pytest.raises(ValueError, match="name of a baseline"):
        backtest(YEAR, series(noise()), {"last": BASELINES["last"]})


# ── Does a model pass? ────────────────────────────────────────────────

def test_wins_needed():
    assert [wins_needed(n) for n in (3, 4, 5, 8, 17)] == [None, None, 5, 7, 13]


def test_verdict():
    truth = noise(16)
    data = series(truth)

    def oracle(past: Past):                                   # a good model: half of the way to the truth
        i = len(past.current.dates) - 1 + past.horizon
        return (past.current.values[-1] + truth[i]) / 2

    rows = backtest(YEAR, data, {"good": oracle, "copy": BASELINES["last"], "bad": lambda p: p.current.values[-1] + 1})
    good, copy, bad = (verdict(rows, "unemployment", 1, m) for m in ("good", "copy", "bad"))
    assert good["passed"] is True and good["skill"] > 0.3 and good["wins"] >= good["needed"]
    assert copy["passed"] is False and bad["passed"] is False and bad["skill"] < 0
    assert verdict(rows, "unemployment", 4, "good")["tests"] == 2             # 8 targets, every fourth
    assert verdict(rows, "unemployment", 4, "good")["passed"] is None


# ── Series ────────────────────────────────────────────────────────────

def test_an_election_without_values_ends_a_series():
    days = [date(y, 9, 1) for y in (1990, 1994, 1998, 2002)]
    kreise = [f"09{i:03d}" for i in range(6)]
    rows = [("09", d, k, 0.1 * i) for d in days if d != days[1] for i, k in enumerate(kreise)]
    first, second = election_series(rows, [("09", d) for d in days], relative=True)
    assert (first.name, len(first.dates)) == ("09", 1) and (second.name, second.dates) == ("09/2", tuple(days[2:]))
    assert second.values.mean(axis=1) == pytest.approx([0, 0]) and second.offset == pytest.approx([0.25, 0.25])


def test_small_laender_and_incomplete_kreise_are_left_out():
    days = [date(2004, 9, 1), date(2009, 9, 1)]
    rows = [("14", d, f"14{i:03d}", 0.1 * i) for d in days for i in range(8) if (d, i) != (days[0], 7)]
    rows += [("04", d, f"04{i:03d}", 0.1) for d in days for i in range(2)]
    result = election_series(rows, [(land, d) for land in ("04", "14") for d in days], relative=True)
    assert [(s.name, len(s.kreise)) for s in result] == [("14", 7)]


def test_yearly_series_refuses_gaps():
    rows = [(y, k, 0.0) for y in (2005, 2006, 2008) for k in KREISE]
    with pytest.raises(ValueError, match="years with a gap"):
        yearly_series(rows)
    with pytest.raises(ValueError, match="a Kreis is missing"):
        yearly_series([(y, k, 0.0) for y in (2005, 2006) for k in KREISE][:-1])


def test_labels_follow_the_rules():
    assert YEAR.label(1) == "nowcast" and YEAR.label(2) == "forecast"
    assert TARGETS["btw_turnout"].label(1) == "forecast"
    assert all(TARGETS[k].label(1) == "forecast given the result" for k in ("btw_relative", "ltw_relative"))
    assert not TARGETS["ltw_relative"].publishable
