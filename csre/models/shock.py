"""
Economic shock response of the Kreise (roadmap step 4): dri.shock, dri.shock_response, dri.shock_area,
dri.shock_outcome and dri.shock_test.

How unemployment and real GDP per capita changed after the crisis of 2009 and after COVID-19, against the last year
before the shock. Both are economic, so this is not civic elasticity.

- response: 100 x change of the logit (unemployment, sign reversed) or logarithm (GDP). Negative = worse.
- relative: response minus the mean of all Kreise. Everyone was hit at once, so there is no unaffected group.
- adjusted: relative with the level before the shock, East and population density held constant. The main measure: a
  low unemployment rate rises more in relative terms, whatever the Kreis did.
- Ordinary years are all years outside the shocks and the three years after their first year (see DISTURBED). A
  difference between Kreise counts only as far as ordinary periods of the same length do not have it too.
- Values of single Kreise are for internal use, without a ranking. There is no half-life per Kreis: too much noise.
- Differences between Kreise are not causes.

Usage:
    psql -v ON_ERROR_STOP=1 -f sql/013_shock_response.sql     # once, on an existing database
    python -m csre.models.shock                               # rebuild the tables and print the results
    python -m csre.models.shock --check                       # compare the stored tables with a new calculation
"""
import argparse
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

import numpy as np
from scipy.stats import norm
from scipy.stats import t as student_t

DISTURBED = frozenset((*range(2009, 2013), *range(2020, 2024)))
RECENT = range(2013, 2020)           # second comparison: the calm years between the shocks
EAST = ("11", "12", "13", "14", "15", "16")
N_DRAWS, SEED = 2000, 0
MIN_PERIODS = 3                      # ordinary periods needed before an area can stand out
TOLERANCE = 1e-9


@dataclass(frozen=True)
class Shock:
    key: str
    name: str
    before: int
    last: int
    note: str = ""


@dataclass(frozen=True)
class Indicator:
    key: str
    source: str                      # indicator_key in dri.kreis_panel
    column: str                      # column with the value in its unit
    sign: int                        # -1: a higher value is worse
    first_year: int
    not_counted: tuple[tuple[str, int, str], ...] = ()       # (shock, from year, reason)


SHOCKS = (
    Shock("crisis_2009", "Economic crisis of 2009", 2008, 2016),
    Shock("covid_2020", "COVID-19", 2019, 2023, "Real GDP per capita ends in 2022."),
)
INDICATORS = (
    Indicator("unemployment", "inkar_unemployment", "value", -1, 2005, ((
        "covid_2020", 2022, "From June 2022 refugees from Ukraine count as unemployed, without a loss of jobs."),)),
    Indicator("gdp_real", "inkar_gdp_per_capita", "value_adj", 1, 1995),
)
TURNOUT_PERIODS = {"crisis_2009": ((2005, 2009), (2009, 2013)), "covid_2020": ((2017, 2021), (2021, 2025))}


# ── Data ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Panel:
    """One indicator: years x Kreise, years without a gap."""
    indicator: Indicator
    years: tuple[int, ...]
    kreise: tuple[str, ...]
    value: np.ndarray                # in its unit
    scaled: np.ndarray               # 100 x logit or logarithm
    density: dict[int, np.ndarray]   # persons per km2 in the years that have it

    def at(self, year: int, what: str = "scaled") -> np.ndarray:
        return getattr(self, what)[self.years.index(year)]

    def lands(self) -> np.ndarray:
        return np.array([k[:2] for k in self.kreise])


def response(p: Panel, before: int, year: int) -> np.ndarray:
    return p.indicator.sign * (p.at(year) - p.at(before))


def controls(p: Panel, before: int) -> np.ndarray:
    """Level before the shock (as value and logarithm), East, logarithm of density in the nearest year that has it."""
    level = p.at(before, "value")
    density = p.density[min(p.density, key=lambda y: (abs(y - before), y))]
    return np.column_stack([np.ones(len(level)), standard(level), standard(np.log(level)),
                            np.isin(p.lands(), EAST).astype(float), standard(np.log(density))])


def standard(x: np.ndarray) -> np.ndarray:
    return (x - x.mean()) / x.std() if x.std() > 0 else np.zeros(len(x))


def measures(p: Panel, before: int, year: int) -> dict[str, np.ndarray]:
    """The three measures of one period."""
    r = response(p, before, year)
    z = controls(p, before)
    return {"response": r, "relative": r - r.mean(), "adjusted": r - z @ np.linalg.lstsq(z, r, rcond=None)[0]}


def ordinary_periods(p: Panel, length: int, years: range | None = None) -> list[tuple[int, int]]:
    """Periods (before, year) of a length whose years are all ordinary; with years, only those years."""
    def ordinary(y: int) -> bool:
        return y in p.years and y not in DISTURBED and (years is None or y in years)

    return [(b, b + length) for b in p.years if all(ordinary(y) for y in range(b + 1, b + length + 1))]


def share_above(p: Panel, shock: Shock, year: int, measure: str, years: range | None = None) -> tuple[float, float] | None:
    """Share of the variance between Kreise that ordinary periods do not have, and the ordinary standard deviation."""
    usual = [np.mean(measures(p, *period)[measure] ** 2) for period in ordinary_periods(p, year - shock.before, years)]
    if not usual:
        return None
    observed = np.mean(measures(p, shock.before, year)[measure] ** 2)
    share = max(0.0, 1 - float(np.mean(usual)) / float(observed)) if observed > 0 else 0.0
    return share, math.sqrt(np.mean(usual))


# ── Tables (no database) ────────────────────────────────────────────────────

def not_counted(indicator: Indicator, shock: Shock, year: int) -> str:
    return next((why for key, start, why in indicator.not_counted if key == shock.key and year >= start), "")


def years_of(p: Panel, shock: Shock) -> list[int]:
    return [y for y in range(shock.before + 1, shock.last + 1) if y in p.years]


def change(p: Panel, before: int, year: int, use: np.ndarray | slice = slice(None)) -> np.ndarray:
    """Percentage points of unemployment, percent of GDP per capita."""
    a, b = p.at(before, "value")[use], p.at(year, "value")[use]
    return b - a if p.indicator.key == "unemployment" else 100 * (b / a - 1)


def kreis_rows(p: Panel, shock: Shock) -> list[tuple]:
    """Rows for dri.shock_response with the AGS in place of region_id."""
    rows = []
    for year in years_of(p, shock):
        m, c, reason = measures(p, shock.before, year), change(p, shock.before, year), not_counted(p.indicator, shock, year)
        above = share_above(p, shock, year, "adjusted")
        if above:
            share, usual = above
            # the interval uses the largest share that an ordinary period allows: a share of 0 is an estimate, not a fact
            calm = min(np.mean(measures(p, *x)["adjusted"] ** 2) for x in ordinary_periods(p, year - shock.before))
            widest = max(share, 1 - calm / np.mean(m["adjusted"] ** 2))
            half = float(norm.ppf(0.9)) * usual * math.sqrt(max(0.0, widest))
        for i, k in enumerate(p.kreise):
            e = float(share * m["adjusted"][i]) if above else None
            rows.append((shock.key, p.indicator.key, k, year, float(c[i]), *(float(m[x][i]) for x in m), e,
                         e - half if above else None, e + half if above else None, not reason, reason))
    return rows


def areas(p: Panel, before: int) -> list[tuple[str, str, np.ndarray]]:
    """(area_type, area, mask): Germany, the Laender and groups by the state before the shock."""
    lands = p.lands()
    result = [("germany", "DE", np.ones(len(lands), bool))]
    result += [("land", str(x), lands == x) for x in sorted(set(lands))]
    east = np.isin(lands, EAST)
    result += [("group", "East", east), ("group", "West", ~east)]
    density = p.density[min(p.density, key=lambda y: (abs(y - before), y))]
    for name, x in ((p.indicator.key, p.at(before, "value")), ("density", density)):
        third = np.argsort(np.argsort(x, kind="stable"), kind="stable") * 3 // len(x)
        result += [("group", f"{name} {label} third", third == i) for i, label in enumerate(("lowest", "middle", "highest"))]
    return [a for a in result if a[2].any()]


def area_rows(p: Panel, shock: Shock) -> list[tuple]:
    """Rows for dri.shock_area. Laender are compared by the adjusted response. Groups are built from the state before the
    shock, which that measure holds constant, so for them it is the relative one."""
    rows = []
    for year in years_of(p, shock):
        m = measures(p, shock.before, year)
        periods = ordinary_periods(p, year - shock.before)
        usual = [(measures(p, *x), {a[:2]: a[2] for a in areas(p, x[0])}) for x in periods]
        for kind, name, use in areas(p, shock.before):
            mean = m["response"][use].mean()
            if kind == "germany":
                compared, past = None, [u["response"].mean() for u, _ in usual]
                spread = float(np.std(past, ddof=1)) if len(past) >= MIN_PERIODS else None
                out = None if spread is None else bool(
                    abs(mean - np.mean(past)) > student_t.ppf(0.975, len(past) - 1) * spread * math.sqrt(1 + 1 / len(past)))
            else:
                what = "adjusted" if kind == "land" else "relative"
                compared, past = float(m[what][use].mean()), [u[what][masks[kind, name]].mean() for u, masks in usual]
                spread = math.sqrt(np.mean(np.square(past))) if len(past) >= MIN_PERIODS else None
                out = None if spread is None else bool(abs(compared) > student_t.ppf(0.975, len(past)) * spread)
            rows.append((shock.key, p.indicator.key, kind, name, year, int(use.sum()), area_change(p, shock.before, year, use),
                         float(mean), compared, spread, out, not not_counted(p.indicator, shock, year)))
    return rows


def area_change(p: Panel, before: int, year: int, use: np.ndarray) -> float:
    """Change of the mean over the Kreise of an area."""
    a, b = p.at(before, "value")[use].mean(), p.at(year, "value")[use].mean()
    return float(b - a if p.indicator.key == "unemployment" else 100 * (b / a - 1))


def outcome_rows(p: Panel, shock: Shock) -> list[tuple]:
    """Rows for dri.shock_outcome."""
    counted = [y for y in years_of(p, shock) if not not_counted(p.indicator, shock, y)]
    first, later, last = counted[0], counted[1:], counted[-1]
    rows = []
    for kind, name, use in areas(p, shock.before):
        trend = np.mean([area_change(p, y - 1, y, use) for y in range(shock.before - 2, shock.before + 1)])
        back = next((y for y in later if p.indicator.sign * area_change(p, shock.before, y, use) >= 0), None)
        worse = p.indicator.sign * change(p, shock.before, first, use) < 0
        recovered = np.zeros(int(use.sum()), bool)
        for y in later:
            recovered |= p.indicator.sign * change(p, shock.before, y, use) >= 0
        change_1 = area_change(p, shock.before, first, use)
        rows.append((shock.key, p.indicator.key, kind, name, int(use.sum()), change_1, float(change_1 - trend), back, last,
                     area_change(p, shock.before, last, use), int(worse.sum()), int((worse & recovered).sum())))
    return rows


def resampled(x: np.ndarray, y: np.ndarray, lands: np.ndarray) -> tuple[float, float, float]:
    """Correlation and its 95 % interval from resampling whole Laender."""
    rng = np.random.default_rng(SEED)
    index = [np.flatnonzero(lands == x) for x in sorted(set(lands))]
    draws = []
    for _ in range(N_DRAWS):
        i = np.concatenate([index[j] for j in rng.integers(len(index), size=len(index))])
        draws.append(np.corrcoef(x[i], y[i])[0, 1])
    return float(np.corrcoef(x, y)[0, 1]), *(float(v) for v in np.percentile(draws, (2.5, 97.5)))


def test_rows(panels: list[Panel], turnout: dict[int, np.ndarray]) -> list[tuple]:
    """Rows for dri.shock_test."""
    rows = []
    for p in panels:
        first = {s.key: measures(p, s.before, s.before + 1) for s in SHOCKS}
        for measure in ("relative", "adjusted"):
            for s in SHOCKS:
                for test, years in (("above_ordinary", None), ("above_ordinary_2013_2019", RECENT)):
                    rows.append((test, s.key, p.indicator.key, measure, "", share_above(p, s, s.before + 1, measure, years)[0],
                                 None, None))
                for a, b in TURNOUT_PERIODS[s.key]:
                    moved = (turnout[b] - turnout[b].mean()) - (turnout[a] - turnout[a].mean())
                    rows.append(("turnout", s.key, p.indicator.key, measure, f"{a}-{b}",
                                 *resampled(first[s.key][measure], moved, p.lands())))
            rows.append(("repeats", "both", p.indicator.key, measure, "",
                         *resampled(*(first[s.key][measure] for s in SHOCKS), p.lands())))
    return rows


@dataclass(frozen=True)
class Tables:
    kreise: list[tuple]
    areas: list[tuple]
    outcomes: list[tuple]
    tests: list[tuple]


def calculate(panels: list[Panel], turnout: dict[int, np.ndarray]) -> Tables:
    pairs = [(p, s) for s in SHOCKS for p in panels]
    return Tables([r for x in pairs for r in kreis_rows(*x)], [r for x in pairs for r in area_rows(*x)],
                  [r for x in pairs for r in outcome_rows(*x)], test_rows(panels, turnout))


def check(t: Tables, panels: list[Panel], n_kreise: int = 400) -> list[tuple[str, bool, str]]:
    """Validation checks: [(name, passed, detail)]."""
    sizes = {len(p.kreise) for p in panels}
    same = len({p.kreise for p in panels}) == 1
    n_years = sum(len(years_of(p, s)) for p in panels for s in SHOCKS)
    checks = [(f"{n_kreise} Kreise in every year", sizes == {n_kreise} and same and len(t.kreise) == n_years * n_kreise,
               f"{len(t.kreise):,} rows")]

    sums = defaultdict(float)
    for r in t.kreise:
        sums[r[:2] + (r[3], "relative")] += r[6]
        sums[r[:2] + (r[3], "adjusted")] += r[7]
    worst = max(abs(v) for v in sums.values()) / n_kreise
    checks.append(("Relative and adjusted responses have mean 0", worst < TOLERANCE, f"largest mean {worst:.1e}"))

    estimates = [r for r in t.kreise if r[8] is not None]
    pulled = all(abs(r[8]) <= abs(r[7]) + TOLERANCE and r[9] <= r[8] <= r[10] for r in estimates)
    checks.append(("Estimates lie between 0 and the measured value, inside their interval", pulled,
                   f"{len(estimates):,} estimates, {len(t.kreise) - len(estimates):,} rows without a comparison"))

    whole = {(r[0], r[1], r[4]): r[7] for r in t.areas if r[2] == "germany"}
    parts = defaultdict(float)
    for r in t.areas:
        if r[2] == "land":
            parts[r[0], r[1], r[4]] += r[5] * r[7] / n_kreise
    worst = max(abs(whole[k] - parts[k]) for k in whole)
    checks.append(("The Laender add up to Germany", worst < TOLERANCE, f"largest difference {worst:.1e}"))
    checks.append(("All tests have a result", all(math.isfinite(r[5]) for r in t.tests), f"{len(t.tests)} tests"))
    return checks


def report(t: Tables) -> list[str]:
    """The main results as text."""
    lines = [f"  {'Germany':<13}{'':<14}{'first year':>11}{'against trend':>15}{'back in':>9}{'Kreise worse':>14}{'back':>6}  until"]
    for r in t.outcomes:
        if r[2] == "germany":
            unit = "pts" if r[1] == "unemployment" else "%"
            lines.append(f"  {r[0]:<13}{r[1]:<14}{f'{r[5]:+.2f} {unit}':>11}{f'{r[6]:+.2f} {unit}':>15}{r[7] or '-':>9}"
                         f"{r[10]:>14}{r[11]:>6}  {r[8]}")
    lines.append(f"\n  {'test':<26}{'shock':<13}{'indicator':<14}{'relative':>20}{'adjusted':>20}")
    pairs = defaultdict(dict)
    for test, shock, indicator, measure, period, e, low, high in t.tests:
        pairs[f"{test} {period}".strip(), shock, indicator][measure] = \
            f"{e:.0%}" if low is None else f"{e:.2f} ({low:.2f}, {high:.2f})"
    lines += [f"  {k[0]:<26}{k[1]:<13}{k[2]:<14}{v['relative']:>20}{v['adjusted']:>20}" for k, v in sorted(pairs.items())]
    first = {s.key: s.before + 1 for s in SHOCKS}
    lines.append("\n  Areas outside their ordinary range in the first year (about one of 24 by chance):")
    for s in SHOCKS:
        for i in INDICATORS:
            out = [r for r in t.areas if r[:2] == (s.key, i.key) and r[4] == first[s.key] and r[2] != "germany" and r[10]]
            lines.append(f"  {s.key:<13}{i.key:<14}" + (", ".join(f"{r[3]} {r[8]:+.1f}" for r in out) or "none"))
    return lines


# ── Database ────────────────────────────────────────────────────────────────

COLUMNS = {
    "shock": ("shock_key, name, before_year, last_year, note", 1),
    "shock_response": ("shock_key, indicator, region_id, year, change, response, relative, adjusted, estimate, lower80, upper80, "
                       "counted, reason", 4),
    "shock_area": ("shock_key, indicator, area_type, area, year, n_kreise, change, response, compared, ordinary, stands_out, "
                   "counted", 5),
    "shock_outcome": ("shock_key, indicator, area_type, area, n_kreise, first_change, against_trend, year_back, last_counted, "
                      "last_change, n_worse, n_back", 4),
    "shock_test": ("test, shock_key, indicator, measure, period, estimate, lower95, upper95", 5),
}


def _read(cur) -> tuple[list[Panel], dict[int, np.ndarray], dict[str, int]]:
    """Read both indicators, Bundestag turnout as logit x 100, and {ags: region_id}."""
    cur.execute("SELECT to_regclass('dri.shock_test') IS NOT NULL AND to_regclass('dri.kreis_panel') IS NOT NULL "
                "AND to_regclass('dri.turnout_panel') IS NOT NULL")
    if not cur.fetchone()[0]:
        raise RuntimeError("table missing, run: psql -v ON_ERROR_STOP=1 -f sql/010_kreis_panel.sql "
                           "-f sql/011_turnout_panel.sql -f sql/013_shock_response.sql")
    cur.execute("SELECT ags_code, id FROM dri.regions WHERE level = 'kreis'")
    region = dict(cur.fetchall())
    kreise = tuple(sorted(region))

    def table(rows) -> dict[int, dict[str, tuple]]:
        out = defaultdict(dict)
        for year, ags, *values in rows:
            out[year][ags] = values
        for year, row in out.items():
            if row.keys() != region.keys():
                raise RuntimeError(f"{year}: {len(row)} Kreise, expected {len(region)}")
        return out

    def read(source: str, column: str) -> dict[int, dict[str, tuple]]:
        cur.execute(f"""
            SELECT p.year, r.ags_code, p.{column}, p.value_t
              FROM dri.kreis_panel p JOIN dri.regions r ON r.id = p.region_id
             WHERE p.indicator_key = %s AND p.counted
        """, (source,))
        rows = table(cur.fetchall())
        if not rows:
            raise RuntimeError("dri.kreis_panel is empty, run: python -m csre.models.panel")
        return rows

    density = {y: np.array([row[k][0] for k in kreise]) for y, row in read("inkar_population_density", "value").items()}
    panels = []
    for i in INDICATORS:
        data = read(i.source, i.column)
        years = tuple(y for y in sorted(data) if y >= i.first_year)
        if years != tuple(range(years[0], years[-1] + 1)):
            raise RuntimeError(f"{i.source}: years with a gap")
        value, scaled = (np.array([[data[y][k][j] for k in kreise] for y in years]) for j in (0, 1))
        panels.append(Panel(i, years, kreise, value, 100 * scaled, density))

    cur.execute("""
        SELECT e.election_date, r.ags_code, p.logit
          FROM dri.turnout_panel p
          JOIN dri.turnout_election e USING (election_key)
          JOIN dri.regions r ON r.id = p.region_id
         WHERE p.counted AND e.election_type = 'btw' AND e.election_date >= %s
    """, (date(2005, 1, 1),))
    elections = table([(d.year, k, x) for d, k, x in cur.fetchall()])
    if not elections:
        raise RuntimeError("dri.turnout_panel is empty, run: python -m csre.ingestion.turnout_panel")
    return panels, {y: 100 * np.array([row[k][0] for k in kreise]) for y, row in elections.items()}, region


def _calculate(cur) -> tuple[dict[str, list[tuple]], Tables]:
    """Read, calculate and check. Returns the rows of the five tables."""
    panels, turnout, region = _read(cur)
    t = calculate(panels, turnout)
    checks = check(t, panels)
    for name, passed, detail in checks:
        print(f"  {'✓' if passed else '✗'} {name}: {detail}")
    if not all(passed for _, passed, _ in checks):
        raise RuntimeError("shock checks failed, nothing written")
    return {"shock": [(s.key, s.name, s.before, s.last, s.note) for s in SHOCKS],
            "shock_response": [(*r[:2], region[r[2]], *r[3:]) for r in t.kreise],
            "shock_area": t.areas, "shock_outcome": t.outcomes, "shock_test": t.tests}, t


def run_shocks() -> int:
    """Rebuild the five tables in one transaction and print the results. Returns the number of Kreis rows."""
    from psycopg2.extras import execute_values

    from utils.db import get_connection

    print("\nCSRE: economic shock response")
    with get_connection() as conn:
        cur = conn.cursor()
        rows, t = _calculate(cur)
        for table in reversed(COLUMNS):
            cur.execute(f"DELETE FROM dri.{table}")
        for table, (columns, _) in COLUMNS.items():
            execute_values(cur, f"INSERT INTO dri.{table} ({columns}) VALUES %s", rows[table], page_size=5000)
        conn.commit()
        cur.close()
    print("  ✓ " + ", ".join(f"{k} {len(v):,}" for k, v in rows.items()) + " rows written\n")
    print("\n".join(report(t)))
    return len(rows["shock_response"])


def check_shocks() -> bool:
    """Recalculate and compare with the stored tables. Writes nothing."""
    from csre.models.backtest import _different
    from utils.db import get_connection

    print("\nCSRE: check of the shock response")
    with get_connection() as conn:
        cur = conn.cursor()
        rows, _ = _calculate(cur)
        different = 0
        for table, (columns, n_key) in COLUMNS.items():
            cur.execute(f"SELECT {columns} FROM dri.{table}")
            different += _different(cur.fetchall(), rows[table], n_key)
        cur.close()
    n = sum(len(v) for v in rows.values())
    print(f"  {'✓' if different == 0 else '✗'} Stored tables equal the calculation: {n:,} rows, {different} different")
    return different == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Economic shock response of the Kreise (dri.shock_*)")
    parser.add_argument("--check", action="store_true", help="compare the stored tables with a new calculation, write nothing")
    args = parser.parse_args()
    try:
        if args.check:
            return 0 if check_shocks() else 1
        run_shocks()
    except (RuntimeError, ValueError) as e:
        print(f"  ✗ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
