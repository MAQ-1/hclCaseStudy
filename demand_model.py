"""
PART 1: Estimate near-term demand for selected products or locations.

Scope: DEMAND ONLY (no inventory shortage or supplier risk logic here — see risk_model.py).

Method: Weekly Week-of-Month buckets (W1: 1-7, W2: 8-14, W3: 15-21, W4: 22-28, W5: 29-31).
Predicts Avg_Daily_Demand inside each bucket so partial Week 5 stays comparable
to full 7-day weeks, then multiplies by 7 for a full week (or 2-3 days for partial W5).
"""

import calendar
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error

import config

FEATURE_COLS = ["Prev_Week_Avg", "wom_2", "wom_3", "wom_4", "wom_5"]


# ---------------------------------------------------------------------------
# Step 1: Aggregate daily Demand_Clean into (Year_Month, Week_Of_Month) buckets
# ---------------------------------------------------------------------------
def build_weekly_table(demand_df):
    df = demand_df.copy()
    df["Year_Month"] = df["Date"].dt.strftime("%Y-%m")
    df["Week_Of_Month"] = ((df["Date"].dt.day - 1) // 7) + 1

    weekly = (
        df.groupby(["Product_ID", "Warehouse_ID", "Year_Month", "Week_Of_Month"], as_index=False)
        .agg(
            Week_Start=("Date", "min"),
            Week_End=("Date", "max"),
            Days_In_Bucket=("Date", "count"),
            Total_Demand=("Demand_Clean", "sum"),
            Avg_Daily_Demand=("Demand_Clean", "mean"),
            Stockout_Days=("Is_Stockout", "sum"),
            Missing_Order_Days=("Orders_Missing_Flag", "sum"),
        )
        .sort_values(["Product_ID", "Warehouse_ID", "Week_Start"])
        .reset_index(drop=True)
    )

    weekly["Bucket_Label"] = weekly["Year_Month"] + " W" + weekly["Week_Of_Month"].astype(str)
    weekly["Prev_Week_Avg"] = weekly.groupby(["Product_ID", "Warehouse_ID"])["Avg_Daily_Demand"].shift(1)

    # Week 1 is the reference (all zeros); W2-W5 capture difference vs Week 1
    for w in [2, 3, 4, 5]:
        weekly[f"wom_{w}"] = (weekly["Week_Of_Month"] == w).astype(int)

    return weekly


# ---------------------------------------------------------------------------
# Step 2: Validate on the last 2 weeks, then fit Ridge on all weekly rows
# ---------------------------------------------------------------------------
def train_model(weekly_df):
    data = weekly_df.dropna(subset=["Prev_Week_Avg"]).copy()
    unique_starts = sorted(data["Week_Start"].unique())
    test_cutoff = unique_starts[-2]

    train_df = data[data["Week_Start"] < test_cutoff]
    test_df = data[data["Week_Start"] >= test_cutoff]

    # Validation fit (honest time split)
    eval_model = Ridge(alpha=1.0)
    eval_model.fit(train_df[FEATURE_COLS], train_df["Avg_Daily_Demand"])
    preds = eval_model.predict(test_df[FEATURE_COLS])

    daily_mae = float(mean_absolute_error(test_df["Avg_Daily_Demand"], preds))
    baseline_mae = float(mean_absolute_error(test_df["Avg_Daily_Demand"], test_df["Prev_Week_Avg"]))

    metrics = {
        "train_weeks": int(train_df["Week_Start"].nunique()),
        "test_weeks": int(test_df["Week_Start"].nunique()),
        "test_start": pd.Timestamp(test_cutoff).strftime("%Y-%m-%d"),
        "daily_mae": round(daily_mae, 2),
        "weekly_7d_mae": round(daily_mae * 7, 1),
        "baseline_daily_mae": round(baseline_mae, 2),
        "baseline_weekly_7d_mae": round(baseline_mae * 7, 1),
    }

    # Final live fit on all usable weekly rows
    model = Ridge(alpha=1.0)
    model.fit(data[FEATURE_COLS], data["Avg_Daily_Demand"])

    coef_rows = [{"Feature": "Intercept (base)", "Weight": round(float(model.intercept_), 3)}]
    for name, coef in zip(FEATURE_COLS, model.coef_):
        coef_rows.append({"Feature": name, "Weight": round(float(coef), 3)})

    return model, metrics, pd.DataFrame(coef_rows)


# ---------------------------------------------------------------------------
# Step 3: Build upcoming Week-of-Month buckets after as_of_date
# ---------------------------------------------------------------------------
def get_upcoming_buckets(as_of_date, horizon_days=config.PLANNING_HORIZON_DAYS):
    horizon_dates = [as_of_date + pd.Timedelta(days=i) for i in range(1, horizon_days + 1)]
    seen = []
    for d in horizon_dates:
        key = (d.strftime("%Y-%m"), ((d.day - 1) // 7) + 1)
        if key not in seen:
            seen.append(key)

    buckets = []
    for ym, wom in seen:
        year, month = int(ym[:4]), int(ym[5:7])
        last_dom = calendar.monthrange(year, month)[1]
        full_start = (wom - 1) * 7 + 1
        full_end = min(wom * 7, last_dom)
        full_days = full_end - full_start + 1

        bucket_start = max(pd.Timestamp(year, month, full_start), as_of_date + pd.Timedelta(days=1))
        bucket_end = pd.Timestamp(year, month, full_end)
        days_remaining = (bucket_end - bucket_start).days + 1
        days_in_horizon = sum(1 for d in horizon_dates if bucket_start <= d <= bucket_end)

        buckets.append({
            "Bucket_Label": f"{ym} W{wom}",
            "Week_Of_Month": wom,
            "Bucket_Start": bucket_start.strftime("%Y-%m-%d"),
            "Bucket_End": bucket_end.strftime("%Y-%m-%d"),
            "Days_In_Bucket": days_remaining,
            "Days_In_Horizon": days_in_horizon,
            "Bucket_Type": "Full (7d)" if full_days == 7 and days_remaining == 7 else f"Partial ({days_remaining}d)",
        })

    return buckets


def _predict_one_week(model, prev_week_avg, wom):
    row = {"Prev_Week_Avg": float(prev_week_avg)}
    for w in [2, 3, 4, 5]:
        row[f"wom_{w}"] = 1 if wom == w else 0
    return max(0.0, float(model.predict(pd.DataFrame([row])[FEATURE_COLS])[0]))


def _surge_label(ratio):
    if ratio >= config.SURGE_HIGH_RATIO:
        return "High Surge"
    if ratio >= config.SURGE_MODERATE_RATIO:
        return "Moderate Surge"
    return "Normal"


# ---------------------------------------------------------------------------
# Step 4: Forecast demand for one item or all 30 (Product, Warehouse) pairs
# ---------------------------------------------------------------------------
def forecast_item(model, demand_df, weekly_df, product_id, warehouse_id, metrics):
    as_of_date = demand_df["Date"].max()
    hist = weekly_df[
        (weekly_df["Product_ID"] == product_id) & (weekly_df["Warehouse_ID"] == warehouse_id)
    ].sort_values("Week_Start")

    prev_avg = float(hist.iloc[-1]["Avg_Daily_Demand"])

    # Baseline = 4 weeks BEFORE the most recent week (so an active surge doesn't hide itself)
    prior_slice = hist.iloc[-(config.BASELINE_WEEKS + 1):-1]
    baseline_daily = float(prior_slice["Avg_Daily_Demand"].mean())

    upcoming = get_upcoming_buckets(as_of_date, config.PLANNING_HORIZON_DAYS)
    forecast_rows = []
    horizon_total = 0.0

    for b in upcoming:
        pred_daily = _predict_one_week(model, prev_avg, b["Week_Of_Month"])
        bucket_total = pred_daily * b["Days_In_Bucket"]
        horizon_part = pred_daily * b["Days_In_Horizon"]
        horizon_total += horizon_part

        forecast_rows.append({
            "Bucket": b["Bucket_Label"],
            "Dates": f"{b['Bucket_Start']} to {b['Bucket_End']}",
            "Type": b["Bucket_Type"],
            "Days_Counted": b["Days_In_Bucket"],
            "Pred_Avg_Daily": round(pred_daily, 1),
            "Pred_Bucket_Total": round(bucket_total, 0),
            "Days_In_Next_7d": b["Days_In_Horizon"],
            "Next_7d_Contribution": round(horizon_part, 0),
        })
        prev_avg = pred_daily

    next_7d_daily = horizon_total / config.PLANNING_HORIZON_DAYS
    surge_ratio = next_7d_daily / baseline_daily if baseline_daily > 0 else 1.0
    surge_pct = (surge_ratio - 1) * 100

    recent_2w = hist.tail(2)
    recent_stockouts = int(recent_2w["Stockout_Days"].sum())
    recent_missing = int(recent_2w["Missing_Order_Days"].sum())
    confidence = "Medium" if (recent_stockouts > 0 or recent_missing > 0) else "High"

    summary = {
        "Product_ID": product_id,
        "Warehouse_ID": warehouse_id,
        "Baseline_Daily": round(baseline_daily, 1),
        "Forecast_Daily_7d": round(next_7d_daily, 1),
        "Forecast_Total_7d": round(horizon_total, 0),
        "Low_Total_7d": round(max(0.0, horizon_total - metrics["weekly_7d_mae"]), 0),
        "High_Total_7d": round(horizon_total + metrics["weekly_7d_mae"], 0),
        "Surge_Ratio": round(surge_ratio, 2),
        "Surge_Pct": round(surge_pct, 1),
        "Surge_Risk": _surge_label(surge_ratio),
        "Data_Confidence": confidence,
        "Recent_Stockout_Days": recent_stockouts,
        "Recent_Missing_Days": recent_missing,
    }

    return summary, pd.DataFrame(forecast_rows), hist


def forecast_all_items(model, demand_df, weekly_df, metrics):
    rows = []
    pairs = demand_df[["Product_ID", "Warehouse_ID"]].drop_duplicates().sort_values(["Product_ID", "Warehouse_ID"])
    for _, p in pairs.iterrows():
        summary, _, _ = forecast_item(model, demand_df, weekly_df, p["Product_ID"], p["Warehouse_ID"], metrics)
        rows.append(summary)
    return pd.DataFrame(rows).sort_values("Surge_Ratio", ascending=False).reset_index(drop=True)
