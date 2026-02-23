"""
Phase 5 — OSM Proxemics Ingestion
==================================
Derives three proxemic indicators at Kreis level from OpenStreetMap data,
grounding the Bridging Capital (BC) dimension in Hall's (1963) spatial
opportunity theory of civic interaction.

Indicators produced
-------------------
  prox_civic_accessibility
      Mean network-weighted distance (km) from residential population
      centroids to the nearest civic gathering venue within each Kreis.
      Direction: negative (higher distance → lower bridging capacity).

  prox_public_space_pc
      Total area of publicly accessible open gathering space
      (parks, Marktplätze, pedestrian zones) per 1,000 inhabitants.
      Direction: positive.

  prox_mixed_use_index
      Shannon entropy of OSM land-use classes within each Kreis,
      normalised to [0, 1]. High values indicate socio-petal mixed-use
      environments; low values indicate homogeneous, socio-fugal layouts.
      Direction: positive.

Data source
-----------
  OpenStreetMap via the Overpass API (overpass-api.de).
  License: ODbL 1.0 (https://www.openstreetmap.org/copyright).
  Coverage: Germany is among the world's best-covered OSM territories.

Dependencies (add to requirements.txt)
---------------------------------------
  osmnx>=1.9.0          # graph + POI queries via Overpass
  networkx>=3.0          # shortest-path on street graph
  shapely>=2.0           # geometric operations
  geopandas>=0.14        # spatial joins against Kreis polygons

Usage
-----
  # Dry run — count features per Kreis, no DB writes
  python -m csre.ingestion.osm_proxemics --dry-run

  # Ingest a single Kreis (AGS code, for testing)
  python -m csre.ingestion.osm_proxemics --ags 05315  # Köln

  # Full ingest (all ~400 Kreise; ~2-4 hours with Overpass rate limiting)
  python -m csre.ingestion.osm_proxemics

  # Use a local Overpass mirror to avoid rate limits
  python -m csre.ingestion.osm_proxemics --overpass-url http://overpass.local/api/

Reference
---------
  Hall, E.T. (1963). A System for the Notation of Proxemic Behavior.
  American Anthropologist, 65(5), 1003-1026.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import date
from pathlib import Path
from typing import Optional

# ── project root on path ─────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
import pandas as pd

# Lazy imports — only needed at runtime, not during import
_osmnx = None
_nx = None
_gpd = None
_shapely = None


def _lazy_imports():
    """Import heavy geo dependencies only when actually running."""
    global _osmnx, _nx, _gpd, _shapely
    try:
        import osmnx as ox
        import networkx as nx
        import geopandas as gpd
        from shapely.geometry import Point
        _osmnx = ox
        _nx = nx
        _gpd = gpd
        _shapely = Point
    except ImportError as e:
        print(f"  ✗ Missing dependency: {e}")
        print("    Run: pip install osmnx networkx geopandas shapely --break-system-packages")
        sys.exit(1)


# ── OSM tag definitions ───────────────────────────────────────────────

# Civic gathering venues (socio-petal built environment)
CIVIC_VENUE_TAGS = {
    "amenity": [
        "community_centre",
        "library",
        "social_facility",
        "place_of_worship",
        "theatre",
        "arts_centre",
        "cinema",
        "pub",            # Vereinslokal proxy
        "restaurant",     # intentionally broad — Hall's "social distance"
        "marketplace",
    ],
    "leisure": [
        "sports_centre",
        "sports_hall",
        "community_centre",
    ],
    "building": [
        "civic",
        "community_centre",
    ],
}

# Public open space tags
PUBLIC_SPACE_TAGS = {
    "leisure": ["park", "garden", "pitch", "playground", "common"],
    "landuse": ["recreation_ground", "village_green"],
    "place":   ["square"],
    "highway": ["pedestrian"],          # pedestrian zones
}

# Land-use classes for Shannon entropy / mixed-use index
LANDUSE_CLASSES = [
    "residential", "commercial", "retail", "industrial",
    "recreation_ground", "cemetery", "allotments",
    "education", "institutional", "civic",
]

# ── Indicator metadata ────────────────────────────────────────────────

INDICATORS = {
    "prox_civic_accessibility": {
        "name": "Civic venue accessibility (mean network distance, km)",
        "description": (
            "Mean network-weighted walking distance from residential "
            "population centroids to nearest civic gathering venue, "
            "per Kreis. Operationalises Hall's (1963) social-distance zone "
            "as spatial opportunity for bridging interactions. "
            "Source: OpenStreetMap / Overpass API."
        ),
        "layer": "elasticity",
        "direction": "negative",   # lower = better accessibility
        "frequency": "quinquennial",
        "unit": "km",
        "source": "osm",
    },
    "prox_public_space_pc": {
        "name": "Public open space per 1,000 inhabitants (ha)",
        "description": (
            "Total area of publicly accessible open gathering spaces "
            "(parks, Marktplätze, pedestrian zones) per 1,000 population. "
            "Operationalises Hall's public territory as substrate for "
            "spontaneous civic co-presence. "
            "Source: OpenStreetMap / Overpass API."
        ),
        "layer": "elasticity",
        "direction": "positive",
        "frequency": "quinquennial",
        "unit": "ha_per_1000",
        "source": "osm",
    },
    "prox_mixed_use_index": {
        "name": "Land-use mixing index (Shannon entropy, normalised)",
        "description": (
            "Shannon entropy H of OSM land-use polygons within a Kreis, "
            "normalised to [0, 1] by H / log(N_classes). "
            "High values indicate socio-petal mixed-use environments; "
            "low values indicate socio-fugal homogeneous layouts. "
            "Source: OpenStreetMap / Overpass API."
        ),
        "layer": "elasticity",
        "direction": "positive",
        "frequency": "quinquennial",
        "unit": "normalised_entropy",
        "source": "osm",
    },
}

# ── Computation functions ─────────────────────────────────────────────

def fetch_kreis_geometry(ags_code: str) -> Optional["shapely.geometry.Polygon"]:
    """Load a Kreis polygon from the PostGIS database."""
    from utils.db import get_connection
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT ST_AsGeoJSON(ST_Transform(geom, 4326))
            FROM dri.regions
            WHERE ags_code = %s AND level = 'kreis'
        """, (ags_code,))
        row = cur.fetchone()
        cur.close()
    if not row:
        return None
    from shapely.geometry import shape
    return shape(json.loads(row[0]))


def fetch_population(ags_code: str) -> Optional[float]:
    """
    Return population for a Kreis, trying three sources in order:
      1. dri.observations (inkar_population / destatis_population)
      2. dri.regions.population column
      3. inkar_population_density x area_km2 as last-resort estimate
    """
    from utils.db import get_connection
    with get_connection() as conn:
        cur = conn.cursor()

        # Source 1: absolute population observations
        cur.execute("""
            SELECT o.value
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            WHERE r.ags_code = %s
              AND i.indicator_key IN ('inkar_population', 'destatis_population')
            ORDER BY o.observed_date DESC
            LIMIT 1
        """, (ags_code,))
        row = cur.fetchone()
        if row and row[0]:
            cur.close()
            return float(row[0])

        # Source 2: dri.regions.population column
        cur.execute("""
            SELECT population FROM dri.regions
            WHERE ags_code = %s AND population IS NOT NULL
        """, (ags_code,))
        row = cur.fetchone()
        if row and row[0]:
            cur.close()
            return float(row[0])

        # Source 3: density x area estimate
        cur.execute("""
            SELECT o.value * r.area_km2
            FROM dri.observations o
            JOIN dri.indicators i ON i.id = o.indicator_id
            JOIN dri.regions r ON r.id = o.region_id
            WHERE r.ags_code = %s
              AND i.indicator_key = 'inkar_population_density'
              AND r.area_km2 IS NOT NULL
            ORDER BY o.observed_date DESC
            LIMIT 1
        """, (ags_code,))
        row = cur.fetchone()
        cur.close()
    return float(row[0]) if (row and row[0]) else None


def compute_civic_accessibility(
    polygon,
    overpass_url: str = "https://overpass-api.de/api/",
    walk_radius_m: int = 3000,
) -> Optional[float]:
    """
    Compute mean network walking distance from a 3x3 grid of origin points
    to the nearest civic venue, using per-origin radius graphs.

    Fetches a small walk_radius_m=3 km graph around each origin point rather
    than the full Kreis polygon network. This prevents CPU saturation on
    large cities (Koeln: ~150k nodes) and is theoretically correct — we
    measure walkable accessibility, not cross-Kreis routing.
    All spatial operations in EPSG:3035 (metric, no scikit-learn needed).

    Returns mean distance in km, or None if insufficient OSM data.
    """
    import pyproj

    ox = _osmnx
    ox.settings.overpass_url = overpass_url
    ox.settings.timeout = 60
    ox.settings.log_console = False
    ox.settings.use_cache = False

    to_3035 = pyproj.Transformer.from_crs(4326, 3035, always_xy=True).transform

    # 1. Build 3x3 origin grid (geographic), filter to inside polygon
    bounds = polygon.bounds
    minx, miny, maxx, maxy = bounds
    origins_geo = []
    for i in range(3):
        for j in range(3):
            pt_x = minx + (maxx - minx) * (i + 0.5) / 3
            pt_y = miny + (maxy - miny) * (j + 0.5) / 3
            pt = _shapely(pt_x, pt_y)
            if polygon.contains(pt):
                origins_geo.append((pt_x, pt_y))

    if not origins_geo:
        return None

    # 2. Fetch civic venue POIs once for the whole polygon (lightweight —
    #    only centroid data, no street network), project to EPSG:3035.
    venues_proj = []
    for tag_key, tag_values in CIVIC_VENUE_TAGS.items():
        try:
            gdf = ox.features_from_polygon(
                polygon, tags={tag_key: tag_values}
            )
            if not gdf.empty:
                gdf_m = gdf.set_crs(4326, allow_override=True).to_crs(3035)
                gdf_m = gdf_m.copy()
                gdf_m["geometry"] = gdf_m.geometry.centroid
                venues_proj.append(gdf_m[["geometry"]])
        except Exception:
            continue

    if not venues_proj:
        return None

    venue_gdf = pd.concat(venues_proj).drop_duplicates()
    if len(venue_gdf) == 0:
        return None

    # 3. Per-origin: fetch small radius graph, project, find nearest venue.
    #    graph_from_point with dist=3000 downloads ~1-5k nodes vs 150k+ for
    #    graph_from_polygon on a large Kreis — 30-100x lower CPU/memory.
    distances_km = []
    for (lon, lat) in origins_geo:
        try:
            G = ox.graph_from_point(
                (lat, lon),
                dist=walk_radius_m,
                network_type="walk",
                retain_all=False,
            )
        except Exception:
            continue

        if len(G.nodes) < 5:
            continue

        # Project — enables Euclidean nearest_nodes without scikit-learn
        G_proj = ox.project_graph(G, to_crs="EPSG:3035")

        # Origin in projected coords
        x_m, y_m = to_3035(lon, lat)
        try:
            orig_node = ox.nearest_nodes(G_proj, x_m, y_m)
        except Exception:
            continue

        # Snap venues to nodes in this local graph
        venue_nodes = []
        for _, vrow in venue_gdf.iterrows():
            try:
                vn = ox.nearest_nodes(G_proj, vrow.geometry.x, vrow.geometry.y)
                venue_nodes.append(vn)
            except Exception:
                continue

        if not venue_nodes:
            # No venues within radius — record the radius cap as distance
            distances_km.append(walk_radius_m / 1000.0)
            continue

        venue_nodes = list(set(venue_nodes))

        try:
            lengths = _nx.single_source_dijkstra_path_length(
                G_proj, orig_node, weight="length", cutoff=float(walk_radius_m)
            )
            reachable = [lengths[v] for v in venue_nodes if v in lengths]
            if reachable:
                distances_km.append(min(reachable) / 1000.0)
            else:
                distances_km.append(walk_radius_m / 1000.0)
        except Exception:
            continue

    return float(np.mean(distances_km)) if distances_km else None


def compute_public_space_per_capita(
    polygon,
    population: float,
    overpass_url: str = "https://overpass-api.de/api/",
) -> Optional[float]:
    """
    Compute total public open space area (ha) per 1,000 inhabitants.
    """
    ox = _osmnx
    ox.settings.overpass_url = overpass_url
    ox.settings.timeout = 60
    ox.settings.log_console = False
    ox.settings.use_cache = False

    total_area_m2 = 0.0
    for tag_key, tag_values in PUBLIC_SPACE_TAGS.items():
        try:
            gdf = ox.features_from_polygon(
                polygon, tags={tag_key: tag_values}
            )
            if gdf.empty:
                continue
            # Only count polygon geometries (not point nodes)
            poly_mask = gdf.geometry.geom_type.isin(
                ["Polygon", "MultiPolygon"]
            )
            if not poly_mask.any():
                continue
            # Clip to Kreis boundary and reproject to metric CRS
            import geopandas as gpd
            from shapely.geometry import mapping
            gdf_poly = gdf[poly_mask].copy()
            gdf_poly = gdf_poly.set_crs(4326, allow_override=True)
            gdf_metric = gdf_poly.to_crs(3035)  # ETRS89 / LAEA Europe
            # Clip to Kreis polygon (metric)
            from shapely.ops import transform
            import pyproj
            proj = pyproj.Transformer.from_crs(4326, 3035,
                                                always_xy=True).transform
            from shapely.ops import transform as shp_transform
            kreis_metric = shp_transform(proj, polygon)
            clipped = gdf_metric.clip(kreis_metric)
            total_area_m2 += clipped.geometry.area.sum()
        except Exception:
            continue

    if total_area_m2 == 0 or population is None or population == 0:
        return None

    area_ha = total_area_m2 / 10_000.0
    return area_ha / (population / 1000.0)


def compute_mixed_use_index(
    polygon,
    overpass_url: str = "https://overpass-api.de/api/",
) -> Optional[float]:
    """
    Compute normalised Shannon entropy of land-use polygon classes.

    H_norm = H / log(N)  where N = number of distinct classes observed.
    Returns [0, 1]; higher = more mixed (socio-petal).
    """
    ox = _osmnx
    ox.settings.overpass_url = overpass_url
    ox.settings.timeout = 60
    ox.settings.log_console = False
    ox.settings.use_cache = False

    class_areas: dict[str, float] = {cls: 0.0 for cls in LANDUSE_CLASSES}

    try:
        gdf = ox.features_from_polygon(
            polygon,
            tags={"landuse": True, "building": ["civic", "public", "church",
                                                 "school", "university"]}
        )
    except Exception:
        return None

    if gdf.empty:
        return None

    import geopandas as gpd
    import pyproj
    from shapely.ops import transform as shp_transform

    proj = pyproj.Transformer.from_crs(4326, 3035, always_xy=True).transform
    kreis_metric = shp_transform(proj, polygon)

    gdf = gdf.set_crs(4326, allow_override=True).to_crs(3035)
    gdf_poly = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()

    for _, row in gdf_poly.iterrows():
        lu = str(row.get("landuse", "")).lower()
        bt = str(row.get("building", "")).lower()
        label = None
        if lu in LANDUSE_CLASSES:
            label = lu
        elif bt in ("civic", "public"):
            label = "civic"
        elif bt in ("church", "cathedral"):
            label = "civic"
        elif bt in ("school", "university", "college"):
            label = "education"
        if label is None:
            continue
        try:
            clipped_area = row.geometry.intersection(kreis_metric).area
            class_areas[label] += clipped_area
        except Exception:
            continue

    total = sum(class_areas.values())
    if total == 0:
        return None

    observed = {k: v for k, v in class_areas.items() if v > 0}
    n = len(observed)
    if n < 2:
        return 0.0

    # Shannon entropy
    h = 0.0
    for area in observed.values():
        p = area / total
        if p > 0:
            h -= p * math.log(p)

    return h / math.log(n)  # normalise to [0, 1]


# ── Database helpers ──────────────────────────────────────────────────

def register_indicators():
    """Register the three proxemic indicators in dri.indicators."""
    from utils.db import get_connection
    with get_connection() as conn:
        cur = conn.cursor()

        # Ensure data source exists
        cur.execute("""
            INSERT INTO dri.data_sources
                (source_key, name, url, license, description)
            VALUES (
                'osm',
                'OpenStreetMap / Overpass API',
                'https://www.openstreetmap.org',
                'ODbL 1.0 (https://www.openstreetmap.org/copyright)',
                'Crowd-sourced geospatial data: civic venues, public spaces, land use'
            )
            ON CONFLICT (source_key) DO NOTHING
        """)

        for ind_key, meta in INDICATORS.items():
            cur.execute("""
                INSERT INTO dri.indicators
                    (indicator_key, name, description, layer, direction,
                     frequency, source_id)
                VALUES (
                    %s, %s, %s, %s, %s, %s,
                    (SELECT id FROM dri.data_sources WHERE source_key = 'osm')
                )
                ON CONFLICT (indicator_key) DO UPDATE SET
                    description = EXCLUDED.description,
                    layer       = EXCLUDED.layer,
                    direction   = EXCLUDED.direction
            """, (
                ind_key,
                meta["name"],
                meta["description"],
                meta["layer"],
                meta["direction"],
                meta["frequency"],
            ))

        conn.commit()
        cur.close()
    print(f"  ✓ Registered {len(INDICATORS)} OSM proxemic indicators")


def register_dimension_map():
    """Map all three proxemic indicators to the bridging_capital dimension."""
    from utils.db import get_connection
    with get_connection() as conn:
        cur = conn.cursor()
        for ind_key in INDICATORS:
            cur.execute("""
                INSERT INTO dri.elasticity_dimension_map
                    (indicator_key, dimension, weight)
                VALUES (%s, 'bridging_capital', 1.0)
                ON CONFLICT (indicator_key) DO UPDATE SET
                    dimension = EXCLUDED.dimension
            """, (ind_key,))
        conn.commit()
        cur.close()
    print("  ✓ Mapped proxemic indicators → bridging_capital dimension")


def upsert_observation(
    conn,
    ags_code: str,
    indicator_key: str,
    value: float,
    obs_year: int,
    ags_to_region: dict,
    indicator_ids: dict,
):
    """Insert or update a single observation row."""
    region_id = ags_to_region.get(ags_code)
    indicator_id = indicator_ids.get(indicator_key)
    if region_id is None or indicator_id is None:
        return False

    obs_date = date(obs_year, 1, 1)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO dri.observations
            (region_id, indicator_id, observed_date, period_type, value)
        VALUES (%s, %s, %s, 'annual', %s)
        ON CONFLICT (region_id, indicator_id, observed_date, period_type)
        DO UPDATE SET value = EXCLUDED.value
    """, (region_id, indicator_id, obs_date, float(value)))
    cur.close()
    return True


# ── Main ingestion pipeline ───────────────────────────────────────────

def ingest_osm_proxemics(
    ags_filter: Optional[str] = None,
    dry_run: bool = False,
    overpass_url: str = "https://overpass-api.de/api/",
    obs_year: int = 2024,
    pause_between: float = 10.0,
):
    """
    Main entry point. Iterates over all Kreise, fetches OSM data,
    computes the three proxemic indicators, and writes to the database.

    Parameters
    ----------
    ags_filter : str, optional
        If set, only process this single AGS code (for testing).
    dry_run : bool
        If True, compute indicators but do not write to the database.
    overpass_url : str
        Overpass API endpoint. Override with a local mirror to avoid
        rate-limiting during full ingest.
    obs_year : int
        Year to stamp on all observations (OSM is effectively current).
    pause_between : float
        Seconds to sleep between Kreis requests to respect Overpass limits.
    """
    _lazy_imports()

    print("\n" + "=" * 60)
    print("OSM Proxemics Ingestion — Phase 5")
    print("=" * 60)

    if not dry_run:
        register_indicators()
        register_dimension_map()

    # Load all Kreise from the database
    from utils.db import get_connection
    with get_connection() as conn:
        cur = conn.cursor()
        if ags_filter:
            cur.execute("""
                SELECT ags_code, name FROM dri.regions
                WHERE level = 'kreis' AND ags_code = %s
            """, (ags_filter,))
        else:
            cur.execute("""
                SELECT DISTINCT r.ags_code, r.name
                FROM dri.regions r
                WHERE r.level = 'kreis'
                  AND r.population IS NOT NULL
                  AND LENGTH(r.ags_code) = 5
                  AND r.ags_code ~ '^[0-9]{5}$'
                ORDER BY r.ags_code
            """)
        kreise = cur.fetchall()

        # Pre-load lookup tables
        cur.execute("SELECT ags_code, id FROM dri.regions WHERE level='kreis'")
        ags_to_region = dict(cur.fetchall())

        cur.execute("""
            SELECT indicator_key, id FROM dri.indicators
            WHERE indicator_key IN %s
        """, (tuple(INDICATORS.keys()),))
        indicator_ids = dict(cur.fetchall())
        cur.close()

    print(f"\n  Processing {len(kreise)} Kreise ...")
    if dry_run:
        print("  DRY RUN — no database writes\n")

    results = []
    for idx, (ags, name) in enumerate(kreise, 1):
        print(f"\n  [{idx:3d}/{len(kreise)}] {ags} {name}")

        polygon = fetch_kreis_geometry(ags)
        if polygon is None:
            print("    ⚠ No geometry found in DB — skipping")
            continue

        population = fetch_population(ags)
        if population is None:
            print("    ⚠ No population data — prox_public_space_pc will be skipped")

        row: dict[str, Optional[float]] = {}

        # ── Civic accessibility ────────────────────────────────
        print("    → civic_accessibility ...", end=" ", flush=True)
        try:
            val = compute_civic_accessibility(polygon, overpass_url)
            row["prox_civic_accessibility"] = val
            print(f"{val:.3f} km" if val is not None else "None (insufficient data)")
        except Exception as e:
            print(f"ERROR: {e}")
            row["prox_civic_accessibility"] = None

        time.sleep(pause_between / 3)

        # ── Public space per capita ────────────────────────────
        print("    → public_space_pc ...", end=" ", flush=True)
        try:
            val = compute_public_space_per_capita(polygon, population, overpass_url)
            row["prox_public_space_pc"] = val
            print(f"{val:.3f} ha/1000" if val is not None else "None")
        except Exception as e:
            print(f"ERROR: {e}")
            row["prox_public_space_pc"] = None

        time.sleep(pause_between / 3)

        # ── Mixed-use index ────────────────────────────────────
        print("    → mixed_use_index ...", end=" ", flush=True)
        try:
            val = compute_mixed_use_index(polygon, overpass_url)
            row["prox_mixed_use_index"] = val
            print(f"{val:.4f}" if val is not None else "None")
        except Exception as e:
            print(f"ERROR: {e}")
            row["prox_mixed_use_index"] = None

        results.append({"ags": ags, "name": name, **row})

        # Write to DB
        if not dry_run:
            with get_connection() as conn:
                written = 0
                for ind_key, val in row.items():
                    if val is not None:
                        ok = upsert_observation(
                            conn, ags, ind_key, val,
                            obs_year, ags_to_region, indicator_ids
                        )
                        if ok:
                            written += 1
                conn.commit()
                print(f"    ✓ {written} observations written")

        # Polite pause between Kreise
        if idx < len(kreise):
            time.sleep(pause_between)

    # ── Summary ───────────────────────────────────────────────
    df = pd.DataFrame(results)
    print("\n" + "=" * 60)
    print("Summary")
    print("=" * 60)
    for ind_key in INDICATORS:
        if ind_key in df.columns:
            col = df[ind_key].dropna()
            if len(col) > 0:
                print(f"  {ind_key}:")
                print(f"    n={len(col)}, mean={col.mean():.3f}, "
                      f"std={col.std():.3f}, "
                      f"min={col.min():.3f}, max={col.max():.3f}")
            else:
                print(f"  {ind_key}: no valid observations")

    if dry_run:
        print("\n  DRY RUN complete — no data written to database")
    else:
        total_written = sum(
            len([v for v in r.values() if v is not None]) - 2  # subtract ags, name
            for r in results
        )
        print(f"\n  ✓ Ingestion complete — {total_written} observations written")

    return df


# ── CLI ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Phase 5: OSM Proxemics indicators for Bridging Capital"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Compute but do not write to database"
    )
    parser.add_argument(
        "--ags", type=str, default=None,
        help="Only process this single Kreis AGS code"
    )
    parser.add_argument(
        "--overpass-url", type=str,
        default="https://overpass-api.de/api/",
        help="Overpass API endpoint (use local mirror for bulk runs)"
    )
    parser.add_argument(
        "--obs-year", type=int, default=2024,
        help="Observation year to stamp (default: 2024)"
    )
    parser.add_argument(
        "--pause", type=float, default=10.0,
        help="Seconds to sleep between Kreis requests (default: 10)"
    )
    args = parser.parse_args()

    ingest_osm_proxemics(
        ags_filter=args.ags,
        dry_run=args.dry_run,
        overpass_url=args.overpass_url,
        obs_year=args.obs_year,
        pause_between=args.pause,
    )
