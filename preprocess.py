"""
Simple Excel -> CSV preprocessing pipeline.

Rule: CLEAN, FLAG, DO NOT OVERWRITE.
Original Excel columns stay untouched. Helper columns and flags are added
beside them so future business rules and audits stay accurate and explainable.

Requires: pandas, openpyxl
Run:      python preprocess.py
"""

import json
import pandas as pd

import config


# ---------------------------------------------------------------------------
# Step 1: Read all 3 Excel sheets
# ---------------------------------------------------------------------------
def load_excel_sheets(excel_path):
    return pd.read_excel(excel_path, sheet_name=None, engine="openpyxl")


# ---------------------------------------------------------------------------
# Step 2: Clean & flag Demand_Inventory
# ---------------------------------------------------------------------------
def clean_demand_inventory(raw_df):
    df = raw_df.copy()

    # Standardize dates, text, and numbers
    df["Date"] = pd.to_datetime(df["Date"])
    for col in ["Product_ID", "Warehouse_ID", "Notes"]:
        df[col] = df[col].fillna("").astype(str).str.strip()

    num_cols = [
        "Customer_Orders",
        "Units_Sold",
        "Opening_Stock",
        "Units_Received",
        "Closing_Stock",
        "Unit_Price_INR",
        "Promotion_Flag",
    ]
    for col in num_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.sort_values(["Product_ID", "Warehouse_ID", "Date"]).reset_index(drop=True)

    # Calendar helpers (weekly pattern & WH-SOUTH weekday receiving rule DOC-008)
    df["Day_Of_Week"] = df["Date"].dt.day_name().str[:3]
    df["Is_Weekend"] = df["Date"].dt.dayofweek >= 5

    # Simple flags
    df["Is_Stockout"] = df["Closing_Stock"] == 0
    df["Is_Censored_Sale"] = df["Customer_Orders"].notna() & (df["Customer_Orders"] > df["Units_Sold"])
    df["Orders_Missing_Flag"] = df["Customer_Orders"].isna()
    df["Received_Missing_Flag"] = df["Units_Received"].isna()
    df["Demand_Surge_Flag"] = df["Notes"].str.contains("demand surge", case=False, na=False)

    # Infer missing Units_Received in a NEW column (DOC-014: leave raw blank)
    # Formula: Closing = Opening + Received - Sold  =>  Received = Closing - Opening + Sold
    inferred_received = df["Closing_Stock"] - df["Opening_Stock"] + df["Units_Sold"]
    df["Units_Received_Inferred"] = inferred_received.where(df["Received_Missing_Flag"])

    # Create Demand_Clean + Demand_Source (DOC-010, DOC-018)
    df["Demand_Clean"] = df["Customer_Orders"]
    df["Demand_Source"] = "confirmed_orders"

    # Case A: Missing orders when NOT stocked out -> fulfilled Units_Sold is exact
    in_stock_missing = df["Orders_Missing_Flag"] & (~df["Is_Stockout"])
    df.loc[in_stock_missing, "Demand_Clean"] = df.loc[in_stock_missing, "Units_Sold"]
    df.loc[in_stock_missing, "Demand_Source"] = "inferred_from_sales_no_stockout"

    # Case B: Missing orders DURING a stockout -> do NOT use Units_Sold; use past 7-day median
    stockout_missing = df["Orders_Missing_Flag"] & df["Is_Stockout"]
    for idx in df.index[stockout_missing]:
        row = df.loc[idx]
        start_date = row["Date"] - pd.Timedelta(days=config.ROLLING_DEMAND_WINDOW_DAYS)
        past_rows = (
            (df["Product_ID"] == row["Product_ID"])
            & (df["Warehouse_ID"] == row["Warehouse_ID"])
            & (df["Date"] >= start_date)
            & (df["Date"] < row["Date"])
            & df["Customer_Orders"].notna()
        )
        df.loc[idx, "Demand_Clean"] = df.loc[past_rows, "Customer_Orders"].median()
        df.loc[idx, "Demand_Source"] = "estimated_7d_median"

    return df


# ---------------------------------------------------------------------------
# Step 3: Clean & flag Supplier_Deliveries
# ---------------------------------------------------------------------------
def clean_supplier_deliveries(raw_df, as_of_date):
    df = raw_df.copy()

    for col in ["Order_Date", "Promised_Date", "Actual_Delivery_Date"]:
        df[col] = pd.to_datetime(df[col], errors="coerce")

    text_cols = ["PO_ID", "Supplier_ID", "Product_ID", "Warehouse_ID", "Delivery_Status", "Supplier_Notice_Ref"]
    for col in text_cols:
        df[col] = df[col].fillna("").astype(str).str.strip()

    for col in ["Ordered_Units", "Delivered_Units", "Unit_Cost_INR"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.sort_values(["Order_Date", "PO_ID"]).reset_index(drop=True)

    # Delivery timing & shortfall columns (pending POs stay blank)
    df["Promised_Lead_Time_Days"] = (df["Promised_Date"] - df["Order_Date"]).dt.days
    df["Actual_Lead_Time_Days"] = (df["Actual_Delivery_Date"] - df["Order_Date"]).dt.days
    df["Delay_Days"] = (df["Actual_Delivery_Date"] - df["Promised_Date"]).dt.days
    df["Is_Late"] = df["Delay_Days"].fillna(0) > 0

    df["Shortfall_Units"] = df["Ordered_Units"] - df["Delivered_Units"]
    df["Is_Short_Delivery"] = df["Delivered_Units"].notna() & (df["Delivered_Units"] < df["Ordered_Units"])

    df["Is_Pending"] = df["Delivery_Status"].isin(["Open", "Unconfirmed"])
    df["Is_Overdue"] = df["Is_Pending"] & (df["Promised_Date"] <= as_of_date)
    df["Has_Supplier_Notice"] = df["Supplier_Notice_Ref"] != ""

    return df


# ---------------------------------------------------------------------------
# Step 4: Clean & tag Operational_Documents (keep Superseded docs for audit)
# ---------------------------------------------------------------------------
def clean_operational_documents(raw_df):
    df = raw_df.copy()
    df["Effective_Date"] = pd.to_datetime(df["Effective_Date"])

    for col in ["Document_ID", "Document_Type", "Title", "Product_or_Supplier", "Status", "Document_Text"]:
        df[col] = df[col].fillna("").astype(str).str.strip()

    df["Is_Active"] = df["Status"].str.lower() == "current"

    # Split tags like "P101 / S201" or "WH-NORTH" into simple filter columns
    products, suppliers, warehouses, all_flags = [], [], [], []
    for text in df["Product_or_Supplier"]:
        prod, sup, wh, is_all = "", "", "", False
        for part in text.split("/"):
            token = part.strip().upper()
            if token == "ALL":
                is_all = True
            elif token.startswith("WH-"):
                wh = token
            elif token.startswith("P") and token[1:].isdigit():
                prod = token
            elif token.startswith("S") and token[1:].isdigit():
                sup = token
        products.append(prod)
        suppliers.append(sup)
        warehouses.append(wh)
        all_flags.append(is_all)

    df["Tagged_Product"] = products
    df["Tagged_Supplier"] = suppliers
    df["Tagged_Warehouse"] = warehouses
    df["Applies_To_All"] = all_flags

    return df


# ---------------------------------------------------------------------------
# Step 5: Compare receipts across both sheets (DOC-014: flag, don't merge)
# ---------------------------------------------------------------------------
def build_receipt_reconciliation(demand_df, supplier_df):
    di_receipts = (
        demand_df[demand_df["Units_Received"].fillna(0) > 0]
        .groupby(["Date", "Product_ID", "Warehouse_ID"], as_index=False)["Units_Received"]
        .sum()
        .rename(columns={"Units_Received": "DI_Units_Received"})
    )

    sd_deliveries = (
        supplier_df[supplier_df["Actual_Delivery_Date"].notna() & (supplier_df["Delivered_Units"].fillna(0) > 0)]
        .groupby(["Actual_Delivery_Date", "Product_ID", "Warehouse_ID"], as_index=False)["Delivered_Units"]
        .sum()
        .rename(columns={"Actual_Delivery_Date": "Date", "Delivered_Units": "SD_Delivered_Units"})
    )

    recon = pd.merge(di_receipts, sd_deliveries, on=["Date", "Product_ID", "Warehouse_ID"], how="outer")
    recon["DI_Units_Received"] = recon["DI_Units_Received"].fillna(0)
    recon["SD_Delivered_Units"] = recon["SD_Delivered_Units"].fillna(0)
    recon["Diff_Units"] = recon["DI_Units_Received"] - recon["SD_Delivered_Units"]

    recon["Match_Status"] = "exact_match"
    recon.loc[(recon["DI_Units_Received"] > 0) & (recon["SD_Delivered_Units"] == 0), "Match_Status"] = "in_demand_only"
    recon.loc[(recon["SD_Delivered_Units"] > 0) & (recon["DI_Units_Received"] == 0), "Match_Status"] = "in_supplier_only"
    both_present = (recon["DI_Units_Received"] > 0) & (recon["SD_Delivered_Units"] > 0)
    recon.loc[both_present & (recon["Diff_Units"].abs() > 1e-6), "Match_Status"] = "qty_mismatch"

    return recon.sort_values(["Date", "Product_ID", "Warehouse_ID"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Step 6: Simple data-quality checks log
# ---------------------------------------------------------------------------
def build_quality_log(demand_df, supplier_df, docs_df, recon_df):
    rows = []

    def record(severity, sheet, issue_type, count, details):
        if count > 0:
            rows.append({
                "Severity": severity,
                "Sheet": sheet,
                "Issue_Type": issue_type,
                "Row_Count": int(count),
                "Details": details,
            })

    # Demand_Inventory checks
    dup_di = demand_df.duplicated(subset=["Date", "Product_ID", "Warehouse_ID"]).sum()
    record("ERROR", "Demand_Inventory", "duplicate_keys", dup_di, "Duplicate (Date, Product_ID, Warehouse_ID) rows.")

    has_recv = demand_df["Units_Received"].notna()
    check_close = (
        demand_df.loc[has_recv, "Opening_Stock"]
        + demand_df.loc[has_recv, "Units_Received"]
        - demand_df.loc[has_recv, "Units_Sold"]
    )
    eq_bad = (check_close - demand_df.loc[has_recv, "Closing_Stock"]).abs().gt(1e-6).sum()
    record("ERROR", "Demand_Inventory", "stock_equation_mismatch", eq_bad, "Opening + Received - Sold != Closing.")

    prev_close = demand_df.groupby(["Product_ID", "Warehouse_ID"])["Closing_Stock"].shift(1)
    cont_bad = (prev_close.notna() & (demand_df["Opening_Stock"] - prev_close).abs().gt(1e-6)).sum()
    record("ERROR", "Demand_Inventory", "opening_vs_prev_closing_mismatch", cont_bad, "Opening != previous Closing.")

    miss_ord = demand_df["Orders_Missing_Flag"].sum()
    miss_ord_so = (demand_df["Orders_Missing_Flag"] & demand_df["Is_Stockout"]).sum()
    record(
        "WARNING",
        "Demand_Inventory",
        "missing_customer_orders",
        miss_ord,
        f"{int(miss_ord - miss_ord_so)} inferred from in-stock sales; {int(miss_ord_so)} estimated via past 7d median.",
    )

    miss_recv = demand_df["Received_Missing_Flag"].sum()
    nonzero_inf = (demand_df["Units_Received_Inferred"].fillna(0) > 0).sum()
    record(
        "WARNING",
        "Demand_Inventory",
        "missing_units_received",
        miss_recv,
        f"Raw left blank (DOC-014). Inferred: {int(miss_recv - nonzero_inf)} zeros, {int(nonzero_inf)} nonzero.",
    )

    untagged_so = (demand_df["Is_Stockout"] & ~demand_df["Notes"].str.contains("stockout", case=False, na=False)).sum()
    record("INFO", "Demand_Inventory", "untagged_stockout_rows", untagged_so, "Closing_Stock == 0 without 'Stockout' note.")

    # Supplier_Deliveries checks
    record("ERROR", "Supplier_Deliveries", "duplicate_po_id", supplier_df.duplicated("PO_ID").sum(), "Duplicate PO_ID.")

    bad_status = (
        ((supplier_df["Delivery_Status"] == "Delivered on time") & (supplier_df["Delay_Days"] > 0)).sum()
        + ((supplier_df["Delivery_Status"] == "Delivered late") & (supplier_df["Delay_Days"] <= 0)).sum()
    )
    record("ERROR", "Supplier_Deliveries", "status_vs_delay_mismatch", bad_status, "Status conflicts with delivery dates.")
    record("WARNING", "Supplier_Deliveries", "overdue_pending_pos", supplier_df["Is_Overdue"].sum(), "Pending POs promised on/before as-of date.")
    record("INFO", "Supplier_Deliveries", "short_deliveries", supplier_df["Is_Short_Delivery"].sum(), "Delivered_Units < Ordered_Units.")

    # Docs & reconciliation
    record("INFO", "Operational_Documents", "superseded_documents", (~docs_df["Is_Active"]).sum(), "Kept for audit; excluded by Is_Active filter.")
    unmatched = (recon_df["Match_Status"] != "exact_match").sum()
    di_sum = int(recon_df["DI_Units_Received"].sum())
    sd_sum = int(recon_df["SD_Delivered_Units"].sum())
    record(
        "WARNING",
        "Cross_Sheet",
        "receipt_reconciliation_gap",
        unmatched,
        f"Demand receipts ({di_sum} units) vs supplier deliveries ({sd_sum} units) do not match 1:1.",
    )

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Run the full pipeline
# ---------------------------------------------------------------------------
def main():
    sheets = load_excel_sheets(config.RAW_EXCEL_PATH)

    demand_df = clean_demand_inventory(sheets["Demand_Inventory"])
    as_of_date = pd.Timestamp(config.AS_OF_DATE) if config.AS_OF_DATE else demand_df["Date"].max()
    supplier_df = clean_supplier_deliveries(sheets["Supplier_Deliveries"], as_of_date)
    docs_df = clean_operational_documents(sheets["Operational_Documents"])
    recon_df = build_receipt_reconciliation(demand_df, supplier_df)
    issues_df = build_quality_log(demand_df, supplier_df, docs_df, recon_df)

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    demand_df.to_csv(config.DEMAND_CSV, index=False, encoding="utf-8")
    supplier_df.to_csv(config.SUPPLIERS_CSV, index=False, encoding="utf-8")
    docs_df.to_csv(config.DOCS_CSV, index=False, encoding="utf-8")
    recon_df.to_csv(config.RECON_CSV, index=False, encoding="utf-8")
    issues_df.to_csv(config.ISSUES_CSV, index=False, encoding="utf-8")

    metadata = {
        "source_file": config.RAW_EXCEL_PATH.name,
        "as_of_date": as_of_date.strftime("%Y-%m-%d"),
        "rows": {
            "demand_inventory_clean": len(demand_df),
            "supplier_deliveries_clean": len(supplier_df),
            "operational_documents_clean": len(docs_df),
            "receipt_reconciliation": len(recon_df),
            "data_quality_issues": len(issues_df),
        },
    }
    config.METADATA_JSON.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    print(f"Done! As-of date: {metadata['as_of_date']}")
    for name, count in metadata["rows"].items():
        print(f"  - {name}: {count} rows")


if __name__ == "__main__":
    main()
