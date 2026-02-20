"""
Load Bundesland boundary geometries into PostGIS.

Source: deutschlandGeoJSON project (simplified boundaries).
These are WGS84 (EPSG:4326) MultiPolygon geometries suitable for
choropleth rendering and spatial queries.

Also loads parent_ags references and area_km2 for each Land.

Usage:
    python3 geo/load_geometries.py
"""
import json
import requests
import psycopg2
from utils.db import get_connection

# Simplified Bundesland GeoJSON (public domain)
GEOJSON_URL = (
    "https://raw.githubusercontent.com/"
    "isellsoap/deutschlandGeoJSON/main/"
    "2_bundeslaender/4_niedrig.geo.json"
)

# Mapping from GeoJSON feature name → AGS code
# The GeoJSON uses full names; map to our 2-digit AGS codes
NAME_TO_AGS = {
    "Schleswig-Holstein": "01",
    "Hamburg": "02",
    "Niedersachsen": "03",
    "Bremen": "04",
    "Nordrhein-Westfalen": "05",
    "Hessen": "06",
    "Rheinland-Pfalz": "07",
    "Baden-Württemberg": "08",
    "Bayern": "09",
    "Saarland": "10",
    "Berlin": "11",
    "Brandenburg": "12",
    "Mecklenburg-Vorpommern": "13",
    "Sachsen": "14",
    "Sachsen-Anhalt": "15",
    "Thüringen": "16",
}

# Area in km² (official values from Destatis)
LAND_AREA_KM2 = {
    "01": 15804, "02": 755, "03": 47710, "04": 419,
    "05": 34112, "06": 21116, "07": 19858, "08": 35748,
    "09": 70542, "10": 2571, "11": 891, "12": 29654,
    "13": 23294, "14": 18450, "15": 20454, "16": 16202,
}

# Approximate population 2023 for reference
LAND_POPULATION = {
    "01": 2953270, "02": 1892122, "03": 8140242, "04": 676463,
    "05": 18139116, "06": 6391360, "07": 4159150, "08": 11280257,
    "09": 13369393, "10": 992666, "11": 3755251, "12": 2573135,
    "13": 1628378, "14": 4086152, "15": 2186643, "16": 2126846,
}


def load_bundesland_geometries():
    """Download GeoJSON and load geometries into dri.regions."""
    print("=" * 60)
    print("Loading Bundesland geometries into PostGIS")
    print("=" * 60)

    # ── Download GeoJSON ──────────────────────────────────────────────
    print(f"\n  Fetching GeoJSON from GitHub...")
    try:
        resp = requests.get(GEOJSON_URL, timeout=30)
        resp.raise_for_status()
        geojson = resp.json()
    except Exception as e:
        print(f"  ✗ Download failed: {e}")
        print("  Falling back to bounding-box geometries...")
        load_fallback_geometries()
        return

    features = geojson.get("features", [])
    print(f"  Found {len(features)} features")

    # ── Insert geometries ─────────────────────────────────────────────
    updated = 0
    with get_connection() as conn:
        cur = conn.cursor()

        for feature in features:
            props = feature.get("properties", {})
            name = props.get("name") or props.get("NAME_1") or props.get("GEN")

            if not name:
                # Try to find name in various property keys
                for key in props:
                    if "name" in key.lower() or "gen" in key.lower():
                        name = props[key]
                        break

            if not name:
                print(f"    ⚠ Skipping feature with no name: {list(props.keys())}")
                continue

            ags = NAME_TO_AGS.get(name)
            if not ags:
                print(f"    ⚠ No AGS mapping for: {name}")
                continue

            geom = feature.get("geometry", {})
            geom_json = json.dumps(geom)

            # Ensure MultiPolygon
            if geom["type"] == "Polygon":
                geom["type"] = "MultiPolygon"
                geom["coordinates"] = [geom["coordinates"]]
                geom_json = json.dumps(geom)

            try:
                cur.execute("""
                    UPDATE dri.regions
                    SET geom = ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326),
                        parent_ags = '00',
                        area_km2 = %s,
                        population = %s
                    WHERE ags_code = %s
                """, (
                    geom_json,
                    LAND_AREA_KM2.get(ags),
                    LAND_POPULATION.get(ags),
                    ags,
                ))
                if cur.rowcount > 0:
                    updated += 1
                    print(f"    ✓ {name} ({ags})")
            except Exception as e:
                print(f"    ✗ {name}: {e}")
                conn.rollback()

        # Create a bounding box for Deutschland (00) from all Länder
        cur.execute("""
            UPDATE dri.regions
            SET geom = (
                SELECT ST_Multi(ST_Union(geom))
                FROM dri.regions
                WHERE level = 'land' AND geom IS NOT NULL
            ),
            parent_ags = NULL,
            area_km2 = 357588,
            population = 83456045
            WHERE ags_code = '00'
        """)

        conn.commit()
        cur.close()

    print(f"\n  ✓ {updated} Bundesland geometries loaded")

    # ── Verify ────────────────────────────────────────────────────────
    verify_geometries()


def load_fallback_geometries():
    """Create simple bounding-box geometries if download fails."""
    # Approximate centroids and bounding boxes for each Bundesland
    centroids = {
        "01": (9.8, 54.2), "02": (10.0, 53.55), "03": (9.8, 52.6),
        "04": (8.8, 53.1), "05": (7.5, 51.5), "06": (9.0, 50.7),
        "07": (7.3, 49.9), "08": (9.0, 48.5), "09": (11.5, 48.8),
        "10": (6.95, 49.4), "11": (13.4, 52.5), "12": (13.8, 52.0),
        "13": (12.5, 53.8), "14": (13.2, 51.0), "15": (11.7, 52.0),
        "16": (11.0, 50.9),
    }

    with get_connection() as conn:
        cur = conn.cursor()
        for ags, (lon, lat) in centroids.items():
            # Create a small polygon around the centroid
            d = 0.5  # ~50km approximate
            cur.execute("""
                UPDATE dri.regions
                SET geom = ST_Multi(ST_MakeEnvelope(%s, %s, %s, %s, 4326)),
                    parent_ags = '00',
                    area_km2 = %s,
                    population = %s
                WHERE ags_code = %s
            """, (lon - d, lat - d, lon + d, lat + d,
                  LAND_AREA_KM2.get(ags), LAND_POPULATION.get(ags), ags))

        conn.commit()
        cur.close()
    print("  ✓ Fallback bounding-box geometries loaded")


def verify_geometries():
    """Verify loaded geometries are valid."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT ags_code, name, level,
                   ST_IsValid(geom) AS valid,
                   ST_GeometryType(geom) AS geom_type,
                   ROUND(ST_Area(geom::geography) / 1e6) AS calc_area_km2,
                   area_km2
            FROM dri.regions
            WHERE geom IS NOT NULL
            ORDER BY ags_code
        """)
        rows = cur.fetchall()
        cur.close()

    print(f"\n  Geometry verification ({len(rows)} regions with geometry):")
    for ags, name, level, valid, gtype, calc_area, ref_area in rows:
        status = "✓" if valid else "✗ INVALID"
        print(f"    {ags} {name:30s} {gtype:20s} {status}  "
              f"area≈{calc_area or 0:,.0f} km² (ref: {ref_area or 0:,.0f})")


if __name__ == "__main__":
    load_bundesland_geometries()
