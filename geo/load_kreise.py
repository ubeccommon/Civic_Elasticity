"""
Load Kreis (district) boundary geometries into PostGIS.

Source 1: m-ad/geofeatures-ags-germany (AGS-keyed GeoJSON)
Source 2: isellsoap/deutschlandGeoJSON (name-keyed, fallback)

Also seeds all ~400 Kreise into dri.regions with parent_ags references.

Usage:
    python3 geo/load_kreise.py
"""
import json
import requests
import psycopg2
from utils.db import get_connection

# GeoJSON with 5-digit AGS codes as feature IDs
KREISE_GEOJSON_URL = (
    "https://raw.githubusercontent.com/"
    "m-ad/geofeatures-ags-germany/main/geojson/counties.geojson"
)

# Fallback: isellsoap low-resolution (no AGS, needs name mapping)
KREISE_FALLBACK_URL = (
    "https://raw.githubusercontent.com/"
    "isellsoap/deutschlandGeoJSON/main/4_kreise/4_niedrig.geo.json"
)


def download_geojson(url: str, label: str) -> dict | None:
    """Download and parse a GeoJSON file."""
    print(f"  Fetching {label} GeoJSON...")
    try:
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"  ✗ Download failed: {e}")
        return None


def extract_ags_from_feature(feature: dict) -> str | None:
    """Extract the 5-digit AGS code from a feature."""
    props = feature.get("properties", {})

    # m-ad format: AGS in "id" field or properties
    for key in ["AGS", "ags", "id", "RS", "SN_KRS"]:
        val = props.get(key)
        if val and isinstance(val, str) and len(val) == 5 and val.isdigit():
            return val

    # Feature-level id
    fid = feature.get("id")
    if fid is not None:
        fid_str = str(fid).zfill(5)
        if len(fid_str) == 5 and fid_str.isdigit():
            return fid_str

    return None


def extract_name_from_feature(feature: dict) -> str | None:
    """Extract district name from a feature."""
    props = feature.get("properties", {})
    for key in ["GEN", "name", "NAME_3", "NAME", "BEZ", "bez"]:
        if key in props and props[key]:
            return props[key]
    return None


def seed_kreise_from_geojson(geojson: dict):
    """
    Insert Kreis regions into dri.regions from GeoJSON features.
    Sets geometry, parent_ags, and level='kreis'.
    """
    features = geojson.get("features", [])
    print(f"  Processing {len(features)} features...")

    inserted = 0
    updated = 0
    skipped = 0

    with get_connection() as conn:
        cur = conn.cursor()

        for feature in features:
            ags = extract_ags_from_feature(feature)
            name = extract_name_from_feature(feature)

            if not ags or not name:
                skipped += 1
                continue

            # Parent is the Bundesland (first 2 digits)
            parent_ags = ags[:2]

            geom = feature.get("geometry", {})
            geom_json = json.dumps(geom)

            # Ensure MultiPolygon
            if geom.get("type") == "Polygon":
                geom["type"] = "MultiPolygon"
                geom["coordinates"] = [geom["coordinates"]]
                geom_json = json.dumps(geom)

            try:
                # Try insert, update on conflict
                cur.execute("""
                    INSERT INTO dri.regions (ags_code, name, level, parent_ags, geom)
                    VALUES (%s, %s, 'kreis', %s,
                            ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))
                    ON CONFLICT (ags_code) DO UPDATE SET
                        name = EXCLUDED.name,
                        parent_ags = EXCLUDED.parent_ags,
                        geom = EXCLUDED.geom
                    RETURNING (xmax = 0) AS is_insert
                """, (ags, name, parent_ags, geom_json))

                row = cur.fetchone()
                if row and row[0]:
                    inserted += 1
                else:
                    updated += 1

            except Exception as e:
                print(f"    ✗ {ags} {name}: {e}")
                conn.rollback()
                skipped += 1

        # Compute area_km2 from geometry
        cur.execute("""
            UPDATE dri.regions
            SET area_km2 = ROUND(ST_Area(geom::geography) / 1e6)
            WHERE level = 'kreis' AND geom IS NOT NULL AND area_km2 IS NULL
        """)

        conn.commit()
        cur.close()

    return inserted, updated, skipped


def load_kreis_geometries():
    """Main entry: download and load all Kreis geometries."""
    print("=" * 60)
    print("Loading Kreis (district) geometries into PostGIS")
    print("=" * 60)

    # Try primary source (AGS-keyed)
    geojson = download_geojson(KREISE_GEOJSON_URL, "m-ad/geofeatures-ags-germany")

    if geojson is None:
        # Fallback source
        geojson = download_geojson(KREISE_FALLBACK_URL, "isellsoap/deutschlandGeoJSON")

    if geojson is None:
        print("  ✗ All GeoJSON downloads failed. Skipping geometry load.")
        return

    inserted, updated, skipped = seed_kreise_from_geojson(geojson)

    print(f"\n  Results:")
    print(f"    Inserted: {inserted}")
    print(f"    Updated:  {updated}")
    print(f"    Skipped:  {skipped}")

    # Verify
    verify_kreis_geometries()


def verify_kreis_geometries():
    """Verify loaded Kreis geometries."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE geom IS NOT NULL) AS with_geom,
                COUNT(*) FILTER (WHERE ST_IsValid(geom)) AS valid
            FROM dri.regions
            WHERE level = 'kreis'
        """)
        total, with_geom, valid = cur.fetchone()

        cur.execute("""
            SELECT parent_ags, COUNT(*)
            FROM dri.regions
            WHERE level = 'kreis'
            GROUP BY parent_ags
            ORDER BY parent_ags
        """)
        by_land = cur.fetchall()
        cur.close()

    print(f"\n  Kreis verification:")
    print(f"    Total Kreise in DB: {total}")
    print(f"    With geometry:      {with_geom}")
    print(f"    Valid geometry:     {valid}")
    print(f"    By Bundesland:")
    for parent, count in by_land:
        print(f"      {parent}: {count} Kreise")


if __name__ == "__main__":
    load_kreis_geometries()
