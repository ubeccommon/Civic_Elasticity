"""
Configuration for Democratic Resilience Index prototype.
Loads from .env file or environment variables.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from project root
PROJECT_ROOT = Path(__file__).parent.parent.resolve()
load_dotenv(PROJECT_ROOT / ".env")

# ─── Database ────────────────────────────────────────────────────────────────
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", 5432)),
    "dbname": os.getenv("DB_NAME", "democratic_resilience"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

DATABASE_URL = (
    f"postgresql://{DB_CONFIG['user']}:{DB_CONFIG['password']}"
    f"@{DB_CONFIG['host']}:{DB_CONFIG['port']}/{DB_CONFIG['dbname']}"
)

# ─── GENESIS API ─────────────────────────────────────────────────────────────
GENESIS_BASE_URL = "https://www-genesis.destatis.de/genesisWS/rest/2020"
GENESIS_USERNAME = os.getenv("GENESIS_USERNAME", "GAST")
GENESIS_PASSWORD = os.getenv("GENESIS_PASSWORD", "GAST")

# ─── ACLED ───────────────────────────────────────────────────────────────────
ACLED_EMAIL = os.getenv("ACLED_EMAIL", "")
ACLED_PASSWORD = os.getenv("ACLED_PASSWORD", "")
ACLED_BASE_URL = "https://acleddata.com/api"
ACLED_TOKEN_URL = "https://acleddata.com/oauth/token"

# ─── Regionalstatistik ──────────────────────────────────────────────────────
REGIO_BASE_URL = "https://www.regionalstatistik.de/genesisWS/rest/2020"
REGIO_USERNAME = os.getenv("REGIO_USERNAME", "")
REGIO_PASSWORD = os.getenv("REGIO_PASSWORD", "")

# ─── Aquifer Layer Definitions ───────────────────────────────────────────────
# Each indicator belongs to a layer and has metadata for normalization
INDICATOR_REGISTRY = {
    # ── DEEP AQUIFER (structural, years–decades) ─────────────────────────
    "gini_coefficient": {
        "layer": "deep",
        "source": "eurostat",
        "description": "Income inequality (Gini coefficient, equivalised disposable income)",
        "unit": "index_0_100",
        "direction": "negative",  # higher = worse for resilience
        "frequency": "annual",
    },
    "population_total": {
        "layer": "deep",
        "source": "destatis",
        "genesis_table": "12411-0001",
        "description": "Total population by Bundesland",
        "unit": "persons",
        "direction": "neutral",
        "frequency": "annual",
    },
    "unemployment_rate": {
        "layer": "deep",
        "source": "destatis",
        "genesis_table": "13231-0001",
        "genesis_filter": {"2_variable_attribute_code": "DG", "3_variable_attribute_code": "WERTORG"},
        "description": "Unemployment rate (original value, Germany total)",
        "unit": "percent",
        "direction": "negative",
        "frequency": "annual",
    },
    "education_tertiary_share": {
        "layer": "deep",
        "source": "destatis",
        "genesis_table": "21111-0001",
        "genesis_filter": {"1_variable_attribute_code": "DG"},
        "genesis_filter_na": ["2_variable_attribute_code"],
        "description": "Students at higher education institutions (total)",
        "unit": "count",
        "direction": "positive",  # higher = better for resilience
        "frequency": "annual",
    },

    # ── PERCOLATION LAYER (medium-term, months–years) ────────────────────
    "voter_turnout": {
        "layer": "percolation",
        "source": "bundeswahlleiter",
        "description": "Voter turnout in federal elections",
        "unit": "percent",
        "direction": "positive",
        "frequency": "per_election",
    },
    "party_fragmentation": {
        "layer": "percolation",
        "source": "bundeswahlleiter",
        "description": "Effective number of parliamentary parties (ENPP)",
        "unit": "index",
        "direction": "neutral",
        "frequency": "per_election",
    },

    # ── V-DEM DEMOCRACY INDICES ──────────────────────────────────────────
    "vdem_electoral_democracy": {
        "layer": "percolation",
        "source": "vdem",
        "vdem_code": "v2x_polyarchy",
        "description": "V-Dem Electoral Democracy Index",
        "unit": "index_0_1",
        "direction": "positive",
        "frequency": "annual",
    },
    "vdem_liberal_democracy": {
        "layer": "percolation",
        "source": "vdem",
        "vdem_code": "v2x_libdem",
        "description": "V-Dem Liberal Democracy Index",
        "unit": "index_0_1",
        "direction": "positive",
        "frequency": "annual",
    },
    "vdem_participatory_democracy": {
        "layer": "percolation",
        "source": "vdem",
        "vdem_code": "v2x_partipdem",
        "description": "V-Dem Participatory Democracy Index",
        "unit": "index_0_1",
        "direction": "positive",
        "frequency": "annual",
    },
    "vdem_deliberative_democracy": {
        "layer": "percolation",
        "source": "vdem",
        "vdem_code": "v2x_delibdem",
        "description": "V-Dem Deliberative Democracy Index",
        "unit": "index_0_1",
        "direction": "positive",
        "frequency": "annual",
    },
    "vdem_egalitarian_democracy": {
        "layer": "percolation",
        "source": "vdem",
        "vdem_code": "v2x_egaldem",
        "description": "V-Dem Egalitarian Democracy Index",
        "unit": "index_0_1",
        "direction": "positive",
        "frequency": "annual",
    },
    "vdem_press_freedom": {
        "layer": "percolation",
        "source": "vdem",
        "vdem_code": "v2x_freexp_altinf",
        "description": "Freedom of expression and alternative info index",
        "unit": "index_0_1",
        "direction": "positive",
        "frequency": "annual",
    },

    # ── SURFACE LAYER (fast signals, days–weeks) ─────────────────────────
    "protest_events": {
        "layer": "surface",
        "source": "acled",
        "description": "Protest and demonstration events in Germany",
        "unit": "count",
        "direction": "neutral",  # protests can signal healthy or stressed democracy
        "frequency": "daily",
    },
}

# Mapping of German Bundesländer to their AGS codes (for spatial queries)
BUNDESLAENDER = {
    "01": "Schleswig-Holstein",
    "02": "Hamburg",
    "03": "Niedersachsen",
    "04": "Bremen",
    "05": "Nordrhein-Westfalen",
    "06": "Hessen",
    "07": "Rheinland-Pfalz",
    "08": "Baden-Württemberg",
    "09": "Bayern",
    "10": "Saarland",
    "11": "Berlin",
    "12": "Brandenburg",
    "13": "Mecklenburg-Vorpommern",
    "14": "Sachsen",
    "15": "Sachsen-Anhalt",
    "16": "Thüringen",
}
