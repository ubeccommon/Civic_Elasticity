"""
Proxemic Diffusion Modifier
============================
Computes a per-Kreis conductivity modifier κ(i) ∈ (0, 1.5] that scales
the base diffusion coefficient D in the bistable reaction-diffusion model:

    D_eff(i) = D_base × κ(i)

κ(i) is derived from three proxemic indicators (Hall, 1963) combined with
INKAR population density, operationalising the spatial opportunity theory
of civic interaction:

    κ(i) = κ_baseline × f_access(i) × f_space(i) × f_density(i) × f_mix(i)

Component functions
-------------------
  f_access(i)    Civic venue accessibility modifier.
                 Short distances → κ > 1 (enhanced diffusion).
                 Long distances  → κ < 1 (suppressed diffusion).
                 Source: prox_civic_accessibility (km).

  f_space(i)     Public space per capita modifier.
                 More open gathering territory → higher κ.
                 Source: prox_public_space_pc (ha/1000).

  f_density(i)   Population density optimality modifier.
                 Hall: both extreme crowding (behavioral sink) and extreme
                 isolation (co-presence deficit) suppress civic interaction.
                 Tent function peaked at DENSITY_OPTIMAL (pop/km²).
                 Source: INKAR population density.

  f_mix(i)       Land-use mixing modifier.
                 Higher mixed-use entropy → higher κ.
                 Source: prox_mixed_use_index.

Integration with BistableReactionDiffusion
-------------------------------------------
Two usage patterns are supported:

  Pattern A — at calibration time, bake κ into per_kreis params:
      >>> modifier = ProxemicDiffusionModifier.from_database()
      >>> kappa = modifier.compute_kappa_vector(ags_codes)
      >>> params.per_kreis[ags] = {"D_eff": D_base * kappa[ags]}
      >>> rd.calibrate(states, params=params)

  Pattern B — override the step() method at runtime:
      >>> rd_prox = ProxemicBistableRD(graph, modifier)
      >>> rd_prox.step(state, dt, params)  # applies κ inside the PDE step

The ProxemicBistableRD subclass (Pattern B) is the recommended approach
for DSS dashboard integration as it preserves full model transparency.

References
----------
  Hall, E.T. (1963). A System for the Notation of Proxemic Behavior.
  Hall, E.T. (1966). The Hidden Dimension. Garden City, NY: Doubleday.
  Calhoun, J.B. (1962). Population density and social pathology.
      Scientific American, 206(2), 139-148. [behavioral sink]
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np

# ── project root ──────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))


# ── Tuning constants ──────────────────────────────────────────────────

# Civic accessibility (km): reference distance = Hall's social zone far-phase
# translated to Kreis context.  2 km ≈ comfortable cycling distance to a
# community centre; used to anchor κ_access = 1.0.
ACCESS_REFERENCE_KM: float = 2.0    # κ_access = 1.0 at this distance
ACCESS_DECAY: float = 0.4           # exponential decay rate (km⁻¹)
ACCESS_MAX: float = 1.3             # cap at 30% enhancement for very dense areas

# Public space (ha/1000 pop): reference from WHO guideline of 9 m² per capita
# = 9 ha/1000 pop.  Scales linearly to a cap.
SPACE_REFERENCE_HA: float = 9.0    # κ_space = 1.0 at WHO reference level
SPACE_MAX: float = 1.2             # cap at 20% enhancement

# Population density (pop/km²): tent function parameters
DENSITY_OPTIMAL: float = 1_500.0   # moderate urban density (κ_density peak)
DENSITY_SPARSE: float = 50.0       # below this: isolation deficit kicks in
DENSITY_CROWDED: float = 8_000.0   # above this: behavioral sink risk
DENSITY_FLOOR: float = 0.5         # minimum κ_density at extremes

# Mixed-use index: linear scale from [0, 1] to [κ_min, κ_max]
MIX_MIN: float = 0.8               # pure single-use landscape
MIX_MAX: float = 1.2               # maximum mixing

# Component weights for geometric mean
WEIGHTS = {
    "access":  0.35,
    "space":   0.25,
    "density": 0.25,
    "mix":     0.15,
}

# κ is capped to avoid numerical instability in the PDE solver
KAPPA_FLOOR: float = 0.2
KAPPA_CEIL: float = 1.5


# ── Component functions ───────────────────────────────────────────────

def f_accessibility(dist_km: Optional[float]) -> float:
    """
    Civic venue accessibility modifier.

    κ_access = min(ACCESS_MAX, exp(-ACCESS_DECAY × max(0, dist - ref)))
             × exp(+ACCESS_DECAY × max(0, ref - dist))

    Simplifies to:
        κ_access = min(ACCESS_MAX, exp(ACCESS_DECAY × (ref - dist)))

    At dist = ref → κ = 1.0
    At dist < ref → κ > 1.0 (up to ACCESS_MAX)
    At dist > ref → κ < 1.0 (exponential decay)

    None (missing data) → returns 1.0 (neutral; no modifier applied).
    """
    if dist_km is None or np.isnan(dist_km):
        return 1.0
    kappa = np.exp(ACCESS_DECAY * (ACCESS_REFERENCE_KM - dist_km))
    return float(np.clip(kappa, KAPPA_FLOOR, ACCESS_MAX))


def f_public_space(space_ha_per_1000: Optional[float]) -> float:
    """
    Public open space per capita modifier.

    κ_space = min(SPACE_MAX, space / SPACE_REFERENCE_HA)

    At space = reference → κ = 1.0.
    Linear below reference; capped above.
    """
    if space_ha_per_1000 is None or np.isnan(space_ha_per_1000):
        return 1.0
    kappa = space_ha_per_1000 / SPACE_REFERENCE_HA
    return float(np.clip(kappa, KAPPA_FLOOR, SPACE_MAX))


def f_density_optimality(pop_per_km2: Optional[float]) -> float:
    """
    Population density optimality modifier (tent function).

    Operationalises Hall's insight that both overcrowding (behavioral sink)
    and extreme sparsity (co-presence deficit) suppress civic interaction.

    The tent function has its peak at DENSITY_OPTIMAL and declines
    symmetrically (in log-density space) toward DENSITY_FLOOR at the
    extremes DENSITY_SPARSE and DENSITY_CROWDED.

                  1.0 ─────────────▲─────────────
                                  / \\
                                 /   \\
      DENSITY_FLOOR ────────────/     \\────────────
                           SPARSE    CROWDED
    """
    if pop_per_km2 is None or np.isnan(pop_per_km2) or pop_per_km2 <= 0:
        return 1.0

    log_d = np.log(pop_per_km2 + 1)
    log_opt = np.log(DENSITY_OPTIMAL + 1)
    log_sparse = np.log(DENSITY_SPARSE + 1)
    log_crowded = np.log(DENSITY_CROWDED + 1)

    if log_d <= log_opt:
        # Rising slope: sparse → optimal
        t = (log_d - log_sparse) / max(log_opt - log_sparse, 1e-9)
        kappa = DENSITY_FLOOR + (1.0 - DENSITY_FLOOR) * np.clip(t, 0.0, 1.0)
    else:
        # Falling slope: optimal → crowded
        t = (log_crowded - log_d) / max(log_crowded - log_opt, 1e-9)
        kappa = DENSITY_FLOOR + (1.0 - DENSITY_FLOOR) * np.clip(t, 0.0, 1.0)

    return float(np.clip(kappa, DENSITY_FLOOR, 1.0))


def f_mixed_use(mix_index: Optional[float]) -> float:
    """
    Land-use mixing modifier.

    Linear interpolation: 0 → MIX_MIN, 1 → MIX_MAX.
    """
    if mix_index is None or np.isnan(mix_index):
        return 1.0
    kappa = MIX_MIN + (MIX_MAX - MIX_MIN) * np.clip(mix_index, 0.0, 1.0)
    return float(kappa)


def weighted_geometric_mean(components: dict, weights: dict) -> float:
    """
    Compute weighted geometric mean of component κ values.

    κ = Π( κ_i ^ w_i )  with Σ w_i = 1

    The geometric mean ensures that a very low value in any one component
    has a moderating (not annihilating) effect on the overall κ.
    """
    log_kappa = 0.0
    total_weight = sum(weights.values())
    for key, w in weights.items():
        val = components.get(key, 1.0)
        log_kappa += (w / total_weight) * np.log(max(val, 1e-9))
    return float(np.exp(log_kappa))


# ── Main modifier class ───────────────────────────────────────────────

@dataclass
class KappaRecord:
    """Computed κ components for a single Kreis."""
    ags_code: str
    kappa: float
    kappa_access: float
    kappa_space: float
    kappa_density: float
    kappa_mix: float
    # Raw inputs (stored for audit / dashboard display)
    civic_accessibility_km: Optional[float] = None
    public_space_ha_per_1000: Optional[float] = None
    pop_density_per_km2: Optional[float] = None
    mixed_use_index: Optional[float] = None


class ProxemicDiffusionModifier:
    """
    Computes and stores per-Kreis κ(i) modifier vectors.

    Typical workflow
    ----------------
    >>> modifier = ProxemicDiffusionModifier.from_database()
    >>> kappa_vec = modifier.compute_kappa_vector(ags_codes)
    >>> D_eff = D_base * kappa_vec          # shape (n_kreise,)
    """

    def __init__(self, records: List[KappaRecord]):
        self._records: Dict[str, KappaRecord] = {r.ags_code: r for r in records}

    # ── Constructors ─────────────────────────────────────────────────

    @classmethod
    def from_database(
        cls,
        use_cached: bool = True,
        model_version: str = "proxemic_v1",
    ) -> "ProxemicDiffusionModifier":
        """
        Load proxemic indicators from the database and compute κ.

        If use_cached=True and proxemic_diffusion_params already has rows
        for today's date, returns those directly without recomputing.

        Parameters
        ----------
        use_cached : bool
            Use pre-computed κ from dri.proxemic_diffusion_params if available.
        model_version : str
            Version tag for cache lookup and storage.
        """
        from utils.db import get_connection
        from datetime import date

        if use_cached:
            with get_connection() as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT ags_code, kappa,
                           kappa_accessibility, kappa_public_space,
                           kappa_density, kappa_mixed_use
                    FROM dri.proxemic_diffusion_params
                    WHERE calibration_date = CURRENT_DATE
                      AND model_version = %s
                """, (model_version,))
                rows = cur.fetchall()
                cur.close()

            if rows:
                records = [
                    KappaRecord(
                        ags_code=r[0], kappa=r[1],
                        kappa_access=r[2] or 1.0,
                        kappa_space=r[3] or 1.0,
                        kappa_density=r[4] or 1.0,
                        kappa_mix=r[5] or 1.0,
                    )
                    for r in rows
                ]
                print(f"  ✓ Loaded {len(records)} cached κ values "
                      f"(proxemic_diffusion_params, {date.today()})")
                return cls(records)

        # Recompute from raw indicators
        print("  Computing proxemic κ from raw indicators ...")
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT
                    ags_code,
                    civic_accessibility_km,
                    public_space_ha_per_1000,
                    mixed_use_index,
                    pop_density_per_km2
                FROM dri.v_proxemic_indicators
            """)
            rows = cur.fetchall()
            cur.close()

        if not rows:
            print("  ⚠ No proxemic indicator data found — returning neutral κ=1.0")
            return cls([])

        records = []
        for (ags, access, space, mix, density) in rows:
            ka = f_accessibility(access)
            ks = f_public_space(space)
            kd = f_density_optimality(density)
            km = f_mixed_use(mix)

            components = {
                "access": ka, "space": ks,
                "density": kd, "mix": km,
            }
            kappa = np.clip(
                weighted_geometric_mean(components, WEIGHTS),
                KAPPA_FLOOR, KAPPA_CEIL
            )

            records.append(KappaRecord(
                ags_code=ags,
                kappa=float(kappa),
                kappa_access=ka,
                kappa_space=ks,
                kappa_density=kd,
                kappa_mix=km,
                civic_accessibility_km=access,
                public_space_ha_per_1000=space,
                pop_density_per_km2=density,
                mixed_use_index=mix,
            ))

        modifier = cls(records)
        modifier.save_to_database(model_version=model_version)
        return modifier

    @classmethod
    def neutral(cls, ags_codes: Sequence[str]) -> "ProxemicDiffusionModifier":
        """Return a modifier with κ=1.0 for all Kreise (null baseline)."""
        records = [
            KappaRecord(
                ags_code=ags, kappa=1.0,
                kappa_access=1.0, kappa_space=1.0,
                kappa_density=1.0, kappa_mix=1.0,
            )
            for ags in ags_codes
        ]
        return cls(records)

    # ── Core methods ─────────────────────────────────────────────────

    def kappa(self, ags_code: str) -> float:
        """Return κ for a single Kreis; defaults to 1.0 if not found."""
        rec = self._records.get(ags_code)
        return rec.kappa if rec else 1.0

    def compute_kappa_vector(self, ags_codes: Sequence[str]) -> np.ndarray:
        """
        Return κ as a numpy array aligned to ags_codes ordering.

        Parameters
        ----------
        ags_codes : sequence of str
            Ordered list of AGS codes matching the DSS SystemState.ags_index.

        Returns
        -------
        np.ndarray, shape (n,)
            κ(i) for each Kreis. Missing entries default to 1.0.
        """
        return np.array([self.kappa(ags) for ags in ags_codes])

    def apply_to_laplacian(
        self,
        L: np.ndarray,
        ags_codes: Sequence[str],
    ) -> np.ndarray:
        """
        Return κ-weighted graph Laplacian: L_eff(i,j) = κ(i) × L(i,j).

        This makes diffusion from each node proportional to that node's
        spatial opportunity score, capturing the proxemic insight that
        civic signals originate more readily from high-κ environments.

        Parameters
        ----------
        L : np.ndarray, shape (n, n)
            Standard graph Laplacian from KreisGraph.
        ags_codes : sequence of str
            Row/column ordering of L.

        Returns
        -------
        np.ndarray, shape (n, n)
        """
        kappa_vec = self.compute_kappa_vector(ags_codes)
        # Left-multiply: row i scaled by κ(i)
        return kappa_vec[:, np.newaxis] * L

    # ── Persistence ──────────────────────────────────────────────────

    def save_to_database(self, model_version: str = "proxemic_v1") -> int:
        """
        Persist computed κ records to dri.proxemic_diffusion_params.

        Returns count of rows upserted.
        """
        from utils.db import get_connection

        if not self._records:
            return 0

        with get_connection() as conn:
            cur = conn.cursor()
            count = 0
            for rec in self._records.values():
                cur.execute("""
                    INSERT INTO dri.proxemic_diffusion_params
                        (ags_code, kappa,
                         kappa_accessibility, kappa_public_space,
                         kappa_density, kappa_mixed_use,
                         model_version)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (ags_code, calibration_date, model_version)
                    DO UPDATE SET
                        kappa               = EXCLUDED.kappa,
                        kappa_accessibility = EXCLUDED.kappa_accessibility,
                        kappa_public_space  = EXCLUDED.kappa_public_space,
                        kappa_density       = EXCLUDED.kappa_density,
                        kappa_mixed_use     = EXCLUDED.kappa_mixed_use
                """, (
                    rec.ags_code, rec.kappa,
                    rec.kappa_access, rec.kappa_space,
                    rec.kappa_density, rec.kappa_mix,
                    model_version,
                ))
                count += 1
            conn.commit()
            cur.close()

        print(f"  ✓ Saved {count} κ records to dri.proxemic_diffusion_params")
        return count

    # ── Diagnostics ──────────────────────────────────────────────────

    def summary(self) -> dict:
        """Return summary statistics of the κ distribution."""
        if not self._records:
            return {"n": 0}
        kappas = np.array([r.kappa for r in self._records.values()])
        return {
            "n":        len(kappas),
            "mean":     float(np.mean(kappas)),
            "std":      float(np.std(kappas)),
            "min":      float(np.min(kappas)),
            "p25":      float(np.percentile(kappas, 25)),
            "median":   float(np.median(kappas)),
            "p75":      float(np.percentile(kappas, 75)),
            "max":      float(np.max(kappas)),
            "n_suppressed":  int(np.sum(kappas < 0.8)),   # κ < 0.8
            "n_enhanced":    int(np.sum(kappas > 1.1)),   # κ > 1.1
        }

    def bottom_n(self, n: int = 10) -> List[KappaRecord]:
        """Return n Kreise with lowest κ (highest diffusion suppression)."""
        return sorted(self._records.values(), key=lambda r: r.kappa)[:n]

    def top_n(self, n: int = 10) -> List[KappaRecord]:
        """Return n Kreise with highest κ (strongest civic signal propagation)."""
        return sorted(self._records.values(), key=lambda r: r.kappa, reverse=True)[:n]


# ── Subclass: Proxemic-aware BistableReactionDiffusion ───────────────

class ProxemicBistableRD:
    """
    Drop-in wrapper around BistableReactionDiffusion that applies the
    proxemic κ modifier to the diffusion term at each time step.

    D_eff(i) = D_base × κ(i)

    Usage
    -----
    >>> from csre.dss.models.bistable_rd import BistableReactionDiffusion
    >>> from csre.dss.spatial.graph import KreisGraph
    >>> graph = KreisGraph(...)
    >>> modifier = ProxemicDiffusionModifier.from_database()
    >>> rd = ProxemicBistableRD(graph, modifier)
    >>> result = rd.forecast(state, scenario, params)
    """

    def __init__(self, graph, modifier: ProxemicDiffusionModifier):
        # Import here to avoid circular import at module level
        from csre.dss.models.bistable_rd import BistableReactionDiffusion
        self._rd = BistableReactionDiffusion(graph=graph)
        self._modifier = modifier
        self._graph = graph

        # Expose model metadata from wrapped class
        self.name = "proxemic_bistable_rd"
        self.family = self._rd.family
        self.layer = self._rd.layer

    def default_params(self, n_kreise: int = 0):
        return self._rd.default_params(n_kreise)

    def calibrate(self, states, params=None):
        return self._rd.calibrate(states, params)

    def step(self, state, dt: float, params):
        """
        One explicit Euler step with proxemic κ applied to diffusion.

        Replaces the homogeneous -D·L·θ term with -D·κ(i)·L·θ,
        where κ(i) is the per-Kreis proxemic conductivity modifier.
        """
        import numpy as np
        from csre.dss.base import SystemState

        theta = state.to_vector("theta_c")
        n = len(theta)

        if n == 0:
            return state

        gp = params.global_params
        D = gp.get("D", 0.05)
        r = gp.get("r", 1.0)
        theta_crit = gp.get("theta_crit", 0.35)
        theta_r = gp.get("theta_r", 0.05)
        theta_s = gp.get("theta_s", 0.95)
        K_s = gp.get("K_s", 1.0)
        n_vg = gp.get("n_vg", 2.0)
        use_vg = bool(gp.get("use_vg_diffusion", True))

        # κ vector aligned to state.ags_index
        kappa = self._modifier.compute_kappa_vector(state.ags_index)

        from csre.dss.models.bistable_rd import (
            cubic_bistable,
            n_substeps,
            van_genuchten_conductivity,
        )

        # Graph Laplacian
        if (self._graph is not None and
                self._graph.adjacency is not None):
            L = self._graph.laplacian()
            degree_max = float(self._graph.adjacency.sum(axis=1).max())
        else:
            L = np.zeros((n, n))
            degree_max = 0.0

        # Number of sub-steps that keeps the explicit step stable
        d_max = D * float(np.max(kappa)) * (K_s if use_vg else 1.0)
        n_sub = n_substeps(dt, d_max, degree_max)
        dt_sub = dt / n_sub

        theta_new = theta
        for _ in range(n_sub):
            # Van Genuchten conductivity (saturation-dependent)
            if use_vg:
                K_vg = van_genuchten_conductivity(
                    theta_new, K_s=K_s, theta_r=theta_r, theta_s=theta_s, n_vg=n_vg
                )
            else:
                K_vg = np.ones(n)

            # ── Proxemic diffusion term: -D × κ(i) × K_vg(i) × (L·θ)(i) ──
            # Element-wise: each node i uses its own effective diffusivity
            D_eff = D * kappa * K_vg          # shape (n,)
            Ltheta = L @ theta_new             # L = degree - adjacency
            diffusion = -D_eff * Ltheta        # minus sign: each Kreis moves toward its neighbours

            # ── Reaction term (unchanged from base model) ──────────────
            reaction = cubic_bistable(theta_new, theta_crit, theta_r, theta_s, r)

            # ── Euler sub-step ─────────────────────────────────────────
            theta_new = np.clip(theta_new + dt_sub * (diffusion + reaction), 0.0, 1.0)

        # Reconstruct SystemState
        new_kreise = {}
        for i, ags in enumerate(state.ags_index):
            ks = state.kreise[ags].__class__(
                ags_code=ags,
                year=state.year,
                theta_c=float(theta_new[i]),
            )
            # Copy any extra fields from original KreisState
            new_kreise[ags] = ks

        return state.__class__(
            year=state.year,
            kreise=new_kreise,
            adjacency=state.adjacency,
            ags_index=state.ags_index,
        )

    def forecast(self, initial_state, scenario, params=None):
        """Run scenario forecast using the proxemic-aware step function."""
        if params is None:
            params = self.default_params(initial_state.n_kreise)

        dt = scenario.dt
        n_steps = int((scenario.t_end - scenario.t_start) / dt)

        # Apply scenario parameter overrides
        if scenario.interventions:
            import copy
            params = copy.deepcopy(params)
            params.global_params.update(scenario.interventions)

        from csre.dss.base import ForecastResult
        states = [initial_state]
        timesteps = [float(scenario.t_start)]

        current = initial_state
        for k in range(n_steps):
            t = scenario.t_start + (k + 1) * dt
            current = self.step(current, dt, params)
            states.append(current)
            timesteps.append(t)

        return ForecastResult(
            model_name=self.name,
            scenario=scenario,
            timesteps=timesteps,
            states=states,
            diagnostics={},
        )

    def compute_kappa_diagnostics(self, ags_codes: list) -> dict:
        """
        Return a diagnostic dict of κ statistics for the DSS dashboard.

        Suitable for display in the Proxemics page.
        """
        summary = self._modifier.summary()
        bottom = self._modifier.bottom_n(5)
        top = self._modifier.top_n(5)
        return {
            "summary": summary,
            "most_suppressed": [
                {"ags": r.ags_code, "kappa": r.kappa,
                 "access": r.kappa_access, "space": r.kappa_space,
                 "density": r.kappa_density, "mix": r.kappa_mix}
                for r in bottom
            ],
            "most_enhanced": [
                {"ags": r.ags_code, "kappa": r.kappa,
                 "access": r.kappa_access, "space": r.kappa_space,
                 "density": r.kappa_density, "mix": r.kappa_mix}
                for r in top
            ],
        }

    # Delegate anything else to the wrapped model
    def __getattr__(self, name):
        return getattr(self._rd, name)


# ── Standalone diagnostic script ─────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Proxemic Diffusion Modifier — diagnostics"
    )
    parser.add_argument(
        "--recompute", action="store_true",
        help="Ignore cached κ values and recompute from raw indicators"
    )
    parser.add_argument(
        "--top-n", type=int, default=10,
        help="Show top N enhanced and suppressed Kreise"
    )
    args = parser.parse_args()

    print("\nProxemic Diffusion Modifier — Diagnostic Run")
    print("=" * 50)

    modifier = ProxemicDiffusionModifier.from_database(
        use_cached=not args.recompute
    )
    stats = modifier.summary()

    print(f"\nκ distribution (n={stats.get('n', 0)}):")
    for k, v in stats.items():
        if k != "n":
            print(f"  {k:20s}: {v:.4f}" if isinstance(v, float) else
                  f"  {k:20s}: {v}")

    print(f"\nTop {args.top_n} enhanced Kreise (κ → highest diffusion):")
    for rec in modifier.top_n(args.top_n):
        print(f"  {rec.ags_code}  κ={rec.kappa:.3f}  "
              f"(access={rec.kappa_access:.2f}, space={rec.kappa_space:.2f}, "
              f"density={rec.kappa_density:.2f}, mix={rec.kappa_mix:.2f})")

    print(f"\nBottom {args.top_n} suppressed Kreise (κ → lowest diffusion):")
    for rec in modifier.bottom_n(args.top_n):
        print(f"  {rec.ags_code}  κ={rec.kappa:.3f}  "
              f"(access={rec.kappa_access:.2f}, space={rec.kappa_space:.2f}, "
              f"density={rec.kappa_density:.2f}, mix={rec.kappa_mix:.2f})")
