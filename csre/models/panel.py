"""
Kreis panel on fixed scales (roadmap step 1): dri.kreis_panel and dri.kreis_panel_scale.

Every value of the eight INKAR indicators, in its own year, measured against one fixed year:

    z = (transform(value) - mean of 2017) / standard deviation of 2017

- GDP per capita is first turned into constant 2020 prices with the national GDP deflator.
- Shares in percent get a logit, positive values a logarithm, net migration stays as it is.
- Missing years stay missing. Nothing is carried forward.
- Net migration in the Kreise of dri.cei_exclusions gets a z, but is marked counted = false and
  does not enter the reference mean and standard deviation.
- A higher z is a higher value, not a better one (see dri.indicators.direction).

The CEI does not use this table. Differences between Kreise in z are not causes of anything.

Usage:
    psql -v ON_ERROR_STOP=1 -f sql/010_kreis_panel.sql   # once, on an existing database
    python -m csre.models.panel                          # rebuild the panel
    python -m csre.models.panel --check                  # compare the stored panel with the sources
"""
import argparse
import csv
import math
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

REF_YEAR = 2017          # first year in which all eight indicators have values
PRICE_YEAR = 2020        # the deflator is 100 in this year
N_KREISE = 400
CLIP_PERCENT = 0.1       # a logit needs 0 < share < 100: limits are 0.1 and 99.9 %
TOLERANCE = 1e-9
DEFLATOR_FILE = Path(__file__).resolve().parents[2] / "official_data" / "deflator" / "gdp_deflator_de.csv"
GDP = "inkar_gdp_per_capita"


@dataclass(frozen=True)
class Spec:
    """How one indicator enters the panel."""
    transform: str       # 'identity', 'log' or 'logit'
    unit: str
    note: str = ""


SPECS = {
    "inkar_unemployment": Spec(
        "logit", "percent",
        "The labour-market reform of January 2005 changed who counts as unemployed. Do not read it as a shock."),
    GDP: Spec(
        "log", "thousand EUR at 2020 prices",
        "One deflator for all of Germany. GDP counts at the place of work, so cities with many commuters are high."),
    "inkar_population_density": Spec(
        "log", "persons per km2",
        "Years 1996, 2000, 2004 and from 2008. The step from 2010 to 2011 (median -1.5 %) fits the 2011 census."),
    "inkar_migration_balance": Spec(
        "identity", "per 1,000 inhabitants",
        "Moves within Germany only, not arrivals from abroad. Before 2017 further Kreise have values below -20 that are "
        "not in dri.cei_exclusions (2015: 15 Kreise)."),
    "inkar_child_poverty": Spec("logit", "percent", "Starts in 2016: no value before the arrivals of 2015."),
    "inkar_physician_density": Spec("log", "per 10,000 inhabitants", "2015 to 2022."),
    "inkar_broadband": Spec(
        "logit", "percent",
        "No values for 2018 and 2019. Break between 2021 and 2022: the survey method of the Breitbandatlas changed in "
        "2022 and the share falls in 333 of 400 Kreise. Do not compare across it."),
    "inkar_sgb2_rate": Spec("logit", "percent", "Starts in 2010."),
}


# ── Calculation (no database) ───────────────────────────────────────────────

def load_deflator(path: Path = DEFLATOR_FILE) -> dict[int, float]:
    """Return {year: price index of GDP}, PRICE_YEAR = 100."""
    with open(path, encoding="utf-8", newline="") as f:
        index = {int(r["year"]): float(r["index_2020"]) for r in csv.DictReader(f)}
    if index.get(PRICE_YEAR) != 100.0:
        raise ValueError(f"{path.name}: the index of {PRICE_YEAR} must be 100")
    return index


def to_constant_prices(value: float, year: int, deflator: dict[int, float]) -> float:
    """Turn a value in current prices into prices of PRICE_YEAR."""
    if year not in deflator:
        raise ValueError(f"no GDP deflator for {year}: add the year to {DEFLATOR_FILE.name}")
    return value * 100.0 / deflator[year]


def transform(value: float, kind: str) -> tuple[float, bool]:
    """Return the transformed value and whether it was moved to the limit first."""
    if not math.isfinite(value):
        raise ValueError(f"not a number: {value}")
    if kind == "identity":
        return value, False
    if kind == "log":
        if value <= 0:
            raise ValueError(f"log needs a positive value, got {value}")
        return math.log(value), False
    if kind == "logit":
        if not 0 <= value <= 100:
            raise ValueError(f"logit needs a share from 0 to 100, got {value}")
        share = min(max(value, CLIP_PERCENT), 100 - CLIP_PERCENT)
        return math.log(share / (100 - share)), share != value
    raise ValueError(f"unknown transform: {kind}")


def back_transform(value_t: float, kind: str) -> float:
    """Inverse of transform(), for forecasts and charts in the original unit."""
    if kind == "identity":
        return value_t
    if kind == "log":
        return math.exp(value_t)
    if kind == "logit":
        return 100 / (1 + math.exp(-value_t))
    raise ValueError(f"unknown transform: {kind}")


def build_panel(observations: list[tuple], excluded: set[tuple], deflator: dict[int, float]) -> tuple[list, dict]:
    """Calculate the panel.

    Args:
        observations: (region_id, indicator_key, year, value) of the indicators in SPECS.
        excluded: (region_id, indicator_key) that do not count.
        deflator: result of load_deflator().

    Returns:
        Rows (region_id, indicator_key, year, value, value_adj, value_t, z, counted, clipped) and
        {indicator_key: (ref_mean, ref_sd, n_ref)}.
    """
    prepared, reference = [], defaultdict(list)
    for region_id, key, year, value in observations:
        adj = to_constant_prices(value, year, deflator) if key == GDP else value
        try:
            value_t, clipped = transform(adj, SPECS[key].transform)
        except ValueError as e:
            raise ValueError(f"{key}, region {region_id}, {year}: {e}") from e
        counted = (region_id, key) not in excluded
        prepared.append((region_id, key, year, value, adj, value_t, counted, clipped))
        if counted and year == REF_YEAR:
            reference[key].append(value_t)

    scales = {}
    for key in {row[1] for row in prepared}:
        ref = reference[key]
        if len(ref) < 2 or statistics.stdev(ref) == 0:
            raise ValueError(f"{key}: no usable reference values in {REF_YEAR}")
        scales[key] = (statistics.fmean(ref), statistics.stdev(ref), len(ref))

    rows = [(rid, key, year, value, adj, value_t, (value_t - scales[key][0]) / scales[key][1], counted, clipped)
            for rid, key, year, value, adj, value_t, counted, clipped in prepared]
    return rows, scales


def check_rows(rows: list[tuple], excluded: set[tuple], n_kreise: int = N_KREISE) -> list[tuple[str, bool, str]]:
    """Validation checks on a calculated panel: [(name, passed, detail)]."""
    checks = []
    found = {r[1] for r in rows}
    checks.append(("All eight indicators", found == set(SPECS),
                   f"{len(found)} found" + "".join(f", missing {k}" for k in sorted(set(SPECS) - found))))

    per_year = Counter((r[1], r[2]) for r in rows)
    gaps = [f"{k} {y}: {n}" for (k, y), n in sorted(per_year.items()) if n != n_kreise]
    checks.append((f"{n_kreise} Kreise in every indicator-year", not gaps,
                   f"{len(per_year)} indicator-years" + (f"; {', '.join(gaps[:3])}" if gaps else "")))

    n_unique = len({r[:3] for r in rows})
    checks.append(("One row per Kreis, indicator and year", n_unique == len(rows), f"{len(rows):,} rows"))
    checks.append(("All z are numbers", all(math.isfinite(r[6]) for r in rows), ""))

    worst = 0.0
    for key in found:
        z = [r[6] for r in rows if r[1] == key and r[2] == REF_YEAR and r[7]]
        worst = max(worst, abs(statistics.fmean(z)), abs(statistics.stdev(z) - 1))
    checks.append((f"{REF_YEAR}: mean 0 and standard deviation 1", worst < TOLERANCE, f"largest deviation {worst:.1e}"))

    worst = max((abs(back_transform(r[5], SPECS[r[1]].transform) / r[4] - 1) for r in rows if not r[8] and r[4]),
                default=0.0)
    checks.append(("Transform can be undone", worst < TOLERANCE,
                   f"largest deviation {worst:.1e}, {sum(r[8] for r in rows)} values at the limit"))

    years = defaultdict(set)
    for r in rows:
        years[r[1]].add(r[2])
    expected = sum(len(years[key]) for _, key in excluded)
    flagged = sum(not r[7] for r in rows)
    checks.append(("Values that do not count", flagged == expected, f"{flagged} rows, {len(excluded)} Kreise"))
    return checks


# ── Database ────────────────────────────────────────────────────────────────

def _read_sources(cur) -> tuple[list[tuple], set[tuple]]:
    """Read the observations and the exclusions."""
    from csre.ingestion.phase1_proxies import PROXY_MAP

    cur.execute("""
        SELECT o.region_id, i.indicator_key, EXTRACT(YEAR FROM o.observed_date)::int, o.value
          FROM dri.observations o
          JOIN dri.indicators i ON i.id = o.indicator_id
          JOIN dri.regions r ON r.id = o.region_id AND r.level = 'kreis'
         WHERE i.indicator_key = ANY(%s)
         ORDER BY 1, 2, 3
    """, (list(SPECS),))
    observations = cur.fetchall()
    if not observations:
        raise RuntimeError("no INKAR observations, run: python run_all.py --source inkar")

    # dri.cei_exclusions names the ce_* copy of an indicator; the panel uses the inkar_* original
    source_of = {target[0]: source for source, target in PROXY_MAP.items()}
    cur.execute("""
        SELECT r.id, x.indicator_key, x.ags_code
          FROM dri.cei_exclusions x
          LEFT JOIN dri.regions r ON r.ags_code = x.ags_code AND r.level = 'kreis'
    """)
    excluded = set()
    for region_id, key, ags in cur.fetchall():
        if region_id is None or source_of.get(key) not in SPECS:
            raise RuntimeError(f"dri.cei_exclusions: {key}, {ags} matches no Kreis or indicator of the panel")
        excluded.add((region_id, source_of[key]))
    return observations, excluded


def _calculate(cur) -> tuple[list, dict]:
    """Read, calculate and check. Raises RuntimeError if a check fails."""
    cur.execute("SELECT to_regclass('dri.kreis_panel') IS NOT NULL AND to_regclass('dri.cei_exclusions') IS NOT NULL")
    if not cur.fetchone()[0]:
        raise RuntimeError("table missing, run: psql -v ON_ERROR_STOP=1 -f sql/008_cei_views.sql "
                           "-f sql/010_kreis_panel.sql")
    observations, excluded = _read_sources(cur)
    rows, scales = build_panel(observations, excluded, load_deflator())
    checks = check_rows(rows, excluded)
    for name, passed, detail in checks:
        print(f"  {'✓' if passed else '✗'} {name}" + (f": {detail}" if detail else ""))
    if not all(passed for _, passed, _ in checks):
        raise RuntimeError("panel checks failed, nothing written")
    return rows, scales


def compute_panel() -> int:
    """Rebuild both tables in one transaction. Returns the number of rows."""
    from psycopg2.extras import execute_values

    from utils.db import get_connection

    print("\nCSRE: Kreis panel on fixed scales")
    with get_connection() as conn:
        cur = conn.cursor()
        rows, scales = _calculate(cur)
        cur.execute("DELETE FROM dri.kreis_panel")
        cur.execute("DELETE FROM dri.kreis_panel_scale")
        execute_values(cur, """
            INSERT INTO dri.kreis_panel_scale
                (indicator_key, transform, unit, ref_year, ref_mean, ref_sd, n_ref, note) VALUES %s
        """, [(key, SPECS[key].transform, SPECS[key].unit, REF_YEAR, *scales[key], SPECS[key].note)
              for key in sorted(scales)])
        execute_values(cur, """
            INSERT INTO dri.kreis_panel
                (region_id, indicator_key, year, value, value_adj, value_t, z, counted, clipped) VALUES %s
        """, rows, page_size=5000)
        conn.commit()
        cur.close()
    print(f"  ✓ {len(rows):,} rows written")
    return len(rows)


def check_panel() -> bool:
    """Recalculate and compare with the stored panel. Writes nothing."""
    from utils.db import get_connection

    print("\nCSRE: check of the Kreis panel")
    with get_connection() as conn:
        cur = conn.cursor()
        rows, scales = _calculate(cur)
        cur.execute("SELECT region_id, indicator_key, year, value, value_adj, value_t, z, counted, clipped "
                    "FROM dri.kreis_panel")
        stored = {r[:3]: r[3:] for r in cur.fetchall()}
        cur.execute("SELECT indicator_key, ref_mean, ref_sd, n_ref FROM dri.kreis_panel_scale")
        stored_scales = {r[0]: r[1:] for r in cur.fetchall()}
        cur.close()

    def same(a: tuple, b: tuple) -> bool:
        return all(math.isclose(x, y, rel_tol=TOLERANCE, abs_tol=TOLERANCE) for x, y in zip(a, b, strict=True))

    calculated = {r[:3]: r[3:] for r in rows}
    different = sum(key not in stored or not same(calculated[key], stored[key]) for key in calculated)
    extra = len(stored.keys() - calculated.keys())
    scales_ok = scales.keys() == stored_scales.keys() and all(same(scales[k], stored_scales[k]) for k in scales)
    ok = different == 0 and extra == 0 and scales_ok
    print(f"  {'✓' if ok else '✗'} Stored panel equals the calculation: {len(stored):,} rows, {different} different or "
          f"missing, {extra} left over, scales {'equal' if scales_ok else 'different'}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Kreis panel on fixed scales (dri.kreis_panel)")
    parser.add_argument("--check", action="store_true", help="compare the stored panel with the sources, write nothing")
    args = parser.parse_args()
    try:
        if args.check:
            return 0 if check_panel() else 1
        compute_panel()
    except (RuntimeError, ValueError) as e:
        print(f"  ✗ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
