"""
Streamlit UI for Part 1: Near-term demand forecast (demand_model.py).

Run: streamlit run app.py
"""

import pandas as pd
import streamlit as st

from data_access import load_data
from demand_model import build_weekly_table, forecast_all_items, forecast_item, train_model


st.set_page_config(page_title="Demand Forecast", layout="wide")


@st.cache_data
def load_everything():
    data = load_data()
    weekly = build_weekly_table(data["demand"])
    model, metrics, coef_table = train_model(weekly)
    all_forecasts = forecast_all_items(model, data["demand"], weekly, metrics)
    return data, weekly, model, metrics, coef_table, all_forecasts


data, weekly, model, metrics, coef_table, all_forecasts = load_everything()
demand_df = data["demand"]
as_of = data["metadata"]["as_of_date"]

# Sidebar filters
st.sidebar.title("Filters")
products = ["ALL"] + sorted(demand_df["Product_ID"].unique().tolist())
warehouses = ["ALL"] + sorted(demand_df["Warehouse_ID"].unique().tolist())

selected_product = st.sidebar.selectbox("Product", products, index=1)
selected_wh = st.sidebar.selectbox("Warehouse", warehouses, index=0)
st.sidebar.markdown(f"**As of:** `{as_of}`")

# Main view
st.title("Demand Forecast")

if selected_product != "ALL" and selected_wh != "ALL":
    summary, fcst_df, hist_df = forecast_item(model, demand_df, weekly, selected_product, selected_wh, metrics)

    st.subheader(f"{selected_product} @ {selected_wh}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Surge Risk", summary["Surge_Risk"], f"{summary['Surge_Pct']:+.1f}%", delta_color="off")
    c2.metric("Next 7d Forecast", f"{summary['Forecast_Total_7d']:.0f}", f"{summary['Low_Total_7d']:.0f}–{summary['High_Total_7d']:.0f}", delta_color="off")
    c3.metric("Baseline / Day", f"{summary['Baseline_Daily']:.1f}")
    c4.metric("Confidence", summary["Data_Confidence"])

    chart_hist = hist_df[["Bucket_Label", "Avg_Daily_Demand"]].rename(columns={"Avg_Daily_Demand": "Historical"})
    chart_fcst = pd.DataFrame({
        "Bucket_Label": fcst_df["Bucket"],
        "Forecast": fcst_df["Pred_Avg_Daily"],
    })
    chart_df = pd.concat([chart_hist, chart_fcst], ignore_index=True).set_index("Bucket_Label")
    st.line_chart(chart_df)

    st.dataframe(fcst_df, width="stretch", hide_index=True)

else:
    filtered_fcst = all_forecasts.copy()
    if selected_product != "ALL":
        filtered_fcst = filtered_fcst[filtered_fcst["Product_ID"] == selected_product]
    if selected_wh != "ALL":
        filtered_fcst = filtered_fcst[filtered_fcst["Warehouse_ID"] == selected_wh]

    heading = f"{selected_product} — All Warehouses" if selected_product != "ALL" else "All Products & Warehouses"
    st.subheader(heading)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("High Surge", int((filtered_fcst["Surge_Risk"] == "High Surge").sum()))
    c2.metric("Moderate Surge", int((filtered_fcst["Surge_Risk"] == "Moderate Surge").sum()))
    c3.metric("7d Forecast Total", f"{filtered_fcst['Forecast_Total_7d'].sum():,.0f}")
    c4.metric("7d MAE", f"{metrics['weekly_7d_mae']}")

    st.dataframe(
        filtered_fcst[[
            "Product_ID", "Warehouse_ID", "Surge_Risk", "Surge_Pct",
            "Baseline_Daily", "Forecast_Daily_7d", "Forecast_Total_7d",
            "Low_Total_7d", "High_Total_7d", "Data_Confidence",
        ]],
        width="stretch",
        hide_index=True,
    )

    if selected_product != "ALL":
        p_hist = weekly[weekly["Product_ID"] == selected_product].groupby("Bucket_Label", sort=False)["Avg_Daily_Demand"].sum()
        st.bar_chart(p_hist)

with st.expander("Model Metrics"):
    m1, m2 = st.columns(2)
    m1.metric("Ridge MAE (7d)", f"{metrics['weekly_7d_mae']}", f"{metrics['daily_mae']} / day", delta_color="off")
    m2.metric("Baseline MAE (7d)", f"{metrics['baseline_weekly_7d_mae']}", f"{metrics['baseline_daily_mae']} / day", delta_color="off")
    st.dataframe(coef_table, width="stretch", hide_index=True)
