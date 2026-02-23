# Democratic Resilience Project — CLAUDE.md

## Project Overview
Sub-national indicator database for analyzing democratic resilience at the 
Kreis (NUTS-3) level across Germany (401 Kreise) and later on once project 
funding is aquired, Netherlands and Denmark.
Mixed-methods doctoral research integrating empirical governance data with 
normative democratic theory.

## Tech Stack
- PostgreSQL 14+ with PostGIS 3+
- Python 3.10+
- Key libs: psycopg2, pandas, requests

## Database
- Name: democratic_resilience
- Schema: public
- Key tables: kreise, bundeslaender, kreis_annual, acled_events
- Materialized views: mv_kreis_latest, mv_east_west, mv_bbsr_comparison
- Credentials: see .env (never commit)

## Project Structure
- config.py — env vars, logging, indicator definitions
- database.py — ThreadedConnectionPool, spatial helpers
- main.py — pipeline orchestrator (6 stages)
- downloaders/ — one module per data source
  - genesis_api.py — Regionaldatenbank (GENESIS)
  - acled_api.py — conflict/protest events
  - bundeswahlleiter.py — election data
  - rki.py — COVID data

## API Authentication Notes
- GENESIS Regionaldatenbank: token goes in 'username' header, empty 'password'
- ACLED: OAuth2 password grant → Bearer token (24h expiry)
- Credentials stored in .env, never hardcoded

## Current Status
- Infrastructure complete, running with synthetic data
- Priority: replace synthetic data with real API calls
- GENESIS auth fix still needs testing on live machine

## Key Indicators
- SC-01: Turnout (Bundestag), SC-11: Unemployment, NR-07: Extremist Vote Share
- IA-01: Local Revenue Autonomy, IA-06: COVID Incidence
- SC-20–26: ACLED protest/conflict events

## Coding Conventions
- Use psycopg2 %s placeholders (not ?)
- Bulk inserts via execute_values with page_size=5000
- All loaders return (records_inserted, records_updated)
- Log pipeline events to pipeline_log table
