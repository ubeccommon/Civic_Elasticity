"""
CSRE DSS — Database Loader
============================

Bridges the existing dri.* tables and the DSS data structures.
Uses the project's utils/db.py connection patterns.

    load_system_state()     → SystemState from dri.observations + dri.resilience_index
    save_forecast()         → ForecastResult → dri.dss_forecasts
    save_model_params()     → ModelParameters → dri.dss_model_params
    save_scenario()         → Scenario → dri.dss_scenarios
"""

from __future__ import annotations

import json
from datetime import date
from typing import Optional

import numpy as np

from csre.dss.base import (
    ForecastResult,
    KreisState,
    ModelParameters,
    Scenario,
    SystemState,
)


def load_system_state(year: Optional[int] = None) -> SystemState:
    """Load a SystemState from the database for a given year.

    Constructs θ_c from the overall resilience score at Kreis level.
    Falls back to layer scores and normalized indicator scores
    where composite scores aren't yet computed.

    Parameters
    ----------
    year : int, optional
        Target year. If None, uses the latest available.

    Returns
    -------
    SystemState
    """
    from utils.db import get_connection

    with get_connection() as conn:
        cur = conn.cursor()

        # Determine target year
        if year is None:
            cur.execute("""
                SELECT MAX(EXTRACT(YEAR FROM observed_date))::int
                FROM dri.resilience_index
                WHERE region_id IN (
                    SELECT id FROM dri.regions WHERE level = 'kreis'
                )
            """)
            row = cur.fetchone()
            if row and row[0]:
                year = int(row[0])
            else:
                # Fallback: latest observation year for any Kreis indicator
                cur.execute("""
                    SELECT MAX(EXTRACT(YEAR FROM o.observed_date))::int
                    FROM dri.observations o
                    JOIN dri.regions r ON r.id = o.region_id
                    WHERE r.level = 'kreis'
                """)
                row = cur.fetchone()
                year = int(row[0]) if row and row[0] else 2023

        # Load Kreis resilience scores
        cur.execute("""
            SELECT
                r.ags_code,
                r.name,
                ri.overall_score,
                ri.surface_score,
                ri.percolation_score,
                ri.deep_score
            FROM dri.resilience_index ri
            JOIN dri.regions r ON r.id = ri.region_id
            WHERE r.level = 'kreis'
              AND EXTRACT(YEAR FROM ri.observed_date) = %s
            ORDER BY r.ags_code
        """, (year,))
        ri_rows = cur.fetchall()

        # If no Kreis-level resilience index, try normalized scores directly
        if not ri_rows:
            return _load_from_normalized_scores(conn, year)

        kreise = {}
        ags_index = []

        for row in ri_rows:
            ags, name, overall, surface, percolation, deep = row
            theta_c = float(overall) if overall is not None else np.nan

            kreise[ags] = KreisState(
                ags_code=ags,
                year=year,
                theta_c=theta_c,
                layer_scores={
                    "surface": float(surface) if surface is not None else np.nan,
                    "percolation": float(percolation) if percolation is not None else np.nan,
                    "deep": float(deep) if deep is not None else np.nan,
                },
                metadata={"name": name},
            )
            ags_index.append(ags)

        # CEI: the published index (website, WMS), one value per Kreis from the latest
        # value of each indicator. Not dri.civic_elasticity_index, which also holds
        # association data, Land-level copies and net migration in every Kreis.
        cur.execute("""
            SELECT
                ags_code,
                cei_score,
                assoc_regen_score,
                bridging_capital_score,
                norm_renego_score
            FROM dri.v_cei_kreis_only_3035
        """)
        for row in cur.fetchall():
            ags = row[0]
            if ags in kreise:
                kreise[ags].cei_score = float(row[1]) if row[1] is not None else np.nan
                kreise[ags].engagement = float(row[1]) if row[1] is not None else np.nan

        # Load spatial adjacency if available
        adjacency = _load_adjacency(conn, ags_index)

        cur.close()

    return SystemState(
        year=year,
        kreise=kreise,
        adjacency=adjacency,
        ags_index=ags_index,
    )


def _load_from_normalized_scores(conn, year: int) -> SystemState:
    """Fallback: construct θ_c from mean of normalized scores per Kreis."""
    cur = conn.cursor()
    cur.execute("""
        SELECT
            r.ags_code,
            r.name,
            AVG(ns.score) AS mean_score,
            COUNT(DISTINCT ns.indicator_id) AS n_indicators
        FROM dri.normalized_scores ns
        JOIN dri.regions r ON r.id = ns.region_id
        WHERE r.level = 'kreis'
          AND EXTRACT(YEAR FROM ns.observed_date) = %s
          AND ns.normalization = 'minmax'
        GROUP BY r.ags_code, r.name
        ORDER BY r.ags_code
    """, (year,))

    kreise = {}
    ags_index = []

    for row in cur.fetchall():
        ags, name, mean_score, n_ind = row
        theta_c = float(mean_score) if mean_score is not None else np.nan

        kreise[ags] = KreisState(
            ags_code=ags,
            year=year,
            theta_c=theta_c,
            metadata={"name": name, "n_indicators": int(n_ind)},
        )
        ags_index.append(ags)

    adjacency = _load_adjacency(conn, ags_index)
    cur.close()

    return SystemState(
        year=year,
        kreise=kreise,
        adjacency=adjacency,
        ags_index=ags_index,
    )


def _load_adjacency(conn, ags_index: list[str]) -> Optional[np.ndarray]:
    """Load spatial adjacency matrix from PostGIS geometry.

    Uses ST_DWithin with a small buffer (~100m) instead of ST_Touches,
    because administrative boundary polygons often have tiny gaps that
    defeat exact topology checks.
    """
    if not ags_index:
        return None

    cur = conn.cursor()

    # Check if geometries exist
    cur.execute("""
        SELECT COUNT(*) FROM dri.regions
        WHERE level = 'kreis' AND geom IS NOT NULL
    """)
    n_with_geom = cur.fetchone()[0]
    if n_with_geom < 10:
        cur.close()
        return None

    # Detect SRID to choose appropriate buffer distance
    cur.execute("""
        SELECT ST_SRID(geom) FROM dri.regions
        WHERE level = 'kreis' AND geom IS NOT NULL LIMIT 1
    """)
    srid = cur.fetchone()[0]

    # Buffer distance: ~100m in whatever units the SRID uses
    if srid == 4326:
        buffer_dist = 0.001  # ~111m at equator, ~70m at 50°N — fine for adjacency
    elif srid in (25832, 25833, 3035, 32632, 32633):
        buffer_dist = 100.0  # meters for projected CRS
    else:
        buffer_dist = 0.001  # fallback to degrees

    n = len(ags_index)
    ags_to_idx = {ags: i for i, ags in enumerate(ags_index)}
    adjacency = np.zeros((n, n), dtype=np.float64)

    # ST_DWithin catches neighbors even with tiny boundary gaps.
    # The area overlap check (< 0.1) excludes pairs where one
    # polygon substantially overlaps the other (parent-child).
    cur.execute("""
        SELECT a.ags_code, b.ags_code
        FROM dri.regions a, dri.regions b
        WHERE a.level = 'kreis' AND b.level = 'kreis'
          AND a.geom IS NOT NULL AND b.geom IS NOT NULL
          AND a.ags_code < b.ags_code
          AND ST_DWithin(a.geom, b.geom, %s)
          AND (ST_Area(ST_Intersection(a.geom, b.geom))
               / GREATEST(ST_Area(a.geom), 0.0001)) < 0.1
    """, (buffer_dist,))
    for ags_a, ags_b in cur.fetchall():
        if ags_a in ags_to_idx and ags_b in ags_to_idx:
            i, j = ags_to_idx[ags_a], ags_to_idx[ags_b]
            adjacency[i, j] = 1.0
            adjacency[j, i] = 1.0

    n_edges = int(adjacency.sum() / 2)
    avg_degree = adjacency.sum(axis=1).mean()

    # Warn if still sparse (expect ~1200+ edges for 400 Kreise)
    if n_edges < n and n > 50:
        print(f"    ⚠ Spatial graph sparse: {n_edges} edges, "
              f"avg degree {avg_degree:.1f} for {n} Kreise")
        print(f"      Expected ~{n * 3} edges. Check geometry quality "
              f"(SRID={srid}, buffer={buffer_dist})")
        # Fallback: try geography-based distance if SRID=4326
        if srid == 4326 and n_edges < n:
            print(f"      Trying geography cast with 500m buffer...")
            adjacency_geo = np.zeros((n, n), dtype=np.float64)
            cur.execute("""
                SELECT a.ags_code, b.ags_code
                FROM dri.regions a, dri.regions b
                WHERE a.level = 'kreis' AND b.level = 'kreis'
                  AND a.geom IS NOT NULL AND b.geom IS NOT NULL
                  AND a.ags_code < b.ags_code
                  AND ST_DWithin(a.geom::geography, b.geom::geography, 500)
            """)
            for ags_a, ags_b in cur.fetchall():
                if ags_a in ags_to_idx and ags_b in ags_to_idx:
                    i, j = ags_to_idx[ags_a], ags_to_idx[ags_b]
                    adjacency_geo[i, j] = 1.0
                    adjacency_geo[j, i] = 1.0

            n_edges_geo = int(adjacency_geo.sum() / 2)
            if n_edges_geo > n_edges:
                print(f"      ✓ Geography fallback: {n_edges_geo} edges "
                      f"(avg degree {adjacency_geo.sum(axis=1).mean():.1f})")
                adjacency = adjacency_geo

    cur.close()
    return adjacency


def load_historical_states(year_start: int = 2000,
                           year_end: int = 2025) -> list[SystemState]:
    """Load a time series of SystemStates for model calibration.

    Parameters
    ----------
    year_start, year_end : int
        Year range to load.

    Returns
    -------
    list[SystemState]
        Ordered by year ascending.
    """
    from utils.db import get_connection

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT DISTINCT EXTRACT(YEAR FROM observed_date)::int AS yr
            FROM dri.observations o
            JOIN dri.regions r ON r.id = o.region_id
            WHERE r.level = 'kreis'
              AND EXTRACT(YEAR FROM observed_date) BETWEEN %s AND %s
            ORDER BY yr
        """, (year_start, year_end))
        years = [row[0] for row in cur.fetchall()]
        cur.close()

    states = []
    for yr in years:
        try:
            s = load_system_state(yr)
            if s.n_kreise > 0:
                states.append(s)
        except Exception:
            continue

    return states


# ─── Save Functions ────────────────────────────────────────────────────

def save_scenario(scenario: Scenario) -> int:
    """Persist a Scenario definition. Returns scenario id."""
    from utils.db import get_connection

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO dri.dss_scenarios (name, description, t_start, t_end, dt, interventions)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (name) DO UPDATE SET
                description = EXCLUDED.description,
                t_start = EXCLUDED.t_start,
                t_end = EXCLUDED.t_end,
                dt = EXCLUDED.dt,
                interventions = EXCLUDED.interventions
            RETURNING id
        """, (
            scenario.name,
            scenario.description,
            scenario.t_start,
            scenario.t_end,
            scenario.dt,
            json.dumps(_make_json_safe(scenario.interventions)),
        ))
        scenario_id = cur.fetchone()[0]
        conn.commit()
        cur.close()
        return scenario_id


def save_model_params(params: ModelParameters,
                      calibrated_from: Optional[date] = None,
                      calibrated_to: Optional[date] = None) -> int:
    """Persist calibrated model parameters. Returns params id."""
    from utils.db import get_connection

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO dri.dss_model_params
                (model_name, scope, global_params, per_kreis,
                 fit_diagnostics, calibrated_from, calibrated_to)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (model_name, calibrated_to) DO UPDATE SET
                global_params = EXCLUDED.global_params,
                per_kreis = EXCLUDED.per_kreis,
                fit_diagnostics = EXCLUDED.fit_diagnostics
            RETURNING id
        """, (
            params.model_name,
            params.scope.name.lower(),
            json.dumps(params.global_params),
            json.dumps(params.per_kreis),
            json.dumps(params.fit_diagnostics),
            calibrated_from,
            calibrated_to,
        ))
        params_id = cur.fetchone()[0]
        conn.commit()
        cur.close()
        return params_id


def save_forecast(result: ForecastResult, scenario_id: int,
                  params_id: Optional[int] = None) -> int:
    """Persist a ForecastResult. Returns run id."""
    from utils.db import get_connection
    from psycopg2.extras import execute_values

    with get_connection() as conn:
        cur = conn.cursor()

        # Create run record
        cur.execute("""
            INSERT INTO dri.dss_forecast_runs
                (model_name, scenario_id, params_id, status, diagnostics)
            VALUES (%s, %s, %s, 'running', %s)
            RETURNING id
        """, (
            result.model_name,
            scenario_id,
            params_id,
            json.dumps(_make_json_safe(result.diagnostics)),
        ))
        run_id = cur.fetchone()[0]

        # Insert forecast values
        rows = []
        for state in result.states:
            for ags in state.ags_index:
                ks = state.kreise.get(ags)
                if ks is None:
                    continue
                rows.append((
                    run_id,
                    ags,
                    float(state.year),
                    float(ks.theta_c) if not np.isnan(ks.theta_c) else None,
                    float(ks.stress) if not np.isnan(ks.stress) else None,
                    float(ks.engagement) if not np.isnan(ks.engagement) else None,
                ))

        if rows:
            execute_values(cur, """
                INSERT INTO dri.dss_forecasts
                    (run_id, ags_code, forecast_year, theta_c, stress, engagement)
                VALUES %s
                ON CONFLICT (run_id, ags_code, forecast_year) DO UPDATE SET
                    theta_c = EXCLUDED.theta_c,
                    stress = EXCLUDED.stress,
                    engagement = EXCLUDED.engagement
            """, rows)

        # Save model indicators from final state
        if result.states:
            # Get model and compute indicators
            from csre.dss.registry import registry
            try:
                model = registry.get(result.model_name)
                indicators = model.compute_indicators(result.states[-1])
                for key, val in indicators.items():
                    if isinstance(val, (list, dict)):
                        cur.execute("""
                            INSERT INTO dri.dss_indicators
                                (run_id, model_name, indicator_key, value_text)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (run_id, model_name, indicator_key)
                            DO UPDATE SET value_text = EXCLUDED.value_text
                        """, (run_id, result.model_name, key, json.dumps(_make_json_safe(val))))
                    elif isinstance(val, (int, float)) and not np.isnan(val):
                        cur.execute("""
                            INSERT INTO dri.dss_indicators
                                (run_id, model_name, indicator_key, value)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (run_id, model_name, indicator_key)
                            DO UPDATE SET value = EXCLUDED.value
                        """, (run_id, result.model_name, key, float(val)))
                    elif isinstance(val, str):
                        cur.execute("""
                            INSERT INTO dri.dss_indicators
                                (run_id, model_name, indicator_key, value_text)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (run_id, model_name, indicator_key)
                            DO UPDATE SET value_text = EXCLUDED.value_text
                        """, (run_id, result.model_name, key, val))
            except Exception:
                pass  # indicators are optional

        # Mark run complete
        cur.execute("""
            UPDATE dri.dss_forecast_runs
            SET status = 'success', completed_at = NOW()
            WHERE id = %s
        """, (run_id,))

        conn.commit()
        cur.close()
        return run_id


def _make_json_safe(obj):
    """Convert numpy types and callables for JSON serialization."""
    if isinstance(obj, dict):
        return {str(k): _make_json_safe(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [_make_json_safe(v) for v in obj]
    elif isinstance(obj, (np.integer,)):
        return int(obj)
    elif isinstance(obj, (np.floating,)):
        return float(obj) if not np.isnan(obj) else None
    elif isinstance(obj, np.ndarray):
        return obj.tolist()
    elif callable(obj):
        return "<callable>"
    return obj


# apply_civic_step2: adjacency cache
# The Kreis adjacency is the same for every year; without this it was computed
# once per year (ST_Intersection on detailed boundaries, minutes each time).
_load_adjacency_uncached = _load_adjacency
_ADJACENCY_CACHE = {}


def _load_adjacency(conn, ags_index):
    key = tuple(ags_index or ())
    if key not in _ADJACENCY_CACHE:
        _ADJACENCY_CACHE[key] = _load_adjacency_uncached(conn, ags_index)
    a = _ADJACENCY_CACHE[key]
    return None if a is None else a.copy()
