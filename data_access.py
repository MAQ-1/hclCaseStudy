"""
Simple helper to load processed CSVs in any future script or dashboard:

    from data_access import load_data
    data = load_data()
"""

import json
import pandas as pd

import config


def load_data():
    if not config.DEMAND_CSV.exists():
        raise FileNotFoundError("Processed CSVs not found. Run 'python preprocess.py' first.")

    demand = pd.read_csv(config.DEMAND_CSV, parse_dates=["Date"])
    suppliers = pd.read_csv(
        config.SUPPLIERS_CSV,
        parse_dates=["Order_Date", "Promised_Date", "Actual_Delivery_Date"],
    )
    docs = pd.read_csv(config.DOCS_CSV, parse_dates=["Effective_Date"])
    reconciliation = pd.read_csv(config.RECON_CSV, parse_dates=["Date"])
    issues = pd.read_csv(config.ISSUES_CSV)
    metadata = json.loads(config.METADATA_JSON.read_text(encoding="utf-8"))

    # Restore blank text fields to "" instead of NaN
    demand["Notes"] = demand["Notes"].fillna("")
    suppliers["Supplier_Notice_Ref"] = suppliers["Supplier_Notice_Ref"].fillna("")
    for col in ["Tagged_Product", "Tagged_Supplier", "Tagged_Warehouse"]:
        docs[col] = docs[col].fillna("")

    return {
        "demand": demand,
        "suppliers": suppliers,
        "docs": docs,
        "reconciliation": reconciliation,
        "issues": issues,
        "metadata": metadata,
    }


def get_latest_snapshot(demand_df, as_of_date=None):
    target = pd.Timestamp(as_of_date) if as_of_date else demand_df["Date"].max()
    return demand_df[demand_df["Date"] == target].sort_values(
        ["Product_ID", "Warehouse_ID"]
    ).reset_index(drop=True)


def get_item_history(demand_df, product_id, warehouse_id=None):
    mask = demand_df["Product_ID"] == product_id
    if warehouse_id:
        mask = mask & (demand_df["Warehouse_ID"] == warehouse_id)
    return demand_df[mask].sort_values(["Warehouse_ID", "Date"]).reset_index(drop=True)


def get_active_docs(docs_df, product_id=None, supplier_id=None, warehouse_id=None):
    active = docs_df[docs_df["Is_Active"]].copy()
    if not any([product_id, supplier_id, warehouse_id]):
        return active.reset_index(drop=True)

    match = active["Applies_To_All"]
    if product_id:
        match = match | (active["Tagged_Product"] == product_id)
    if supplier_id:
        match = match | (active["Tagged_Supplier"] == supplier_id)
    if warehouse_id:
        match = match | (active["Tagged_Warehouse"] == warehouse_id)

    return active[match].sort_values("Effective_Date", ascending=False).reset_index(drop=True)
