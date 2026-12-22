"""
Central settings for the supply chain planning MVP.
Change paths or static business parameters here instead of inside formulas.

Tags:
- CONFIRMED : directly from the Excel data
- POLICY    : active rule from Operational_Documents (Status = Current)
- ASSUMED   : placeholder value to review with a planner (DOC-018)
"""

from pathlib import Path

# File paths
BASE_DIR = Path(__file__).resolve().parent
RAW_EXCEL_PATH = BASE_DIR / "Dataset" / "IIT_Supply_Chain_Hackathon_Dataset 1.xlsx"
PROCESSED_DIR = BASE_DIR / "processed"

DEMAND_CSV = PROCESSED_DIR / "demand_inventory_clean.csv"
SUPPLIERS_CSV = PROCESSED_DIR / "supplier_deliveries_clean.csv"
DOCS_CSV = PROCESSED_DIR / "operational_documents_clean.csv"
RECON_CSV = PROCESSED_DIR / "receipt_reconciliation.csv"
ISSUES_CSV = PROCESSED_DIR / "data_quality_issues.csv"
METADATA_JSON = PROCESSED_DIR / "metadata.json"

# Leave as None to auto-use the latest date in Demand_Inventory (2026-09-28)
AS_OF_DATE = None

# Confirmed & policy values
PLANNING_HORIZON_DAYS = 7       # POLICY: DOC-002, DOC-009
TRANSFER_LEAD_TIME_DAYS = 5     # POLICY: DOC-001 (ignores old 2-day DOC-013)
EMERGENCY_SUPPLIER_ID = "S206"  # CONFIRMED: DOC-006
EMERGENCY_PREMIUM_PCT = 0.25    # CONFIRMED: DOC-006 & Unit_Cost_INR (1.25x)
ROLLING_DEMAND_WINDOW_DAYS = 7  # Days used to estimate missing stockout demand

# Editable placeholder assumptions (optional — set values later if needed)
DEFAULT_LOCAL_BUFFER_DAYS = {
    "WH-NORTH": 7,  # ASSUMED: DOC-007 requires a local buffer
    "WH-SOUTH": 7,  # ASSUMED
    "WH-WEST": 7,   # ASSUMED: DOC-020 prioritizes regional commitments
}

HOLDING_COST_PER_UNIT_DAY_INR = None  # ASSUMED: optional
TRANSFER_COST_PER_UNIT_INR = None     # ASSUMED: optional
DAILY_PRODUCTION_CAPACITY = None      # ASSUMED: optional ceiling for what-if mode only

# Demand surge rules (compare forecast daily avg vs earlier weeks' baseline)
BASELINE_WEEKS = 4           # Number of prior weeks used as normal baseline
SURGE_HIGH_RATIO = 1.25      # ASSUMED: +25% or more above baseline = High Surge
SURGE_MODERATE_RATIO = 1.12  # ASSUMED: +12% to +25% above baseline = Moderate Surge

# Inventory shortage & overstock thresholds (Part 2: risk identification)
CRITICAL_COVER_DAYS = 2      # ASSUMED: < 2 days cover (or 0 stock) = Critical
OVERSTOCK_COVER_DAYS = 30    # ASSUMED: > 30 days cover = Overstock watch
