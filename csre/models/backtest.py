"""
Backtest of forecasts per Kreis with baselines (roadmap step 3): dri.backtest_target, dri.backtest_forecast,
dri.backtest_score and the view dri.v_backtest_skill.

Targets
    btw_turnout    turnout in the next Bundestag election and the one after it, percent
    btw_relative   the same, with the mean of the election taken as known: how well is the position of a Kreis known?
    ltw_relative   the same for the next Landtag election, within the Land (13 Laender with six Kreise or more)
    unemployment   unemployment rate from 2005, 1, 2 and 4 years ahead, percent
    gdp_real       GDP per capita in thousand EUR at 2020 prices, 1, 2 and 4 years ahead

Baselines
    last    last value                      mean    mean of all earlier values of the Kreis
    ar1     a + b * last value, two parameters for all Kreise         drift   last value plus the mean change so far
    same    every Kreis has the mean of the election (relative targets only)

Rules
- Rolling origin: a method gets a copy of the data that ends at the origin. It cannot see later values.
- All methods are scored on the same elections and years.
- The interval of a method comes from its own earlier errors, whole elections or years at a time: a t distribution
  around the forecast with their root mean square as scale and their number as degrees of freedom.
- A model passes only if its mean error is below that of every baseline and it beats the best of them in enough
  separate elections or years (see wins_needed()).
- Values are those published today, not those known at the time. Differences between Kreise are not causes.

Usage:
    psql -v ON_ERROR_STOP=1 -f sql/012_backtest.sql     # once, on an existing database
    python -m csre.models.backtest                      # rebuild the three tables and print the skill table
    python -m csre.models.backtest --check              # compare the stored tables with a new calculation
"""
import argparse
import math
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import numpy as np
from scipy.stats import t as student_t

MIN_ERRORS = 2               # earlier errors needed for an interval
MIN_KREISE = 6               # smaller Laender say nothing about a relative position
CHANCE = 0.05                # largest chance of passing the test on wins by luck
QUANTILES = (np.arange(100) + 0.5) / 100
TOLERANCE = 1e-9
UNEMPLOYMENT_FROM = 2005     # the reform of January 2005 changed who counts


# ── Data ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Series:
    """Values of several Kreise at the same dates, without gaps.

    values: dates x Kreise, on the scale of the models. offset: one number per date that is taken as known and added
    before a forecast is turned into the unit of the target; 0 except for relative targets.
    """
    name: str
    dates: tuple[date, ...]
    kreise: tuple[str, ...]
    values: np.ndarray
    offset: np.ndarray

    def until(self, day: date) -> "Series":
        """A copy that ends at a day."""
        n = sum(d <= day for d in self.dates)
        return Series(self.name, self.dates[:n], self.kreise, self.values[:n].copy(), self.offset[:n].copy())


@dataclass(frozen=True)
class Target:
    """A quantity to forecast."""
    key: str
    description: str
    unit: str
    kind: str                        # 'logit' or 'log', as in csre/models/panel.py
    horizon_unit: str                # 'election' or 'year'
    horizons: tuple[int, ...]
    baselines: tuple[str, ...]
    publishable: bool
    note: str = ""

    def label(self, horizon: int) -> str:
        if "same" in self.baselines:
            return "forecast given the result"
        return "nowcast" if self.horizon_unit == "year" and horizon == 1 else "forecast"

    def back(self, x: np.ndarray) -> np.ndarray:
        return np.exp(x) if self.kind == "log" else 100 / (1 + np.exp(-x))


ABSOLUTE, RELATIVE = ("last", "mean", "ar1", "drift"), ("last", "mean", "ar1", "same")
TARGETS = {t.key: t for t in (
    Target("btw_turnout", "Turnout in Bundestag elections", "percent", "logit", "election", (1, 2), ABSOLUTE, True,
           "The national change is the largest part of the error, and there are only nine changes since 1990."),
    Target("btw_relative", "Turnout in Bundestag elections, mean of the election taken as known", "percent", "logit",
           "election", (1, 2), RELATIVE, True,
           "last is the baseline of a uniform national swing. It needs the result first, so it is no forecast of turnout."),
    Target("ltw_relative", "Turnout in Landtag elections, mean of the election in the Land taken as known", "percent",
           "logit", "election", (1,), RELATIVE, False,
           "Only elections that follow each other. Sachsen without Leipzig and Nordsachsen, incomplete in 2004."),
    Target("unemployment", "Unemployment rate", "percent", "logit", "year", (1, 2, 4), ABSOLUTE, True,
           "From 2005, because the reform of January 2005 changed who counts as unemployed."),
    Target("gdp_real", "GDP per capita at 2020 prices", "thousand EUR", "log", "year", (1, 2, 4), ABSOLUTE, True,
           "One deflator for all of Germany. GDP counts at the place of work."),
)}


# ── Methods ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Past:
    """All that a method may know: every series up to the origin, the one to forecast, and which Kreise it may learn from."""
    series: tuple[Series, ...]
    current: Series
    horizon: int
    without_land: str = ""

    def pairs(self) -> tuple[np.ndarray, np.ndarray]:
        """Earlier values and those that followed them a horizon later, of all Kreise it may learn from."""
        x, y = [], []
        for s in self.series:
            use = np.array([k[:2] != self.without_land for k in s.kreise])
            if len(s.dates) > self.horizon and use.any():
                x.append(s.values[:-self.horizon, use].ravel())
                y.append(s.values[self.horizon:, use].ravel())
        return (np.concatenate(x), np.concatenate(y)) if x else (np.empty(0), np.empty(0))


Method = Callable[[Past], "np.ndarray | None"]      # one value per Kreis of past.current, or None: not enough data


def last_value(past: Past) -> np.ndarray:
    return past.current.values[-1]


def kreis_mean(past: Past) -> np.ndarray:
    return past.current.values.mean(axis=0)


def pooled_ar1(past: Past) -> np.ndarray | None:
    x, y = past.pairs()
    if len(x) < 2 or np.ptp(x) == 0:
        return None
    slope = np.cov(x, y, bias=True)[0, 1] / np.var(x)
    return y.mean() + slope * (past.current.values[-1] - x.mean())


def mean_drift(past: Past) -> np.ndarray | None:
    x, y = past.pairs()
    return past.current.values[-1] + (y - x).mean() if len(x) else None


def same_everywhere(past: Past) -> np.ndarray:
    return np.zeros(len(past.current.kreise))


BASELINES: dict[str, Method] = {"last": last_value, "mean": kreis_mean, "ar1": pooled_ar1, "drift": mean_drift,
                                "same": same_everywhere}
MODELS: dict[str, dict[str, Method]] = {}      # target_key: {name: method}. Empty until a model is tested


# ── Backtest ────────────────────────────────────────────────────────────────

@dataclass
class Result:
    """The forecasts of one method for all Kreise of a series at one date."""
    target: str
    horizon: int
    method: str
    series: str
    kreise: tuple[str, ...]
    origin: date
    day: date
    offset: float
    point_t: np.ndarray              # on the scale of the models, without the offset
    observed_t: np.ndarray
    land_out_t: np.ndarray
    scale: float | None = None       # of the t distribution
    df: int = 0


def _with_land_out(method: Method, known: tuple[Series, ...], current: Series, horizon: int) -> tuple | None:
    """The forecast of a method, and the one of a fit without the Land of each Kreis; None if either is not possible."""
    point, land_out = method(Past(known, current, horizon)), np.empty(len(current.kreise))
    for land in {k[:2] for k in current.kreise}:
        here = np.array([k[:2] == land for k in current.kreise])
        without = method(Past(known, current, horizon, land))
        if point is None or without is None:
            return None
        land_out[here] = without[here]
    return np.array(point, dtype=float), land_out


def forecast_all(target: Target, series: list[Series], horizon: int, methods: dict[str, Method]) -> list[Result]:
    """Forecasts of every method at every date for which all of them have one, also without the own Land."""
    results = []
    for s in series:
        for i in range(horizon, len(s.dates)):
            origin = s.dates[i - horizon]
            known = tuple(x.until(origin) for x in series)
            current = next(x for x in known if x.name == s.name)
            points = {name: _with_land_out(method, known, current, horizon) for name, method in methods.items()}
            if any(p is None for p in points.values()):
                continue
            results += [Result(target.key, horizon, name, s.name, s.kreise, origin, s.dates[i], float(s.offset[i]),
                               point, s.values[i], land_out) for name, (point, land_out) in points.items()]
    return results


def add_intervals(results: list[Result]) -> None:
    """Scale of each forecast from the errors that its method had made by the origin; for all methods or for none."""
    errors = defaultdict(list)
    for r in results:
        errors[r.method].append((r.day, float(np.mean((r.observed_t - r.point_t) ** 2))))
    for r in results:
        past = [e for day, e in errors[r.method] if day <= r.origin]
        if len(past) >= MIN_ERRORS:
            r.scale, r.df = math.sqrt(sum(past) / len(past)), len(past)


def quantiles(r: Result, target: Target, levels: np.ndarray) -> np.ndarray:
    """Quantiles of a forecast in the unit of the target: levels x Kreise."""
    return target.back(r.offset + r.point_t + r.scale * student_t.ppf(levels, r.df)[:, None])


def crps(q: np.ndarray, observed: np.ndarray) -> np.ndarray:
    """Continuous ranked probability score per Kreis from the quantiles at QUANTILES (mean of twice the pinball loss)."""
    miss = observed - q
    return 2 * np.maximum(QUANTILES[:, None] * miss, (QUANTILES[:, None] - 1) * miss).mean(axis=0)


def score(r: Result, target: Target) -> dict:
    """One row for dri.backtest_score, and the values per Kreis."""
    point, observed = target.back(r.offset + r.point_t), target.back(r.offset + r.observed_t)
    row = {"target_key": r.target, "horizon": r.horizon, "method": r.method, "is_baseline": r.method in BASELINES,
           "series": r.series, "origin": r.origin, "target_date": r.day, "n_kreise": len(r.kreise),
           "mae": float(np.abs(observed - point).mean()), "bias": float((observed - point).mean()),
           "mae_land_out": float(np.abs(observed - target.back(r.offset + r.land_out_t)).mean()),
           "crps": None, "coverage80": None, "width80": None,
           "kreise": r.kreise, "point": point, "observed": observed, "lower": None, "upper": None}
    if r.scale is not None:
        lower, upper = quantiles(r, target, np.array([0.1, 0.9]))
        row |= {"crps": float(crps(quantiles(r, target, QUANTILES), observed).mean()), "lower": lower, "upper": upper,
                "coverage80": float(((lower <= observed) & (observed <= upper)).mean()),
                "width80": float((upper - lower).mean())}
    return row


def backtest(target: Target, series: list[Series], models: dict[str, Method] | None = None) -> list[dict]:
    """Scores of the baselines, and of the models if given, at all horizons of a target."""
    models = models or {}
    if set(models) & set(BASELINES):
        raise ValueError("a model may not have the name of a baseline")
    rows = []
    for horizon in target.horizons:
        base = forecast_all(target, series, horizon, {b: BASELINES[b] for b in target.baselines})
        results = base
        if models:
            results = forecast_all(target, series, horizon, {b: BASELINES[b] for b in target.baselines} | models)
            if len({(r.series, r.day) for r in results}) != len({(r.series, r.day) for r in base}):
                raise ValueError(f"{target.key}: a model has no forecast where the baselines have one")
        add_intervals(results)
        rows += [score(r, target) for r in results]
    return rows


# ── Does a model pass? ──────────────────────────────────────────────────────

def wins_needed(n: int) -> int | None:
    """Smallest number of wins in n tests that luck reaches with a chance of at most CHANCE; None if n is too small."""
    for k in range(n + 1):
        if sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n <= CHANCE:
            return k
    return None


def separate(rows: list[dict], horizon: int) -> set[tuple[str, date]]:
    """Every horizon-th target of each series, counted from the latest: their forecast periods do not overlap."""
    days = defaultdict(set)
    for r in rows:
        days[r["series"]].add(r["target_date"])
    return {(s, day) for s, d in days.items() for day in sorted(d, reverse=True)[::horizon]}


def mean_error(rows: list[dict]) -> float:
    """Mean absolute error over all Kreis forecasts."""
    return sum(r["mae"] * r["n_kreise"] for r in rows) / sum(r["n_kreise"] for r in rows)


def verdict(rows: list[dict], target_key: str, horizon: int, model: str) -> dict:
    """Whether a model passes against the baselines. passed is None if there are too few separate targets to decide."""
    rows = [r for r in rows if (r["target_key"], r["horizon"]) == (target_key, horizon)]
    by_method = defaultdict(list)
    for r in rows:
        by_method[r["method"]].append(r)
    errors = {m: mean_error(by_method[m]) for m in by_method}
    best = min((m for m in errors if m in BASELINES), key=errors.get)
    tests = separate(rows, horizon)
    mae = {(r["method"], r["series"], r["target_date"]): r["mae"] for r in rows}
    wins = sum(mae[model, *test] < mae[best, *test] for test in tests)
    needed = wins_needed(len(tests))
    lower = errors[model] < errors[best]
    return {"best_baseline": best, "skill": 1 - errors[model] / errors[best], "wins": wins, "tests": len(tests),
            "needed": needed, "passed": None if needed is None else lower and wins >= needed}


# ── Series from the panels (no database) ────────────────────────────────────

def election_series(rows: list[tuple], register: list[tuple], relative: bool) -> list[Series]:
    """Series of one election type.

    Args:
        rows: (land or None, date, ags, logit of turnout) of the counted rows.
        register: (land or None, date) of every election of this type, also those without values.
        relative: take the mean of each election as known.

    Returns:
        One series per Land, or one for Germany (DE). A series starts anew after an election without values, so that
        a forecast never skips one. A Kreis that is missing in one election of a series is left out of it.
    """
    values, all_dates = defaultdict(lambda: defaultdict(dict)), defaultdict(list)
    for land, day, ags, logit in rows:
        values[land][day][ags] = logit
    for land, day in sorted(register, key=lambda x: x[1]):
        all_dates[land].append(day)
    result = []
    for land in sorted(values, key=str):
        runs = [[]]
        for day in all_dates[land]:
            if day in values[land]:
                runs[-1].append(day)
            elif runs[-1]:
                runs.append([])
        for i, days in enumerate(r for r in runs if r):
            kreise = tuple(sorted(set.intersection(*(set(values[land][d]) for d in days))))
            if len(kreise) < MIN_KREISE:
                continue
            x = np.array([[values[land][d][k] for k in kreise] for d in days])
            offset = x.mean(axis=1) if relative else np.zeros(len(days))
            result.append(Series((land or "DE") + (f"/{i + 1}" if i else ""), tuple(days), kreise, x - offset[:, None], offset))
    return result


def yearly_series(rows: list[tuple], first_year: int = 0) -> list[Series]:
    """One series for Germany from (year, ags, value on the scale of the models); dates are 31 December."""
    values = defaultdict(dict)
    for year, ags, value in rows:
        if year >= first_year:
            values[year][ags] = value
    years = sorted(values)
    if not years or years != list(range(years[0], years[-1] + 1)):
        raise ValueError(f"years with a gap: {years}")
    kreise = tuple(sorted(values[years[0]]))
    if any(set(values[y]) != set(kreise) for y in years):
        raise ValueError("a Kreis is missing in one of the years")
    x = np.array([[values[y][k] for k in kreise] for y in years])
    return [Series("DE", tuple(date(y, 12, 31) for y in years), kreise, x, np.zeros(len(years)))]


# ── Calculation and checks ──────────────────────────────────────────────────

def calculate(data: dict[str, list[Series]]) -> tuple[list[dict], list[tuple]]:
    """Backtest all targets. Returns the scores and the rows for dri.backtest_target."""
    rows, targets = [], []
    for key, target in TARGETS.items():
        mine = backtest(target, data[key], MODELS.get(key))
        rows += mine
        for horizon in target.horizons:
            part = [r for r in mine if r["horizon"] == horizon]
            n = len({(r["series"], r["target_date"]) for r in part})
            tests = len(separate(part, horizon))
            targets.append((key, horizon, target.horizon_unit, target.description, target.unit, target.label(horizon), n,
                            tests, wins_needed(tests), target.publishable, target.note))
    return rows, targets


def check(rows: list[dict], data: dict[str, list[Series]], n_kreise: int = 400) -> list[tuple[str, bool, str]]:
    """Validation checks: [(name, passed, detail)]."""
    checks = []
    national = {len(s.kreise) for key, series in data.items() for s in series if s.name == "DE"}
    checks.append((f"{n_kreise} Kreise in every national series", national == {n_kreise}, f"{sorted(national)}"))

    dates = defaultdict(set)
    for r in rows:
        dates[r["target_key"], r["horizon"], r["method"]].add((r["series"], r["target_date"], r["crps"] is None))
    same = all(len({frozenset(v) for (k, h, _), v in dates.items() if (k, h) == group}) == 1
               for group in {(k, h) for k, h, _ in dates})
    checks.append(("All methods are scored on the same targets", same, f"{len(rows)} scores"))

    finite = all(np.isfinite(r["point"]).all() and math.isfinite(r["mae_land_out"]) for r in rows)
    ordered = all(r["lower"] is None or ((r["lower"] <= r["point"]) & (r["point"] <= r["upper"])).all() for r in rows)
    checks.append(("All forecasts are numbers inside their interval", finite and ordered,
                   f"{sum(r['n_kreise'] for r in rows):,} Kreis forecasts"))

    # Change everything after the middle of each series: forecasts for earlier dates may not move
    moved, compared = 0, 0
    for key, target in TARGETS.items():
        cut = sorted({d for s in data[key] for d in s.dates})
        cut = cut[len(cut) // 2]
        changed = [Series(s.name, s.dates, s.kreise, s.values + np.array([d > cut for d in s.dates])[:, None], s.offset)
                   for s in data[key]]
        before = {(r["horizon"], r["method"], r["series"], r["target_date"]): r for r in rows
                  if r["target_key"] == key and r["origin"] <= cut}
        for r in backtest(target, changed, MODELS.get(key)):
            old = before.get((r["horizon"], r["method"], r["series"], r["target_date"]))
            if old is not None:
                compared += 1
                moved += not (np.array_equal(r["point"], old["point"])
                              and (r["lower"] is None or np.array_equal(r["lower"], old["lower"])))
    checks.append(("Later values do not change earlier forecasts", moved == 0 and compared > 0,
                   f"{compared} forecasts compared, {moved} changed"))
    return checks


def skill_table(rows: list[dict]) -> list[str]:
    """The skill table as text."""
    lines = [f"  {'target':<14}{'ahead':>6}  {'method':<8}{'targets':>8}{'MAE':>8}{'skill':>8}{'Land out':>10}{'CRPS':>8}{'in 80 %':>9}"]
    groups = defaultdict(lambda: defaultdict(list))
    for r in rows:
        groups[r["target_key"], r["horizon"]][r["method"]].append(r)
    for (key, horizon), methods in groups.items():
        best = min(mean_error(v) for m, v in methods.items() if m in BASELINES)
        for method, mine in sorted(methods.items(), key=lambda x: mean_error(x[1])):
            n = sum(r["n_kreise"] for r in mine)
            scored = [r for r in mine if r["crps"] is not None]
            m = sum(r["n_kreise"] for r in scored)
            mean = {c: sum(r[c] * r["n_kreise"] for r in scored) / m if m else math.nan for c in ("crps", "coverage80")}
            lines.append(f"  {key:<14}{horizon:>6}  {method:<8}{len(mine):>8}{mean_error(mine):>8.2f}"
                         f"{1 - mean_error(mine) / best:>8.1%}{sum(r['mae_land_out'] * r['n_kreise'] for r in mine) / n:>10.2f}"
                         f"{mean['crps']:>8.2f}{mean['coverage80']:>9.0%}")
    return lines


# ── Database ────────────────────────────────────────────────────────────────

TARGET_COLUMNS = ("target_key, horizon, horizon_unit, description, unit, label, n_targets, n_separate, wins_needed, "
                  "publishable, note")
SCORE_COLUMNS = ("target_key", "horizon", "method", "is_baseline", "series", "target_date", "n_kreise", "mae", "bias",
                 "mae_land_out", "crps", "coverage80", "width80")
FORECAST_COLUMNS = ("target_key, horizon, method, region_id, origin_date, target_date, point, lower80, upper80, observed")


def _read(cur) -> tuple[dict[str, list[Series]], dict[str, int]]:
    """Read the series of all targets, and {ags: region_id}."""
    cur.execute("SELECT to_regclass('dri.backtest_score') IS NOT NULL AND to_regclass('dri.turnout_panel') IS NOT NULL "
                "AND to_regclass('dri.kreis_panel') IS NOT NULL")
    if not cur.fetchone()[0]:
        raise RuntimeError("table missing, run: psql -v ON_ERROR_STOP=1 -f sql/010_kreis_panel.sql "
                           "-f sql/011_turnout_panel.sql -f sql/012_backtest.sql")
    elections, register = {}, {}
    for kind in ("btw", "ltw"):
        cur.execute("""
            SELECT e.land, e.election_date, r.ags_code, p.logit
              FROM dri.turnout_panel p
              JOIN dri.turnout_election e USING (election_key)
              JOIN dri.regions r ON r.id = p.region_id
             WHERE p.counted AND e.election_type = %s
        """, (kind,))
        elections[kind] = cur.fetchall()
        cur.execute("SELECT land, election_date FROM dri.turnout_election WHERE election_type = %s", (kind,))
        register[kind] = cur.fetchall()
    yearly = {}
    for key in ("inkar_unemployment", "inkar_gdp_per_capita"):
        cur.execute("""
            SELECT p.year, r.ags_code, p.value_t
              FROM dri.kreis_panel p JOIN dri.regions r ON r.id = p.region_id
             WHERE p.indicator_key = %s AND p.counted
        """, (key,))
        yearly[key] = cur.fetchall()
    if not all(elections.values()) or not all(yearly.values()):
        raise RuntimeError("a panel is empty, run: python -m csre.models.panel and python -m csre.ingestion.turnout_panel")
    cur.execute("SELECT ags_code, id FROM dri.regions WHERE level = 'kreis'")
    return {
        "btw_turnout": election_series(elections["btw"], register["btw"], relative=False),
        "btw_relative": election_series(elections["btw"], register["btw"], relative=True),
        "ltw_relative": election_series(elections["ltw"], register["ltw"], relative=True),
        "unemployment": yearly_series(yearly["inkar_unemployment"], UNEMPLOYMENT_FROM),
        "gdp_real": yearly_series(yearly["inkar_gdp_per_capita"]),
    }, dict(cur.fetchall())


def _calculate(cur) -> tuple[list[tuple], list[tuple], list[tuple], list[dict]]:
    """Read, calculate and check. Returns the rows of the three tables and the scores."""
    data, region = _read(cur)
    rows, targets = calculate(data)
    checks = check(rows, data)
    for name, passed, detail in checks:
        print(f"  {'✓' if passed else '✗'} {name}: {detail}")
    if not all(passed for _, passed, _ in checks):
        raise RuntimeError("backtest checks failed, nothing written")
    scores = [tuple(r[c] for c in SCORE_COLUMNS) for r in rows]
    forecasts = [(r["target_key"], r["horizon"], r["method"], region[k], r["origin"], r["target_date"], float(r["point"][i]),
                  None if r["lower"] is None else float(r["lower"][i]), None if r["upper"] is None else float(r["upper"][i]),
                  float(r["observed"][i])) for r in rows for i, k in enumerate(r["kreise"])]
    return targets, forecasts, scores, rows


def run_backtest() -> int:
    """Rebuild the three tables in one transaction and print the skill table. Returns the number of Kreis forecasts."""
    from psycopg2.extras import execute_values

    from utils.db import get_connection

    print("\nCSRE: backtest with baselines")
    with get_connection() as conn:
        cur = conn.cursor()
        targets, forecasts, scores, rows = _calculate(cur)
        for table in ("backtest_score", "backtest_forecast", "backtest_target"):
            cur.execute(f"DELETE FROM dri.{table}")
        execute_values(cur, f"INSERT INTO dri.backtest_target ({TARGET_COLUMNS}) VALUES %s", targets)
        execute_values(cur, f"INSERT INTO dri.backtest_score ({', '.join(SCORE_COLUMNS)}) VALUES %s", scores)
        execute_values(cur, f"INSERT INTO dri.backtest_forecast ({FORECAST_COLUMNS}) VALUES %s", forecasts, page_size=5000)
        conn.commit()
        cur.close()
    print(f"  ✓ {len(targets)} targets with horizon, {len(scores)} scores, {len(forecasts):,} Kreis forecasts written\n")
    print("\n".join(skill_table(rows)))
    return len(forecasts)


def _different(stored: list[tuple], calculated: list[tuple], n_key: int) -> int:
    """Rows that are missing on one side or differ by more than TOLERANCE. The first n_key columns identify a row."""
    def same(a, b) -> bool:
        if isinstance(a, float) and isinstance(b, float):
            return math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE)
        return a == b

    old, new = {r[:n_key]: r[n_key:] for r in stored}, {r[:n_key]: r[n_key:] for r in calculated}
    return len(old.keys() ^ new.keys()) + sum(not all(map(same, old[k], new[k])) for k in old.keys() & new.keys())


def check_backtest() -> bool:
    """Recalculate and compare with the stored tables. Writes nothing."""
    from utils.db import get_connection

    print("\nCSRE: check of the backtest")
    with get_connection() as conn:
        cur = conn.cursor()
        targets, forecasts, scores, _ = _calculate(cur)
        different = {}
        for table, columns, calculated, n_key in (
                ("backtest_target", TARGET_COLUMNS, targets, 2),
                ("backtest_forecast", FORECAST_COLUMNS, forecasts, 6),
                ("backtest_score", ", ".join(SCORE_COLUMNS), scores, 6)):
            cur.execute(f"SELECT {columns} FROM dri.{table}")
            different[table] = _different(cur.fetchall(), calculated, n_key)
        cur.close()
    ok = not any(different.values())
    print(f"  {'✓' if ok else '✗'} Stored tables equal the calculation: {len(forecasts):,} forecasts, {len(scores)} scores, "
          f"{sum(different.values())} rows different")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Backtest of forecasts per Kreis (dri.backtest_*)")
    parser.add_argument("--check", action="store_true", help="compare the stored tables with a new calculation, write nothing")
    args = parser.parse_args()
    try:
        if args.check:
            return 0 if check_backtest() else 1
        run_backtest()
    except (RuntimeError, ValueError) as e:
        print(f"  ✗ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
