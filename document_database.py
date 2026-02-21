#!/usr/bin/env python3
"""
CSRE Database Documentation Script (v2 — fixed column names)

Fixes from v1:
  - indicators table uses 'indicator_key' not 'key'
  - indicators table uses 'source_id' not 'source'  
  - civic_elasticity_index uses observed_date not 'year'
  - elasticity_dimension_map uses 'indicator_key' FK not 'indicator_id'
  - ingestion_log uses 'source_key' not 'source_name'
  - normalized_scores uses 'score' not 'normalized_value'
  - normalized_scores uses 'normalization' not 'method'
  - resilience_index uses observed_date not 'year'

Usage:
    cd ~/CSRE
    python3 document_database_v2.py > csre_database_doc_v2.txt
"""
import sys
import os
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    print("ERROR: psycopg2 not installed.")
    sys.exit(1)

try:
    from config.settings import DB_CONFIG
except ImportError:
    print("ERROR: Cannot import DB_CONFIG from config.settings.")
    sys.exit(1)

SEP = "=" * 78
THIN = "-" * 78


def get_conn():
    return psycopg2.connect(**DB_CONFIG)


def query(sql, params=None):
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
    except Exception as e:
        return [{"error": str(e)}]
    finally:
        conn.close()


def query_scalar(sql, params=None):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
    except Exception as e:
        return f"[ERROR: {e}]"
    finally:
        conn.close()


def section(title, level=1):
    if level == 1:
        print(f"\n{SEP}")
        print(f"  {title}")
        print(SEP)
    else:
        print(f"\n{THIN}")
        print(f"  {title}")
        print(THIN)


def main():
    print(SEP)
    print("  CSRE DATABASE DOCUMENTATION (v2)")
    print(f"  Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  Database: {DB_CONFIG.get('dbname', '?')}")
    print(SEP)

    # ── 1. Server Info ──
    section("1. SERVER INFO")
    for label, sql in {
        "PostgreSQL version": "SELECT version()",
        "PostGIS version": "SELECT PostGIS_Full_Version()",
        "Database size": "SELECT pg_size_pretty(pg_database_size(current_database()))",
    }.items():
        print(f"  {label:25s}: {query_scalar(sql)}")

    # ── 2. Tables with sizes ──
    section("2. TABLES (row counts + sizes)")
    tables = query("""
        SELECT schemaname || '.' || relname AS full_name,
               n_live_tup AS rows,
               pg_size_pretty(pg_total_relation_size(schemaname||'.'||relname)) AS total
        FROM pg_stat_user_tables ORDER BY schemaname, relname
    """)
    if tables and "error" not in tables[0]:
        print(f"  {'Table':<48s} {'Rows':>10s}  {'Size':>10s}")
        print(f"  {'─'*48} {'─'*10}  {'─'*10}")
        for t in tables:
            print(f"  {t['full_name']:<48s} {t['rows']:>10,}  {t['total']:>10s}")

    # ── 3. Indicator Inventory (FIXED: indicator_key not key) ──
    section("3. INDICATOR INVENTORY")
    indicators = query("""
        SELECT i.id, i.indicator_key, i.layer, i.direction, i.name,
               ds.source_key,
               COUNT(o.id) AS n_obs,
               COUNT(DISTINCT o.region_id) AS n_regions
        FROM dri.indicators i
        LEFT JOIN dri.data_sources ds ON ds.id = i.source_id
        LEFT JOIN dri.observations o ON o.indicator_id = i.id
        GROUP BY i.id, i.indicator_key, i.layer, i.direction, i.name, ds.source_key
        ORDER BY i.layer, i.indicator_key
    """)
    if indicators and "error" not in indicators[0]:
        current_layer = None
        for ind in indicators:
            if ind['layer'] != current_layer:
                current_layer = ind['layer']
                print(f"\n  Layer: {current_layer}")
                print(f"  {'ID':>3s}  {'Indicator Key':<35s} {'Dir':<6s} {'Obs':>7s} {'Regions':>7s}  Source")
                print(f"  {'─'*3}  {'─'*35} {'─'*6} {'─'*7} {'─'*7}  {'─'*15}")
            print(f"  {ind['id']:>3d}  {ind['indicator_key']:<35s} "
                  f"{(ind['direction'] or '?'):<6s} {ind['n_obs']:>7,} "
                  f"{ind['n_regions']:>7,}  {ind.get('source_key') or '(none)'}")
    else:
        print(f"  {indicators}")

    # ── 4. Elasticity Dimension Map (FIXED: indicator_key FK) ──
    section("4. ELASTICITY DIMENSION MAP")
    dim_map = query("""
        SELECT edm.dimension, edm.indicator_key, edm.notes,
               i.name AS indicator_name, i.direction
        FROM dri.elasticity_dimension_map edm
        JOIN dri.indicators i ON i.indicator_key = edm.indicator_key
        ORDER BY edm.dimension, edm.indicator_key
    """)
    if dim_map and "error" not in dim_map[0]:
        current_dim = None
        for d in dim_map:
            if d['dimension'] != current_dim:
                current_dim = d['dimension']
                print(f"\n  Dimension: {current_dim}")
                print(f"  {'Indicator Key':<35s} {'Dir':<6s} Notes")
                print(f"  {'─'*35} {'─'*6} {'─'*40}")
            notes = (d['notes'] or "")[:50]
            print(f"  {d['indicator_key']:<35s} {(d['direction'] or '?'):<6s} {notes}")
    else:
        print(f"  {dim_map}")

    # ── 5. Observation Coverage (FIXED: indicator_key) ──
    section("5. OBSERVATION COVERAGE BY INDICATOR")
    coverage = query("""
        SELECT i.indicator_key, i.layer, r.level AS region_level,
               COUNT(*) AS n_obs,
               MIN(o.observed_date) AS earliest,
               MAX(o.observed_date) AS latest,
               COUNT(DISTINCT r.id) AS n_regions
        FROM dri.observations o
        JOIN dri.indicators i ON o.indicator_id = i.id
        JOIN dri.regions r ON o.region_id = r.id
        GROUP BY i.indicator_key, i.layer, r.level
        ORDER BY i.layer, i.indicator_key, r.level
    """)
    if coverage and "error" not in coverage[0]:
        print(f"  {'Indicator':<35s} {'Layer':<12s} {'Level':<8s} {'Obs':>7s} {'Regions':>7s}  {'From':>12s}  {'To':>12s}")
        print(f"  {'─'*35} {'─'*12} {'─'*8} {'─'*7} {'─'*7}  {'─'*12}  {'─'*12}")
        for c in coverage:
            print(f"  {c['indicator_key']:<35s} {c['layer']:<12s} {c['region_level']:<8s} "
                  f"{c['n_obs']:>7,} {c['n_regions']:>7,}  "
                  f"{str(c['earliest']):>12s}  {str(c['latest']):>12s}")
        total = query_scalar("SELECT count(*) FROM dri.observations")
        print(f"\n  Total observations: {total:,}")
    else:
        print(f"  {coverage}")

    # ── 6. Normalized Scores (FIXED: score, normalization) ──
    section("6. NORMALIZED SCORES COVERAGE")
    norm = query("""
        SELECT i.indicator_key, i.layer,
               ns.normalization AS method,
               COUNT(*) AS n_scores,
               ROUND(AVG(ns.score)::numeric, 4) AS avg,
               ROUND(MIN(ns.score)::numeric, 4) AS min,
               ROUND(MAX(ns.score)::numeric, 4) AS max
        FROM dri.normalized_scores ns
        JOIN dri.indicators i ON ns.indicator_id = i.id
        GROUP BY i.indicator_key, i.layer, ns.normalization
        ORDER BY i.layer, i.indicator_key
    """)
    if norm and "error" not in norm[0]:
        print(f"  {'Indicator':<35s} {'Layer':<10s} {'Method':<8s} {'Count':>7s} {'Avg':>7s} {'Min':>7s} {'Max':>7s}")
        print(f"  {'─'*35} {'─'*10} {'─'*8} {'─'*7} {'─'*7} {'─'*7} {'─'*7}")
        for n in norm:
            print(f"  {n['indicator_key']:<35s} {n['layer']:<10s} {n['method']:<8s} "
                  f"{n['n_scores']:>7,} {str(n['avg']):>7s} {str(n['min']):>7s} {str(n['max']):>7s}")
    else:
        print(f"  {norm}")

    # ── 7. Resilience Index (FIXED: use observed_date) ──
    section("7. RESILIENCE INDEX SUMMARY")
    ri = query("""
        SELECT r.level,
               COUNT(*) AS n_rows,
               ROUND(AVG(ri.overall_score)::numeric, 4) AS avg_score,
               MIN(EXTRACT(YEAR FROM ri.observed_date))::int AS min_year,
               MAX(EXTRACT(YEAR FROM ri.observed_date))::int AS max_year,
               COUNT(DISTINCT r.id) AS n_regions
        FROM dri.resilience_index ri
        JOIN dri.regions r ON ri.region_id = r.id
        GROUP BY r.level ORDER BY r.level
    """)
    if ri and "error" not in ri[0]:
        for row in ri:
            print(f"  Level: {row['level']}")
            print(f"    Rows: {row['n_rows']:,}  Regions: {row['n_regions']:,}  "
                  f"Years: {row['min_year']}-{row['max_year']}  Avg: {row['avg_score']}")

    # ── 8. CEI Summary (FIXED: use observed_date) ──
    section("8. CIVIC ELASTICITY INDEX (CEI)")
    cei = query("""
        SELECT r.level,
               COUNT(*) AS n_scores,
               ROUND(AVG(c.cei_score)::numeric, 4) AS avg_cei,
               ROUND(STDDEV(c.cei_score)::numeric, 4) AS std_cei,
               ROUND(MIN(c.cei_score)::numeric, 4) AS min_cei,
               ROUND(MAX(c.cei_score)::numeric, 4) AS max_cei,
               MIN(EXTRACT(YEAR FROM c.observed_date))::int AS min_year,
               MAX(EXTRACT(YEAR FROM c.observed_date))::int AS max_year,
               COUNT(DISTINCT r.id) AS n_regions,
               ROUND(AVG(c.n_indicators)::numeric, 1) AS avg_n_ind
        FROM dri.civic_elasticity_index c
        JOIN dri.regions r ON c.region_id = r.id
        GROUP BY r.level ORDER BY r.level
    """)
    if cei and "error" not in cei[0]:
        for row in cei:
            print(f"  Level: {row['level']}")
            print(f"    Scores: {row['n_scores']:,}  Regions: {row['n_regions']:,}  "
                  f"Years: {row['min_year']}-{row['max_year']}")
            print(f"    CEI:  avg={row['avg_cei']}  std={row['std_cei']}  "
                  f"range=[{row['min_cei']}, {row['max_cei']}]")
            print(f"    Avg indicators/region: {row['avg_n_ind']}")
    else:
        print(f"  {cei}")

    # ── 9. CEI Dimension breakdown ──
    section("9. CEI DIMENSION SCORES")
    dim_scores = query("""
        SELECT
            ROUND(AVG(assoc_regen_score)::numeric, 4) AS ar_mean,
            ROUND(STDDEV(assoc_regen_score)::numeric, 4) AS ar_std,
            COUNT(assoc_regen_score) AS ar_n,
            ROUND(AVG(bridging_capital_score)::numeric, 4) AS bc_mean,
            ROUND(STDDEV(bridging_capital_score)::numeric, 4) AS bc_std,
            COUNT(bridging_capital_score) AS bc_n,
            ROUND(AVG(norm_renego_score)::numeric, 4) AS nr_mean,
            ROUND(STDDEV(norm_renego_score)::numeric, 4) AS nr_std,
            COUNT(norm_renego_score) AS nr_n
        FROM dri.civic_elasticity_index
    """)
    if dim_scores and "error" not in dim_scores[0]:
        d = dim_scores[0]
        print(f"  {'Dimension':<25s} {'Mean':>8s} {'Std':>8s} {'N':>6s}")
        print(f"  {'─'*25} {'─'*8} {'─'*8} {'─'*6}")
        print(f"  {'Assoc. Regeneration':<25s} {str(d['ar_mean']):>8s} {str(d['ar_std']):>8s} {d['ar_n']:>6,}")
        print(f"  {'Bridging Capital':<25s} {str(d['bc_mean']):>8s} {str(d['bc_std']):>8s} {d['bc_n']:>6,}")
        print(f"  {'Norm. Renegotiation':<25s} {str(d['nr_mean']):>8s} {str(d['nr_std']):>8s} {d['nr_n']:>6,}")

    # ── 10. East vs West CEI ──
    section("10. EAST vs WEST CEI")
    ew = query("""
        SELECT
            CASE WHEN LEFT(r.ags_code, 2) IN ('11','12','13','14','15','16')
                 THEN 'East' ELSE 'West' END AS region_group,
            COUNT(*) AS n,
            ROUND(AVG(c.cei_score)::numeric, 4) AS avg_cei,
            ROUND(STDDEV(c.cei_score)::numeric, 4) AS std_cei,
            ROUND(AVG(c.assoc_regen_score)::numeric, 4) AS avg_ar,
            ROUND(AVG(c.bridging_capital_score)::numeric, 4) AS avg_bc,
            ROUND(AVG(c.norm_renego_score)::numeric, 4) AS avg_nr
        FROM dri.civic_elasticity_index c
        JOIN dri.regions r ON c.region_id = r.id
        WHERE r.level = 'kreis'
        GROUP BY region_group ORDER BY region_group
    """)
    if ew and "error" not in ew[0]:
        print(f"  {'Group':<8s} {'N':>5s} {'CEI':>7s} {'Std':>7s} {'AR':>7s} {'BC':>7s} {'NR':>7s}")
        print(f"  {'─'*8} {'─'*5} {'─'*7} {'─'*7} {'─'*7} {'─'*7} {'─'*7}")
        for row in ew:
            print(f"  {row['region_group']:<8s} {row['n']:>5,} {str(row['avg_cei']):>7s} "
                  f"{str(row['std_cei']):>7s} {str(row['avg_ar']):>7s} "
                  f"{str(row['avg_bc']):>7s} {str(row['avg_nr']):>7s}")

    # ── 11. Ingestion Log (FIXED: source_key) ──
    section("11. INGESTION LOG (last 20)")
    log = query("""
        SELECT id, source_key, indicator_key, status, rows_inserted, 
               started_at, error_message
        FROM dri.ingestion_log ORDER BY id DESC LIMIT 20
    """)
    if log and "error" not in log[0]:
        print(f"  {'ID':>4s}  {'Source':<20s} {'Indicator':<25s} {'Status':<8s} {'Rows':>6s}  Error")
        print(f"  {'─'*4}  {'─'*20} {'─'*25} {'─'*8} {'─'*6}  {'─'*30}")
        for e in log:
            err = (e['error_message'] or "")[:35]
            print(f"  {e['id']:>4d}  {(e['source_key'] or ''):<20s} "
                  f"{(e['indicator_key'] or ''):<25s} {(e['status'] or ''):<8s} "
                  f"{(e['rows_inserted'] or 0):>6,}  {err}")

    # ── 12. Data freshness ──
    section("12. DATA FRESHNESS (latest observation per indicator)")
    fresh = query("""
        SELECT i.indicator_key, i.layer,
               MAX(o.observed_date) AS latest_obs,
               MAX(o.ingested_at) AS last_ingested
        FROM dri.observations o
        JOIN dri.indicators i ON o.indicator_id = i.id
        GROUP BY i.indicator_key, i.layer
        ORDER BY MAX(o.ingested_at) DESC
    """)
    if fresh and "error" not in fresh[0]:
        print(f"  {'Indicator':<35s} {'Layer':<12s} {'Latest Obs':>12s}  {'Ingested':>20s}")
        print(f"  {'─'*35} {'─'*12} {'─'*12}  {'─'*20}")
        for f in fresh:
            latest = str(f['latest_obs'] or "")[:12]
            ingested = str(f['last_ingested'] or "")[:19]
            print(f"  {f['indicator_key']:<35s} {f['layer']:<12s} {latest:>12s}  {ingested:>20s}")

    # ── 13. Spatial info ──
    section("13. SPATIAL COVERAGE")
    geo = query("""
        SELECT level, COUNT(geom) AS with_geom, COUNT(*) AS total
        FROM dri.regions GROUP BY level ORDER BY level
    """)
    if geo and "error" not in geo[0]:
        for g in geo:
            print(f"  {g['level']}: {g['with_geom']}/{g['total']} with geometry")

    print(f"\n\n{SEP}")
    print("  END OF DATABASE DOCUMENTATION (v2)")
    print(SEP)


if __name__ == "__main__":
    main()
