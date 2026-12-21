#!/usr/bin/env python3
"""
Initialize the Democratic Resilience Index database.
Creates schema, tables, indexes, and seeds reference data.
"""
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from utils.db import execute_sql_file, get_connection


def setup_database():
    """Create all tables and seed data."""
    print("="*60)
    print("Democratic Resilience Index — Database Setup")
    print("="*60)

    # Test connection
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT version()")
            version = cur.fetchone()[0]
            print(f"\n✓ Connected to PostgreSQL")
            print(f"  {version[:60]}...")

            # Check PostGIS
            cur.execute("SELECT PostGIS_Version()")
            postgis = cur.fetchone()[0]
            print(f"  PostGIS: {postgis}")
            cur.close()
    except Exception as e:
        print(f"\n✗ Database connection failed: {e}")
        print(f"\nCheck your .env file or environment variables:")
        print(f"  DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD")
        sys.exit(1)

    # A database that already has the schema is left alone
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT to_regclass('dri.regions') IS NOT NULL")
        exists = cur.fetchone()[0]
        cur.close()
    if exists:
        print("\n✓ The schema dri already exists, nothing changed.")
        print("  Run a new migration on its own: psql -v ON_ERROR_STOP=1 -f sql/<file>")
        return

    # Run the numbered migrations in order; queries.sql and backfill_regions.sql are not migrations
    sql_dir = Path(__file__).parent / "sql"
    sql_files = sorted(sql_dir.glob("[0-9][0-9][0-9]_*.sql"))

    for sql_file in sql_files:
        print(f"\nRunning: {sql_file.name}")
        execute_sql_file(str(sql_file))

    print(f"\n{'='*60}")
    print("✓ Database setup complete!")
    print(f"{'='*60}")

    # Show summary
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM dri.data_sources")
        print(f"  Data sources: {cur.fetchone()[0]}")
        cur.execute("SELECT COUNT(*) FROM dri.regions")
        print(f"  Regions: {cur.fetchone()[0]}")
        cur.close()


if __name__ == "__main__":
    setup_database()
