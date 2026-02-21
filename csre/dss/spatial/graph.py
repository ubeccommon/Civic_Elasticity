"""
CSRE Decision Support System — Spatial Graph
=============================================

Builds the Kreis adjacency graph from PostGIS geometries.
Falls back to a synthetic graph for testing when no DB is available.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class KreisGraph:
    """Spatial graph of German Kreise.

    Attributes
    ----------
    ags_codes : list[str]
        Ordered list of AGS codes (defines row/col order in matrices).
    adjacency : np.ndarray
        Binary adjacency matrix (N×N).  A[i,j] = 1 if Kreise i and j
        share a border (ST_Touches).
    weights : np.ndarray
        Row-normalized spatial weight matrix.  W[i,j] = 1/degree(i)
        for neighbors, 0 otherwise.  Used for spatial diffusion.
    coords : dict[str, tuple[float, float]]
        Centroid coordinates {ags: (lat, lon)} for visualization.
    names : dict[str, str]
        Kreis names {ags: name}.
    """
    ags_codes: list[str]
    adjacency: np.ndarray
    weights: np.ndarray
    coords: dict[str, tuple[float, float]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)

    @property
    def n(self) -> int:
        return len(self.ags_codes)

    def ags_to_idx(self, ags: str) -> int:
        return self.ags_codes.index(ags)

    def idx_to_ags(self, idx: int) -> str:
        return self.ags_codes[idx]

    def neighbors(self, ags: str) -> list[str]:
        """Return AGS codes of all neighbors of a Kreis."""
        idx = self.ags_to_idx(ags)
        return [
            self.ags_codes[j]
            for j in range(self.n)
            if self.adjacency[idx, j] > 0
        ]

    def degree(self, ags: str) -> int:
        idx = self.ags_to_idx(ags)
        return int(self.adjacency[idx].sum())

    def laplacian(self) -> np.ndarray:
        """Graph Laplacian L = D - A (for diffusion operator)."""
        D = np.diag(self.adjacency.sum(axis=1))
        return D - self.adjacency

    def normalized_laplacian(self) -> np.ndarray:
        """Normalized Laplacian:  L_norm = I - W ."""
        return np.eye(self.n) - self.weights


def build_graph_from_postgis(db_config: dict) -> KreisGraph:
    """Build the Kreis graph from PostGIS geometries.

    Queries the dri.regions table for Kreis geometries and computes
    adjacency via ST_Touches.

    Parameters
    ----------
    db_config : dict
        PostgreSQL connection parameters.

    Returns
    -------
    KreisGraph
    """
    import psycopg2

    conn = psycopg2.connect(**db_config)
    cur = conn.cursor()

    # Get all Kreise with geometry
    cur.execute("""
        SELECT ags_code, name,
               ST_Y(ST_Centroid(geom)) AS lat,
               ST_X(ST_Centroid(geom)) AS lon
        FROM dri.regions
        WHERE level = 'kreis' AND geom IS NOT NULL
        ORDER BY ags_code
    """)
    rows = cur.fetchall()

    ags_codes = [r[0] for r in rows]
    names = {r[0]: r[1] for r in rows}
    coords = {r[0]: (r[2], r[3]) for r in rows}
    n = len(ags_codes)

    # Build adjacency via ST_Touches
    adjacency = np.zeros((n, n), dtype=np.float64)
    ags_to_idx = {ags: i for i, ags in enumerate(ags_codes)}

    cur.execute("""
        SELECT a.ags_code, b.ags_code
        FROM dri.regions a, dri.regions b
        WHERE a.level = 'kreis' AND b.level = 'kreis'
          AND a.ags_code < b.ags_code
          AND ST_Touches(a.geom, b.geom)
    """)
    for ags_a, ags_b in cur.fetchall():
        if ags_a in ags_to_idx and ags_b in ags_to_idx:
            i, j = ags_to_idx[ags_a], ags_to_idx[ags_b]
            adjacency[i, j] = 1.0
            adjacency[j, i] = 1.0

    cur.close()
    conn.close()

    # Row-normalize to get spatial weights
    degrees = adjacency.sum(axis=1, keepdims=True)
    degrees[degrees == 0] = 1  # avoid division by zero for isolates
    weights = adjacency / degrees

    return KreisGraph(
        ags_codes=ags_codes,
        adjacency=adjacency,
        weights=weights,
        coords=coords,
        names=names,
    )


def build_synthetic_graph(n: int = 50, seed: int = 42) -> KreisGraph:
    """Build a synthetic Kreis graph for testing.

    Creates a random geometric graph: nodes placed on [0,1]²,
    connected if distance < threshold.  Approximates the topology
    of the German Kreis landscape.

    Parameters
    ----------
    n : int
        Number of synthetic Kreise.
    seed : int
        Random seed for reproducibility.

    Returns
    -------
    KreisGraph
    """
    rng = np.random.RandomState(seed)
    positions = rng.rand(n, 2)

    # Connect if within threshold distance
    threshold = 0.2  # adjusted for reasonable connectivity
    adjacency = np.zeros((n, n), dtype=np.float64)
    for i in range(n):
        for j in range(i + 1, n):
            dist = np.linalg.norm(positions[i] - positions[j])
            if dist < threshold:
                adjacency[i, j] = 1.0
                adjacency[j, i] = 1.0

    ags_codes = [f"{i:05d}" for i in range(n)]
    coords = {ags: (float(positions[i, 0]), float(positions[i, 1]))
              for i, ags in enumerate(ags_codes)}
    names = {ags: f"Synthetic-{ags}" for ags in ags_codes}

    degrees = adjacency.sum(axis=1, keepdims=True)
    degrees[degrees == 0] = 1
    weights = adjacency / degrees

    return KreisGraph(
        ags_codes=ags_codes,
        adjacency=adjacency,
        weights=weights,
        coords=coords,
        names=names,
    )
