"""
Database connection and helper utilities.
"""
import psycopg2
from psycopg2.extras import execute_values, RealDictCursor
from contextlib import contextmanager
from config.settings import DB_CONFIG


@contextmanager
def get_connection():
    """Yield a psycopg2 connection, auto-close on exit."""
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_cursor(dict_cursor=False):
    """Yield a cursor within a managed connection."""
    cursor_factory = RealDictCursor if dict_cursor else None
    with get_connection() as conn:
        cur = conn.cursor(cursor_factory=cursor_factory)
        try:
            yield cur
            conn.commit()
        finally:
            cur.close()


def execute_sql_file(filepath: str):
    """Execute a .sql file against the database."""
    with open(filepath, "r", encoding="utf-8") as f:
        # psql commands such as \echo are not SQL; psycopg2 cannot run them
        sql = "".join(line for line in f if not line.lstrip().startswith("\\"))
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(sql)
        conn.commit()
        cur.close()
    print(f"✓ Executed: {filepath}")


def get_or_create_indicator(indicator_key: str, metadata: dict) -> int:
    """
    Ensure an indicator exists in dri.indicators and return its id.
    """
    with get_connection() as conn:
        cur = conn.cursor()

        # Check if exists
        cur.execute(
            "SELECT id FROM dri.indicators WHERE indicator_key = %s",
            (indicator_key,)
        )
        row = cur.fetchone()
        if row:
            return row[0]

        # Get source id
        cur.execute(
            "SELECT id FROM dri.data_sources WHERE source_key = %s",
            (metadata.get("source", "unknown"),)
        )
        source_row = cur.fetchone()
        source_id = source_row[0] if source_row else None

        # Insert
        cur.execute("""
            INSERT INTO dri.indicators
                (indicator_key, layer, source_id, name, description, unit, direction, frequency)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (
            indicator_key,
            metadata.get("layer", "deep"),
            source_id,
            metadata.get("description", indicator_key),
            metadata.get("description", ""),
            metadata.get("unit", ""),
            metadata.get("direction", "neutral"),
            metadata.get("frequency", "annual"),
        ))
        new_id = cur.fetchone()[0]
        conn.commit()
        cur.close()
        return new_id


def get_region_id(ags_code: str) -> int | None:
    """Look up a region id by AGS code."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM dri.regions WHERE ags_code = %s", (ags_code,))
        row = cur.fetchone()
        cur.close()
        return row[0] if row else None


def upsert_observations(rows: list[dict]):
    """
    Bulk upsert observations.
    Each row: {indicator_id, region_id, observed_date, period_type, value, raw_metadata}
    """
    if not rows:
        return 0

    with get_connection() as conn:
        cur = conn.cursor()
        sql = """
            INSERT INTO dri.observations
                (indicator_id, region_id, observed_date, period_type, value,
                 confidence_low, confidence_high, raw_metadata)
            VALUES %s
            ON CONFLICT (indicator_id, region_id, observed_date, period_type)
            DO UPDATE SET
                value = EXCLUDED.value,
                confidence_low = EXCLUDED.confidence_low,
                confidence_high = EXCLUDED.confidence_high,
                raw_metadata = EXCLUDED.raw_metadata,
                ingested_at = NOW()
        """
        values = [
            (
                r["indicator_id"],
                r.get("region_id"),
                r["observed_date"],
                r.get("period_type", "annual"),
                r["value"],
                r.get("confidence_low"),
                r.get("confidence_high"),
                psycopg2.extras.Json(r.get("raw_metadata")) if r.get("raw_metadata") else None,
            )
            for r in rows
        ]
        execute_values(cur, sql, values)
        count = len(values)      # cur.rowcount only counts the last batch of 100
        conn.commit()
        cur.close()
        return count


def log_ingestion(source_key: str, indicator_key: str = None,
                  status: str = "running", **kwargs) -> int:
    """Create or update an ingestion log entry."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO dri.ingestion_log
                (source_key, indicator_key, status, rows_inserted, error_message, parameters)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (
            source_key,
            indicator_key,
            status,
            kwargs.get("rows_inserted", 0),
            kwargs.get("error_message"),
            psycopg2.extras.Json(kwargs.get("parameters")) if kwargs.get("parameters") else None,
        ))
        log_id = cur.fetchone()[0]
        conn.commit()
        cur.close()
        return log_id


def complete_ingestion(log_id: int, status: str, rows_inserted: int = 0,
                       error_message: str = None):
    """Mark an ingestion log entry as complete."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            UPDATE dri.ingestion_log
            SET completed_at = NOW(), status = %s,
                rows_inserted = %s, error_message = %s
            WHERE id = %s
        """, (status, rows_inserted, error_message, log_id))
        conn.commit()
        cur.close()
