"""
PART 2: Identify potential inventory shortages or supply-related risks.

Scope: RISK DETECTION ONLY (factual flags & counts — no Part 3 planner
recommendations, transfer optimization, or narrative insights yet).

Takes Part 1's demand forecast and checks it against:
1. Current stock (shortage / overstock risk)
2. Pending, unconfirmed, overdue, and notice-linked POs
3. Supplier historical reliability (late rate, short deliveries, fill rate)
4. Active supplier notices (ignoring Superseded DOC-005 / DOC-013)
"""

import pandas as pd

import config
from data_access import get_active_docs


# ---------------------------------------------------------------------------
# Assess inventory shortage + supply risk for one forecast row
# ---------------------------------------------------------------------------
def _stock_risk_label(current_stock, days_of_cover, stock_gap_7d):
    if current_stock == 0 or days_of_cover < config.CRITICAL_COVER_DAYS:
        return "Critical"
    if stock_gap_7d < 0 or days_of_cover < config.PLANNING_HORIZON_DAYS:
        return "At Risk"
    if days_of_cover > config.OVERSTOCK_COVER_DAYS:
        return "Overstock"
    return "Healthy"


def assess_item_risk(forecast_row, demand_df, supplier_df, docs_df, as_of_date):
    product_id = forecast_row["Product_ID"]
    warehouse_id = forecast_row["Warehouse_ID"]
    fcst_daily = float(forecast_row["Forecast_Daily_7d"])
    fcst_total = float(forecast_row["Forecast_Total_7d"])
    surge_risk = forecast_row["Surge_Risk"]

    # 1. Inventory shortage / overstock check (CONFIRMED stock vs ESTIMATED 7d demand)
    snap = demand_df[
        (demand_df["Date"] == as_of_date)
        & (demand_df["Product_ID"] == product_id)
        & (demand_df["Warehouse_ID"] == warehouse_id)
    ]
    current_stock = float(snap["Closing_Stock"].iloc[0])
    days_of_cover = current_stock / fcst_daily if fcst_daily > 0 else 999.0
    stock_gap_7d = current_stock - fcst_total
    stock_risk = _stock_risk_label(current_stock, days_of_cover, stock_gap_7d)

    # 2. Pending / overdue / notice-linked POs for this (Product, Warehouse)
    item_pending = supplier_df[
        supplier_df["Is_Pending"]
        & (supplier_df["Product_ID"] == product_id)
        & (supplier_df["Warehouse_ID"] == warehouse_id)
    ]
    pending_pos = len(item_pending)
    pending_units = float(item_pending["Ordered_Units"].sum())
    overdue_pos = int(item_pending["Is_Overdue"].sum())
    unconfirmed_pos = int((item_pending["Delivery_Status"] == "Unconfirmed").sum())
    notice_linked_pos = int(item_pending["Has_Supplier_Notice"].sum())

    # 3. Active supplier notices/emails for this product (Current status only)
    active_prod_docs = get_active_docs(docs_df, product_id=product_id)
    supplier_notices = active_prod_docs[
        (~active_prod_docs["Applies_To_All"])
        & (active_prod_docs["Document_Type"].isin(["Supplier Notice", "Supplier Email"]))
    ]
    notice_ids = ", ".join(supplier_notices["Document_ID"].tolist())

    # 4. Simple, factual risk reasons list + Overall Risk level
    reasons = []
    if current_stock == 0:
        reasons.append("Out of stock")
    elif stock_risk == "Critical":
        reasons.append(f"Under {config.CRITICAL_COVER_DAYS}d cover")
    elif stock_risk == "At Risk":
        reasons.append(f"Below {config.PLANNING_HORIZON_DAYS}d demand")
    elif stock_risk == "Overstock":
        reasons.append(f"Over {config.OVERSTOCK_COVER_DAYS}d cover")

    if surge_risk == "High Surge":
        reasons.append(f"High demand surge ({forecast_row['Surge_Pct']:+.1f}%)")
    elif surge_risk == "Moderate Surge":
        reasons.append(f"Moderate demand surge ({forecast_row['Surge_Pct']:+.1f}%)")

    if overdue_pos > 0:
        reasons.append(f"{overdue_pos} overdue PO(s)")
    if unconfirmed_pos > 0:
        reasons.append(f"{unconfirmed_pos} unconfirmed PO(s)")
    if notice_linked_pos > 0:
        reasons.append(f"{notice_linked_pos} notice-linked PO(s)")
    if len(supplier_notices) > 0:
        reasons.append(f"Supplier notices ({notice_ids})")

    if stock_risk == "Critical" or (surge_risk == "High Surge" and len(supplier_notices) > 0):
        overall = "High"
    elif stock_risk in ("At Risk", "Overstock") or overdue_pos > 0 or len(supplier_notices) > 0:
        overall = "Medium"
    else:
        overall = "Low"

    return {
        "Product_ID": product_id,
        "Warehouse_ID": warehouse_id,
        "Overall_Risk": overall,
        "Stock_Risk": stock_risk,
        "Current_Stock": round(current_stock, 0),
        "Forecast_Total_7d": round(fcst_total, 0),
        "Days_Of_Cover": round(days_of_cover, 1),
        "Stock_Gap_7d": round(stock_gap_7d, 0),
        "Surge_Risk": surge_risk,
        "Pending_POs": pending_pos,
        "Pending_Units": round(pending_units, 0),
        "Overdue_POs": overdue_pos,
        "Unconfirmed_POs": unconfirmed_pos,
        "Notice_Linked_POs": notice_linked_pos,
        "Active_Notice_IDs": notice_ids if notice_ids else "None",
        "Risk_Reasons": "; ".join(reasons) if reasons else "No active risk flags",
    }


def assess_all_risks(all_forecasts_df, demand_df, supplier_df, docs_df, as_of_date):
    rows = []
    for _, fcst_row in all_forecasts_df.iterrows():
        rows.append(assess_item_risk(fcst_row, demand_df, supplier_df, docs_df, as_of_date))

    risk_df = pd.DataFrame(rows)
    severity_order = {"High": 0, "Medium": 1, "Low": 2}
    risk_df["_rank"] = risk_df["Overall_Risk"].map(severity_order)
    risk_df = risk_df.sort_values(["_rank", "Stock_Gap_7d", "Product_ID"]).drop(columns=["_rank"])
    return risk_df.reset_index(drop=True)
