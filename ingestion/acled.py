"""
Ingestion for ACLED (Armed Conflict Location & Event Data).
Fetches protest and demonstration events for Germany.

API uses OAuth token authentication (as of 2025):
  1. POST credentials to /oauth/token → get access_token (24h) + refresh_token (14d)
  2. Use Bearer token in Authorization header for data requests

Requires free registration at: https://acleddata.com/user/register
Set ACLED_EMAIL and ACLED_PASSWORD in .env
"""
import requests
import pandas as pd
from datetime import date, datetime

from config.settings import (
    ACLED_EMAIL, ACLED_PASSWORD, ACLED_BASE_URL, ACLED_TOKEN_URL
)
from utils.db import (
    get_or_create_indicator, get_region_id,
    upsert_observations, log_ingestion, complete_ingestion
)


class ACLEDClient:
    """Client for the ACLED API with OAuth authentication."""

    def __init__(self):
        self.email = ACLED_EMAIL
        self.password = ACLED_PASSWORD
        self.base_url = ACLED_BASE_URL
        self.token_url = ACLED_TOKEN_URL
        self.access_token = None
        self.session = requests.Session()

    def is_configured(self) -> bool:
        return bool(self.email and self.password)

    def authenticate(self) -> bool:
        """Obtain OAuth access token."""
        try:
            resp = self.session.post(
                self.token_url,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "username": self.email,
                    "password": self.password,
                    "grant_type": "password",
                    "client_id": "acled",
                },
                timeout=30,
            )

            if resp.status_code != 200:
                print(f"  ACLED auth failed: HTTP {resp.status_code}")
                print(f"  Response: {resp.text[:200]}")
                return False

            data = resp.json()
            self.access_token = data.get("access_token")
            if self.access_token:
                expires = data.get("expires_in", "?")
                print(f"  ACLED authenticated (token expires in {expires}s)")
                return True
            else:
                print(f"  ACLED auth: no access_token in response")
                return False

        except Exception as e:
            print(f"  ACLED auth error: {e}")
            return False

    def _get(self, endpoint: str, params: dict) -> requests.Response:
        """Make an authenticated GET request."""
        return self.session.get(
            f"{self.base_url}/{endpoint}",
            headers={"Authorization": f"Bearer {self.access_token}"},
            params=params,
            timeout=60,
        )

    def fetch_germany_events(self, start_date: str = "2018-01-01",
                              end_date: str = None,
                              limit: int = 5000) -> pd.DataFrame:
        """
        Fetch events from ACLED for Germany.

        Args:
            start_date: ISO format start date
            end_date: ISO format end date (default: today)
            limit: max results
        """
        if not self.access_token:
            if not self.authenticate():
                return pd.DataFrame()

        if end_date is None:
            end_date = date.today().isoformat()

        params = {
            "country": "Germany",
            "event_date": f"{start_date}|{end_date}",
            "event_date_where": "BETWEEN",
            "limit": limit,
        }

        try:
            resp = self._get("acled/read", params)

            if resp.status_code == 401:
                # Token expired, try re-auth
                print("  Token expired, re-authenticating...")
                if self.authenticate():
                    resp = self._get("acled/read", params)
                else:
                    return pd.DataFrame()

            if resp.status_code != 200:
                print(f"  ACLED API error: HTTP {resp.status_code}")
                print(f"  Response: {resp.text[:200]}")
                return pd.DataFrame()

            data = resp.json()

            # Response format: {"status": 200, "success": true, "data": [...]}
            # or just a list, depending on endpoint version
            if isinstance(data, dict):
                records = data.get("data", [])
                if not records and "results" in data:
                    records = data["results"]
            elif isinstance(data, list):
                records = data
            else:
                print(f"  Unexpected response format: {type(data)}")
                return pd.DataFrame()

            if not records:
                print(f"  No events returned")
                return pd.DataFrame()

            return pd.DataFrame(records)

        except Exception as e:
            print(f"  ACLED fetch error: {e}")
            return pd.DataFrame()


def ingest_acled_protests():
    """
    Fetch ACLED event data and store both as raw events (with PostGIS points)
    and as aggregated monthly counts for the surface layer indicator.
    """
    from utils.db import get_connection
    import psycopg2.extras

    client = ACLEDClient()
    if not client.is_configured():
        print("\n⚠ ACLED not configured — skipping")
        print("  Register free at https://acleddata.com/user/register")
        print("  Then add ACLED_EMAIL and ACLED_PASSWORD to .env")
        return

    print(f"\n{'='*60}")
    print(f"Fetching ACLED event data for Germany")
    print(f"{'='*60}\n")

    if not client.authenticate():
        return

    log_id = log_ingestion("acled", "protest_events")

    try:
        df = client.fetch_germany_events(start_date="2018-01-01")

        if df.empty:
            complete_ingestion(log_id, "error", error_message="No data returned")
            return

        print(f"  Downloaded: {len(df)} events")
        print(f"  Columns: {list(df.columns)[:10]}...")

        # Show event type breakdown
        if "event_type" in df.columns:
            print(f"  Event types: {dict(df['event_type'].value_counts())}")

        # ── Store raw events in dri.events ────────────────────────────
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM dri.data_sources WHERE source_key = 'acled'")
            source_id = cur.fetchone()[0]

            events_inserted = 0
            for _, row in df.iterrows():
                try:
                    lat = row.get("latitude")
                    lon = row.get("longitude")
                    has_coords = (lat and lon and
                                  str(lat).replace(".", "").replace("-", "").isdigit() and
                                  str(lon).replace(".", "").replace("-", "").isdigit())

                    geom_sql = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)" if has_coords else "NULL"
                    geom_params = [float(lon), float(lat)] if has_coords else []

                    event_id = row.get("event_id_cnty") or row.get("event_id") or ""
                    notes = str(row.get("notes", ""))[:500]

                    cur.execute(f"""
                        INSERT INTO dri.events
                            (source_id, event_date, event_type, sub_type,
                             description, location_name,
                             geom,
                             fatalities, source_ref, raw_data)
                        VALUES (%s, %s, %s, %s, %s, %s,
                                {geom_sql},
                                %s, %s, %s)
                        ON CONFLICT DO NOTHING
                    """, [
                        source_id,
                        row.get("event_date"),
                        row.get("event_type"),
                        row.get("sub_event_type"),
                        notes,
                        row.get("location", ""),
                        *geom_params,
                        int(row.get("fatalities", 0) or 0),
                        str(event_id),
                        psycopg2.extras.Json(
                            {k: str(v) for k, v in row.items()
                             if k in ("event_type", "sub_event_type", "actor1",
                                      "actor2", "admin1", "admin2", "source")}
                        ),
                    ])
                    events_inserted += 1
                except Exception as e:
                    continue

            conn.commit()
            cur.close()

        print(f"  ✓ Stored {events_inserted} events in dri.events")

        # ── Aggregate to monthly counts ───────────────────────────────
        date_col = "event_date"
        if date_col in df.columns:
            df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
            df_valid = df.dropna(subset=[date_col])
            monthly = df_valid.groupby(df_valid[date_col].dt.to_period("M")).size()

            indicator_id = get_or_create_indicator(
                "protest_events",
                {
                    "layer": "surface",
                    "source": "acled",
                    "description": "Monthly event count — Germany (all types)",
                    "unit": "count",
                    "direction": "neutral",
                    "frequency": "monthly",
                }
            )
            national_region_id = get_region_id("00")

            rows = []
            for period, count in monthly.items():
                rows.append({
                    "indicator_id": indicator_id,
                    "region_id": national_region_id,
                    "observed_date": date(period.year, period.month, 1),
                    "period_type": "monthly",
                    "value": float(count),
                    "raw_metadata": {"source": "acled", "country": "Germany"},
                })

            obs_count = upsert_observations(rows)
            complete_ingestion(log_id, "success",
                               rows_inserted=events_inserted + obs_count)
            print(f"  ✓ {obs_count} monthly aggregate observations")
        else:
            complete_ingestion(log_id, "partial",
                               rows_inserted=events_inserted,
                               error_message="No event_date column for aggregation")

    except Exception as e:
        complete_ingestion(log_id, "error", error_message=str(e))
        print(f"  ✗ Error: {e}")


if __name__ == "__main__":
    ingest_acled_protests()
