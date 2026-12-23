import io
import os
from collections import deque
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from openpyxl.styles import Alignment, Font, PatternFill

st.set_page_config(page_title="Multi-SKU Continuous Review (s, Q) Dashboard", layout="wide")
st.title("Multi-SKU Continuous Review (s, Q) — Demand Summary, Ordering Planner & Impact Dashboard")
st.caption(
    "Upload one file per SKU (Excel or CSV) or a pre-filled Input Sheet. "
    "Edit parameters inline (including SKU-level Backorder Days — how long customers are willing to wait) "
    "or download/re-upload the template (.xlsx or .csv) to compare Historical vs. Simulated inventory."
)

REQUIRED_COLS = {"Date", "Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"}
TIMEFRAME_DAYS = {
    "Daily": 1.0,
    "Weekly": 7.0,
    "Monthly": 30.0,
    "Quarterly": 90.0,
    "Yearly": 365.0,
}


# ---------------------------------------------------------
# Helper Functions (Vectorized)
# ---------------------------------------------------------
def read_uploaded_file(uploaded_file) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        return pd.read_csv(uploaded_file)
    return pd.read_excel(uploaded_file, sheet_name=0)


def extract_sku_metrics(df: pd.DataFrame, sku_name: str) -> tuple[dict, np.ndarray, pd.DataFrame]:
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"]).sort_values("Date")

    for col in ["Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    daily = df.groupby("Date", as_index=False).agg(
        Demand=("Demand/Sales", "sum"),
        Closing_Balance=("Closing Balance", "last"),
    )

    full_idx = pd.date_range(daily["Date"].min(), daily["Date"].max(), freq="D")
    daily = daily.set_index("Date").reindex(full_idx)
    daily.index.name = "Date"
    daily["Demand"] = daily["Demand"].fillna(0.0)
    daily["Closing_Balance"] = daily["Closing_Balance"].ffill().fillna(0.0)
    daily["Is_Stockout"] = daily["Closing_Balance"] <= 0

    in_stock_mask = ~daily["Is_Stockout"]
    in_stock_days = max(int(in_stock_mask.sum()), 1)
    in_stock_series = daily.loc[in_stock_mask, "Demand"].to_numpy(dtype=float)

    total_demand = float(daily["Demand"].sum())
    avg_demand = total_demand / in_stock_days
    std_demand = float(np.std(in_stock_series, ddof=1)) if len(in_stock_series) > 1 else 0.0
    cov = (std_demand / avg_demand) if avg_demand > 0 else 0.0

    hist_avg_inv_qty = float(np.maximum(daily["Closing_Balance"].to_numpy(dtype=float), 0.0).mean())

    row = {
        "SKU Name": sku_name,
        "Average Demand": round(avg_demand, 2),
        "CoV": round(cov, 2),
        "Unit Value": 0.0,
        "Value Contrib %": 0.0,
        "Lead Time": 0,
        "Backorder Days": 0,
        "Order Quantity (Q)": 0,
        "MOQ if any": 0,
        "Ordering Category": "",
        "Service Level": 95.0,
        "Hist Avg Inv (Qty)": round(hist_avg_inv_qty, 0),
        "Hist Fill Rate %": 100.00,
    }
    return row, in_stock_series, daily[["Demand", "Closing_Balance"]].copy()


def block_bootstrap_rop_ss_fillrate(
    daily_demand: np.ndarray,
    effective_lt: int,
    service_level_pct: float,
    order_qty: float = 0.0,
    block_size: int = 7,
    n_sims: int = 10000,
    seed: int = 42,
) -> tuple[int, float, float]:
    """
    Fully vectorized block bootstrap over Effective Lead Time = max(0, Lead Time - Backorder Days).
    """
    if effective_lt <= 0 or daily_demand.size == 0:
        return 0, 0.0, 100.0

    rng = np.random.default_rng(seed)
    n = daily_demand.size
    b = max(1, min(block_size, n))
    n_blocks = int(np.ceil(effective_lt / b))
    max_start = n - b

    starts = rng.integers(0, max_start + 1, size=(n_sims, n_blocks))
    offsets = np.arange(b)
    idx = (starts[:, :, None] + offsets[None, None, :]).reshape(n_sims, -1)[:, :effective_lt]
    sim_lt_totals = daily_demand[idx].sum(axis=1)

    mean_lt_demand = float(sim_lt_totals.mean())
    rop = float(np.percentile(sim_lt_totals, np.clip(service_level_pct, 50.0, 99.9)))
    ss = max(0.0, rop - mean_lt_demand)

    denom = order_qty if order_qty > 0 else max(mean_lt_demand, 1.0)
    expected_shortage = float(np.maximum(0.0, sim_lt_totals - rop).mean())
    bootstrap_fill_rate = (1.0 - (expected_shortage / denom)) * 100.0

    return int(np.ceil(rop)), ss, round(float(np.clip(bootstrap_fill_rate, 0.0, 100.0)), 2)


def style_plotly_fig(fig, y_range=None):
    fig.update_layout(
        plot_bgcolor="#0E1117",
        paper_bgcolor="#0E1117",
        font=dict(color="white"),
        title_font=dict(color="white"),
        legend=dict(
            font=dict(color="white"),
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0,
        ),
        margin=dict(l=20, r=20, t=40, b=20),
    )
    fig.update_xaxes(showline=True, linewidth=1, linecolor="gray", gridcolor="#2b2b2b")
    if y_range is not None:
        fig.update_yaxes(showline=True, linewidth=1, linecolor="gray", gridcolor="#2b2b2b", range=y_range)
    else:
        fig.update_yaxes(showline=True, linewidth=1, linecolor="gray", gridcolor="#2b2b2b", rangemode="tozero")
    return fig


def run_continuous_simulation(
    daily_df: pd.DataFrame,
    lead_time: int,
    rop: int,
    order_qty: float,
    moq: float = 0.0,
    backorder_days: int = 0,
) -> pd.DataFrame:
    """
    Continuous review (s, Q) simulation with customer waiting tolerance (Backorder Days).
    - Unmet demand is queued as a backorder (day_placed, qty).
    - Replenishment clears oldest backorders first (FIFO).
    - Any backorder older than `backorder_days` expires as a Lost Sale.
    """
    sim_df = daily_df.copy().reset_index(drop=False)
    sim_demand = sim_df["Demand"].to_numpy(dtype=float)
    num_days = sim_demand.size

    eff_q = float(max(moq, order_qty))
    phys_balances = np.empty(num_days, dtype=float)
    backorder_balances = np.empty(num_days, dtype=float)
    daily_lost_sales = np.empty(num_days, dtype=float)
    new_orders = np.zeros(num_days, dtype=float)
    arrivals = np.zeros(num_days, dtype=float)

    inventory = float(rop + eff_q) if (rop > 0 or eff_q > 0) else 0.0
    pipeline_qty = 0.0
    bo_queue: deque[list] = deque()  # each entry: [day_created, qty]
    total_bo_qty = 0.0

    for day in range(num_days):
        # 1. Expire backorders whose customer wait tolerance has been exceeded
        lost_today = 0.0
        if backorder_days > 0:
            while bo_queue and (day - bo_queue[0][0]) > backorder_days:
                _, expired_qty = bo_queue.popleft()
                total_bo_qty -= expired_qty
                lost_today += expired_qty

        # 2. Receive scheduled replenishment and clear oldest backorders first
        if arrivals[day] > 0.0:
            received = arrivals[day]
            pipeline_qty -= received
            while bo_queue and received > 0.0:
                if bo_queue[0][1] <= received:
                    cleared = bo_queue[0][1]
                    received -= cleared
                    total_bo_qty -= cleared
                    bo_queue.popleft()
                else:
                    bo_queue[0][1] -= received
                    total_bo_qty -= received
                    received = 0.0
            inventory += received

        # 3. Fulfill today's demand; shortfall becomes backorder (if wait > 0) or immediate lost sale
        demand_today = sim_demand[day]
        if inventory >= demand_today:
            inventory -= demand_today
        else:
            short_today = demand_today - inventory
            inventory = 0.0
            if backorder_days > 0:
                bo_queue.append([day, short_today])
                total_bo_qty += short_today
            else:
                lost_today += short_today

        # 4. Continuous Review check: IP = On-Hand + On-Order - Active Backorders
        inv_position = inventory + pipeline_qty - total_bo_qty

        if eff_q > 0 and inv_position <= rop:
            n_batches = 1
            if inv_position + eff_q <= rop:
                n_batches = int(np.ceil((rop - inv_position) / eff_q)) + 1
            order_today = n_batches * eff_q
            new_orders[day] = order_today
            pipeline_qty += order_today
            arrival_day = day + lead_time
            if arrival_day < num_days:
                arrivals[arrival_day] += order_today

        phys_balances[day] = inventory
        backorder_balances[day] = total_bo_qty
        daily_lost_sales[day] = lost_today

    sim_df["Physical Inventory"] = phys_balances
    sim_df["Backorders"] = backorder_balances
    sim_df["Daily Lost Sales"] = daily_lost_sales
    sim_df["New Order"] = new_orders
    return sim_df


def compute_cr_policy_table(
    df_inputs: pd.DataFrame,
    daily_map: dict,
    daily_df_map: dict,
    block_size: int,
) -> pd.DataFrame:
    """Computes Effective Lead Time, ROP, Safety Stock, Fill Rates, and vectorized savings."""
    out = df_inputs.copy()
    n_rows = len(out)

    add_arr = pd.to_numeric(out["Average Demand"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    lt_arr = pd.to_numeric(out["Lead Time"], errors="coerce").fillna(0).to_numpy(dtype=int)
    bo_days_arr = pd.to_numeric(out["Backorder Days"], errors="coerce").fillna(0).to_numpy(dtype=int)
    q_arr = pd.to_numeric(out["Order Quantity (Q)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    moq_arr = pd.to_numeric(out["MOQ if any"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    sl_arr = pd.to_numeric(out["Service Level"], errors="coerce").fillna(95.0).to_numpy(dtype=float)
    unit_val_arr = pd.to_numeric(out["Unit Value"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    hist_inv_arr = pd.to_numeric(out["Hist Avg Inv (Qty)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)

    eff_lt_arr = np.maximum(0, lt_arr - bo_days_arr)
    eff_q_arr = np.maximum(moq_arr, q_arr)
    rops = np.zeros(n_rows, dtype=int)
    safety_stocks = np.zeros(n_rows, dtype=float)
    sim_avg_inv_qty = np.zeros(n_rows, dtype=float)
    bootstrap_fr = np.zeros(n_rows, dtype=float)
    realized_fr = np.zeros(n_rows, dtype=float)
    avg_bo_qty = np.zeros(n_rows, dtype=float)

    skus = out["SKU Name"].tolist()
    for i, sku in enumerate(skus):
        lt, eff_lt, bo_d = int(lt_arr[i]), int(eff_lt_arr[i]), int(bo_days_arr[i])
        eff_q, moq, sl = float(eff_q_arr[i]), float(moq_arr[i]), float(sl_arr[i])

        if lt > 0 and sku in daily_map:
            rop, ss, b_fr = block_bootstrap_rop_ss_fillrate(
                daily_demand=daily_map[sku],
                effective_lt=eff_lt,
                service_level_pct=sl,
                order_qty=eff_q,
                block_size=int(block_size),
                n_sims=10000,
                seed=42,
            )
            rops[i] = rop
            safety_stocks[i] = np.round(ss, 0)
            sim_avg_inv_qty[i] = np.round(ss + 0.5 * eff_q, 0)
            bootstrap_fr[i] = b_fr

        if lt > 0 and eff_q > 0 and sku in daily_df_map:
            replay_df = run_continuous_simulation(
                daily_df=daily_df_map[sku],
                lead_time=lt,
                rop=int(rops[i]),
                order_qty=float(q_arr[i]),
                moq=moq,
                backorder_days=bo_d,
            )
            tot_dem = float(replay_df["Demand"].sum())
            tot_lost = float(replay_df["Daily Lost Sales"].sum())
            realized_fr[i] = round(((tot_dem - tot_lost) / tot_dem * 100.0), 2) if tot_dem > 0 else 100.0
            avg_bo_qty[i] = round(float(replay_df["Backorders"].mean()), 1)

    has_value = unit_val_arr > 0
    inv_saving_qty = np.round(hist_inv_arr - sim_avg_inv_qty, 0)

    out["Backorder Days"] = bo_days_arr
    out["Effective LT (Days)"] = eff_lt_arr
    out["Effective Order Qty (Q)"] = np.ceil(eff_q_arr).astype(int)
    out["Days of Supply per Order"] = np.where(
        add_arr > 0,
        np.round(eff_q_arr / np.where(add_arr > 0, add_arr, 1.0), 1),
        0.0,
    )
    out["ROP (s)"] = rops
    out["Safety Stock"] = safety_stocks
    out["Avg Backorders (Sim)"] = avg_bo_qty
    out["Realized Fill Rate %"] = realized_fr
    out["Expected Fill Rate % (Bootstrap)"] = bootstrap_fr
    out["Sim Avg Inv (Qty)"] = sim_avg_inv_qty
    out["Inv Saving (Qty)"] = inv_saving_qty
    out["Hist Avg Inv (Value)"] = np.where(has_value, np.round(hist_inv_arr * unit_val_arr, 0), np.nan)
    out["Sim Avg Inv (Value)"] = np.where(has_value, np.round(sim_avg_inv_qty * unit_val_arr, 0), np.nan)
    out["Inv Saving (Value)"] = np.where(has_value, np.round(inv_saving_qty * unit_val_arr, 0), np.nan)
    out["Ordering Category"] = (
        out["Ordering Category"].fillna("").astype(str).str.strip().replace("", "Unassigned")
    )
    return out


def to_excel_bytes(df: pd.DataFrame, sheet_name: str = "SKU_Data", editable_cols: set | None = None) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        ws = writer.sheets[sheet_name]
        bold_font = Font(bold=True)
        input_fill = PatternFill(start_color="FFF4CC", end_color="FFF4CC", fill_type="solid")
        calc_fill = PatternFill(start_color="E8F1F8", end_color="E8F1F8", fill_type="solid")

        for col_idx, col_name in enumerate(df.columns, start=1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = bold_font
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
            cell.fill = input_fill if (editable_cols and col_name in editable_cols) else calc_fill
            ws.column_dimensions[cell.column_letter].width = max(15, len(col_name) + 3)

        ws.freeze_panes = "B2"
    return buf.getvalue()


def style_savings(val):
    if pd.isna(val) or val == 0:
        return ""
    if val > 0:
        return "background-color: #d4edda; color: #155724; font-weight: 600;"
    return "background-color: #f8d7da; color: #721c24; font-weight: 600;"


TABLE_FORMATS = {
    "Average Demand": "{:,.2f}",
    "CoV": "{:.2f}",
    "Unit Value": "{:,.2f}",
    "Value Contrib %": "{:.2f}%",
    "Lead Time": "{:.0f}",
    "Backorder Days": "{:.0f}",
    "Effective LT (Days)": "{:.0f}",
    "Order Quantity (Q)": "{:,.0f}",
    "MOQ if any": "{:,.0f}",
    "Avg Backorders (Sim)": "{:,.1f}",
    "Effective Order Qty (Q)": "{:,.0f}",
    "Days of Supply per Order": "{:.1f}",
    "Service Level": "{:.1f}%",
    "ROP (s)": "{:,.0f}",
    "Safety Stock": "{:,.0f}",
    "Hist Fill Rate %": "{:.2f}%",
    "Realized Fill Rate %": "{:.2f}%",
    "Expected Fill Rate % (Bootstrap)": "{:.2f}%",
    "Hist Avg Inv (Qty)": "{:,.0f}",
    "Sim Avg Inv (Qty)": "{:,.0f}",
    "Inv Saving (Qty)": "{:,.0f}",
    "Hist Avg Inv (Value)": "{:,.0f}",
    "Sim Avg Inv (Value)": "{:,.0f}",
    "Inv Saving (Value)": "{:,.0f}",
    "Forecasted Demand": "{:,.2f}",
    "Scale Factor": "{:.2f}x",
}

EDITABLE_COLS = [
    "Unit Value",
    "Value Contrib %",
    "Lead Time",
    "Backorder Days",
    "Order Quantity (Q)",
    "MOQ if any",
    "Ordering Category",
    "Service Level",
]

TEMPLATE_COLS = [
    "SKU Name",
    "Average Demand",
    "CoV",
    "Unit Value",
    "Value Contrib %",
    "Lead Time",
    "Backorder Days",
    "Order Quantity (Q)",
    "MOQ if any",
    "Ordering Category",
    "Service Level",
    "Hist Avg Inv (Qty)",
    "Hist Fill Rate %",
]

FINAL_COLS = [
    "SKU Name",
    "Average Demand",
    "CoV",
    "Unit Value",
    "Value Contrib %",
    "Lead Time",
    "Backorder Days",
    "Effective LT (Days)",
    "Order Quantity (Q)",
    "MOQ if any",
    "Effective Order Qty (Q)",
    "Days of Supply per Order",
    "Ordering Category",
    "Service Level",
    "ROP (s)",
    "Safety Stock",
    "Avg Backorders (Sim)",
    "Hist Fill Rate %",
    "Realized Fill Rate %",
    "Expected Fill Rate % (Bootstrap)",
    "Hist Avg Inv (Qty)",
    "Sim Avg Inv (Qty)",
    "Inv Saving (Qty)",
    "Hist Avg Inv (Value)",
    "Sim Avg Inv (Value)",
    "Inv Saving (Value)",
]

if "cr_daily_map" not in st.session_state:
    st.session_state["cr_daily_map"] = {}
if "cr_daily_df_map" not in st.session_state:
    st.session_state["cr_daily_df_map"] = {}


# ---------------------------------------------------------
# SECTION 1: Upload SKU Files or Input Sheet & Set Parameters
# ---------------------------------------------------------
final_df = None

with st.expander("1. Upload SKU Files or Input Sheet & Set Parameters (Continuous Review)", expanded=True):
    upload_type = st.radio(
        "What would you like to upload?",
        [
            "Raw SKU files (one file per SKU)",
            "Pre-filled Input Sheet (.xlsx or .csv — same format as downloaded template)",
        ],
        horizontal=True,
        key="cr_sec1_upload_type",
    )

    c1, c2 = st.columns([3, 1])
    with c2:
        block_size = st.number_input(
            "Block Size (Days)",
            min_value=1, max_value=30, value=7, step=1,
            help="Contiguous block size for Block Bootstrapping (10,000 sims, seed=42).",
            key="cr_block_size",
        )

    base_df = None
    daily_map = {}
    daily_df_map = {}

    if upload_type == "Raw SKU files (one file per SKU)":
        with c1:
            uploaded_files = st.file_uploader(
                "Upload one or more raw SKU files (.xlsx or .csv) — file name = SKU Name",
                type=["xlsx", "csv"],
                accept_multiple_files=True,
                key="cr_sec1_raw_files",
            )
        if uploaded_files:
            rows = []
            skipped = []
            for f in uploaded_files:
                sku_name = os.path.splitext(f.name)[0].strip()
                try:
                    df_raw = read_uploaded_file(f)
                except Exception as exc:
                    skipped.append(f"{f.name} (read error: {exc})")
                    continue

                if REQUIRED_COLS.issubset(set(df_raw.columns)):
                    metrics, series, daily_full = extract_sku_metrics(df_raw, sku_name)
                    rows.append(metrics)
                    daily_map[sku_name] = series
                    daily_df_map[sku_name] = daily_full
                else:
                    skipped.append(f"{f.name} (missing required columns)")

            if skipped:
                st.warning(f"Skipped files: {', '.join(skipped)}")
            if rows:
                base_df = pd.DataFrame(rows)
                st.session_state["cr_daily_map"] = daily_map
                st.session_state["cr_daily_df_map"] = daily_df_map
    else:
        with c1:
            input_sheet_file = st.file_uploader(
                "Upload downloaded `SKU_CR_Input_Template.xlsx` / `SKU_CR_Input_Table_Edited.xlsx` (or `.csv`)",
                type=["xlsx", "csv"],
                key="cr_sec1_input_sheet_direct",
            )
        if input_sheet_file:
            try:
                sheet_df = read_uploaded_file(input_sheet_file)
                sheet_df.columns = sheet_df.columns.str.strip()
                if "SKU Name" not in sheet_df.columns:
                    st.error("Uploaded Input Sheet must contain a 'SKU Name' column.")
                else:
                    for col in TEMPLATE_COLS:
                        if col not in sheet_df.columns:
                            sheet_df[col] = 0.0 if col not in ("SKU Name", "Ordering Category") else ""
                    base_df = sheet_df[TEMPLATE_COLS].copy()
                    daily_map = st.session_state.get("cr_daily_map", {})
                    daily_df_map = st.session_state.get("cr_daily_df_map", {})
                    st.success(f"Loaded {len(base_df)} SKUs from input sheet!")
            except Exception as exc:
                st.error(f"Could not read input sheet: {exc}")

    if base_df is not None and not base_df.empty:
        st.download_button(
            label="📥 Download Input Template (.xlsx) to Fill in Excel",
            data=to_excel_bytes(base_df[TEMPLATE_COLS], sheet_name="SKU_CR_Inputs", editable_cols=set(EDITABLE_COLS)),
            file_name="SKU_CR_Input_Template.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="cr_download_blank_template",
        )

        input_mode = st.radio(
            "Choose how to update input columns:",
            ["Edit directly in table below", "Re-upload completed template (.xlsx or .csv)"],
            horizontal=True,
            key="cr_input_mode",
        )

        if input_mode == "Re-upload completed template (.xlsx or .csv)":
            filled_tpl = st.file_uploader(
                "Upload completed `SKU_CR_Input_Template.xlsx` or `.csv`",
                type=["xlsx", "csv"],
                key="cr_filled_template",
            )
            if filled_tpl:
                uploaded_inputs = read_uploaded_file(filled_tpl)
                uploaded_inputs.columns = uploaded_inputs.columns.str.strip()
                if "SKU Name" in uploaded_inputs.columns:
                    merge_cols = ["SKU Name"] + [c for c in EDITABLE_COLS if c in uploaded_inputs.columns]
                    working_df = base_df.drop(
                        columns=[c for c in EDITABLE_COLS if c in uploaded_inputs.columns]
                    ).merge(uploaded_inputs[merge_cols], on="SKU Name", how="left")
                    st.success("Template loaded! You can make further edits directly in the table below.")
                else:
                    st.error("Uploaded file must contain a 'SKU Name' column.")
                    working_df = base_df.copy()
            else:
                working_df = base_df.copy()
        else:
            working_df = base_df.copy()

        working_df["Ordering Category"] = (
            working_df["Ordering Category"].fillna("").astype(str).replace("nan", "").str.strip()
        )
        for col in ["Unit Value", "Value Contrib %", "Service Level"]:
            working_df[col] = pd.to_numeric(working_df[col], errors="coerce").fillna(0.0).astype(float)
        for col in ["Lead Time", "Backorder Days", "Order Quantity (Q)", "MOQ if any"]:
            working_df[col] = pd.to_numeric(working_df[col], errors="coerce").fillna(0).astype(int)

        st.subheader("Edit Input Columns (First Column Frozen)")
        edited_df = st.data_editor(
            working_df[TEMPLATE_COLS],
            use_container_width=True,
            hide_index=True,
            disabled=["SKU Name", "Average Demand", "CoV", "Hist Avg Inv (Qty)", "Hist Fill Rate %"],
            column_config={
                "SKU Name": st.column_config.TextColumn("SKU Name", pinned=True),
                "Average Demand": st.column_config.NumberColumn("Average Demand", format="%.2f"),
                "CoV": st.column_config.NumberColumn("CoV", format="%.2f"),
                "Unit Value": st.column_config.NumberColumn("Unit Value", min_value=0.0, format="%.2f"),
                "Value Contrib %": st.column_config.NumberColumn(
                    "Value Contrib (%)", min_value=0.0, max_value=100.0, format="%.2f%%"
                ),
                "Lead Time": st.column_config.NumberColumn("Lead Time (Days)", min_value=0, step=1),
                "Backorder Days": st.column_config.NumberColumn(
                    "Backorder Days",
                    min_value=0,
                    step=1,
                    help="How many days customers are willing to wait for an out-of-stock SKU. Effective LT = max(0, LT − Backorder Days).",
                ),
                "Order Quantity (Q)": st.column_config.NumberColumn("Order Quantity (Q)", min_value=0, step=1),
                "MOQ if any": st.column_config.NumberColumn("MOQ if any", min_value=0, step=1),
                "Ordering Category": st.column_config.TextColumn("Ordering Category"),
                "Service Level": st.column_config.NumberColumn(
                    "Service Level (%)", min_value=50.0, max_value=99.9, step=0.5, format="%.1f%%"
                ),
                "Hist Fill Rate %": st.column_config.NumberColumn("Hist Fill Rate (%)", format="%.2f%%"),
            },
            key="cr_input_editor",
        )

        st.download_button(
            label="📥 Download Edited Input Table (.xlsx)",
            data=to_excel_bytes(
                edited_df[TEMPLATE_COLS],
                sheet_name="SKU_CR_Inputs",
                editable_cols=set(EDITABLE_COLS),
            ),
            file_name="SKU_CR_Input_Table_Edited.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="cr_download_edited_input_table",
        )

        final_df = compute_cr_policy_table(edited_df, daily_map, daily_df_map, int(block_size))

        st.subheader("Final SKU Summary Table — Continuous Review (Green = Saving, Red = Increase)")
        styled_final = (
            final_df[FINAL_COLS]
            .style.map(style_savings, subset=["Inv Saving (Qty)", "Inv Saving (Value)"])
            .format(TABLE_FORMATS, na_rep="—")
        )
        st.dataframe(
            styled_final,
            use_container_width=True,
            hide_index=True,
            column_config={"SKU Name": st.column_config.TextColumn("SKU Name", pinned=True)},
        )

        st.download_button(
            label="📥 Download Full Results Table (.xlsx)",
            data=to_excel_bytes(final_df[FINAL_COLS], sheet_name="Full_CR_Results"),
            file_name="SKU_CR_ROPs_Full.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="cr_download_full_results",
        )
    else:
        st.info("Upload raw SKU files or a pre-filled Input Sheet above to get started.")


# ---------------------------------------------------------
# SECTIONS 2–7 (All Collapsible)
# ---------------------------------------------------------
if final_df is not None and not final_df.empty:
    # SECTION 2: Filter by Ordering Category
    with st.expander("2. Filter SKUs by Ordering Category", expanded=True):
        categories = sorted(final_df["Ordering Category"].unique().tolist())
        selected_cats = st.multiselect(
            "Select Ordering Category (blank entries are shown as 'Unassigned'):",
            options=categories,
            default=categories,
            key="cr_sec2_cats",
        )

        filtered_df = final_df[final_df["Ordering Category"].isin(selected_cats)].reset_index(drop=True)

        c_a, c_b, c_c, c_d = st.columns(4)
        c_a.metric("SKUs in Selection", len(filtered_df))
        c_b.metric("Avg Effective LT (Days)", f"{filtered_df['Effective LT (Days)'].mean():.1f}")
        c_c.metric("Total Inv Saving (Qty)", f"{filtered_df['Inv Saving (Qty)'].sum():,.0f}")
        if filtered_df["Inv Saving (Value)"].notna().any():
            c_d.metric("Total Inv Saving (Value)", f"{filtered_df['Inv Saving (Value)'].sum():,.0f}")
        else:
            c_d.metric("Total Inv Saving (Value)", "Enter Unit Value")

        styled_filtered = (
            filtered_df[FINAL_COLS]
            .style.map(style_savings, subset=["Inv Saving (Qty)", "Inv Saving (Value)"])
            .format(TABLE_FORMATS, na_rep="—")
        )
        st.dataframe(
            styled_filtered,
            use_container_width=True,
            hide_index=True,
            column_config={"SKU Name": st.column_config.TextColumn("SKU Name", pinned=True)},
        )

        st.download_button(
            label="📥 Download Filtered Category Table (.xlsx)",
            data=to_excel_bytes(filtered_df[FINAL_COLS], sheet_name="Filtered_CR_SKUs"),
            file_name="SKU_CR_ROPs_Filtered.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="cr_download_filtered_results",
        )

    # SECTION 3: Visual Impact Dashboard (Historical Demand Replay)
    with st.expander("3. Visual Impact Dashboard (Historical Demand Replay)", expanded=True):
        all_skus = final_df["SKU Name"].tolist()
        selected_skus = st.multiselect(
            "Choose one or more SKUs to compare:",
            options=all_skus,
            default=all_skus[: min(10, len(all_skus))],
            key="cr_sec3_skus",
        )

        dash_df = final_df[final_df["SKU Name"].isin(selected_skus)].reset_index(drop=True)

        if not dash_df.empty:
            total_hist_qty = dash_df["Hist Avg Inv (Qty)"].sum()
            total_sim_qty = dash_df["Sim Avg Inv (Qty)"].sum()
            total_save_qty = dash_df["Inv Saving (Qty)"].sum()
            save_qty_pct = (total_save_qty / total_hist_qty * 100.0) if total_hist_qty > 0 else 0.0

            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("SKUs Selected", f"{len(dash_df)}")
            k2.metric("Hist Avg Inv (Qty)", f"{total_hist_qty:,.0f}")
            k3.metric("Sim Avg Inv (Qty)", f"{total_sim_qty:,.0f}")
            k4.metric("Inv Saving (Qty)", f"{total_save_qty:,.0f}", delta=f"{save_qty_pct:.2f}% saved", delta_color="normal")
            k5.metric("Avg Realized Fill Rate (Replay)", f"{dash_df['Realized Fill Rate %'].mean():.2f}%")

            inv_saving_pct = np.where(
                dash_df["Hist Avg Inv (Qty)"] > 0,
                np.round(dash_df["Inv Saving (Qty)"] / dash_df["Hist Avg Inv (Qty)"] * 100.0, 1),
                0.0,
            )

            fig_inv = go.Figure()
            fig_inv.add_trace(go.Bar(
                x=dash_df["SKU Name"], y=dash_df["Hist Avg Inv (Qty)"], name="Hist Avg Inv (Qty)",
                marker_color="#7CC4FA", text=[f"{v:,.0f}" for v in dash_df["Hist Avg Inv (Qty)"]], textposition="outside", yaxis="y1",
            ))
            fig_inv.add_trace(go.Bar(
                x=dash_df["SKU Name"], y=dash_df["Sim Avg Inv (Qty)"], name="Sim Avg Inv (Qty)",
                marker_color="#0068C9", text=[f"{v:,.0f}" for v in dash_df["Sim Avg Inv (Qty)"]], textposition="outside", yaxis="y1",
            ))
            fig_inv.add_trace(go.Scatter(
                x=dash_df["SKU Name"], y=inv_saving_pct, name="Saving % (Hist − Sim)", mode="lines+markers+text",
                line=dict(color="#00CC96", width=2.5),
                marker=dict(size=9, color=["#00CC96" if v >= 0 else "#EF553B" for v in inv_saving_pct]),
                text=[f"{v:+.1f}%" for v in inv_saving_pct], textposition="top center", yaxis="y2",
            ))
            fig_inv = style_plotly_fig(fig_inv)
            fig_inv.update_layout(
                barmode="group",
                yaxis=dict(title="Avg Inventory (Units)", showline=True, linewidth=1, linecolor="gray", gridcolor="#2b2b2b", rangemode="tozero"),
                yaxis2=dict(title="Saving (%)", overlaying="y", side="right", showgrid=False, zeroline=True, zerolinecolor="#555555", ticksuffix="%"),
            )
            st.plotly_chart(fig_inv, use_container_width=True, key="cr_sec3_inv_qty_chart")
        else:
            st.info("Select at least one SKU to display the dashboard.")

    # SECTION 4: Simulated Fill Rate (Block Bootstrap Monte Carlo)
    with st.expander("4. Simulated Fill Rate (10,000-Sim Block Bootstrap Monte Carlo)", expanded=True):
        st.caption(
            f"Uses **10,000 resampled Effective Lead Time windows** (`max(0, Lead Time − Backorder Days)`) built from "
            f"contiguous **{int(block_size)}-day blocks** of your in-stock daily demand (seed=42)."
        )

        mc_cols = [
            "SKU Name", "Service Level", "Lead Time", "Backorder Days", "Effective LT (Days)",
            "Effective Order Qty (Q)", "ROP (s)", "Safety Stock",
            "Realized Fill Rate %", "Expected Fill Rate % (Bootstrap)",
        ]
        st.dataframe(
            final_df[mc_cols].style.format(TABLE_FORMATS, na_rep="—"),
            use_container_width=True,
            hide_index=True,
            column_config={"SKU Name": st.column_config.TextColumn("SKU Name", pinned=True)},
        )

    # SECTION 5: Physical Inventory vs Historical (Day-by-Day Continuous Review Replay)
    with st.expander("5. Physical Inventory & Backorders (Day-by-Day Replay)", expanded=True):
        sim_sku_options = final_df["SKU Name"].tolist()
        if sim_sku_options:
            selected_sim_sku = st.selectbox(
                "Select an SKU to view day-by-day Physical Inventory & Backorders simulation:",
                options=sim_sku_options,
                key="cr_sec5_selected_sku",
            )

            sku_row = final_df[final_df["SKU Name"] == selected_sim_sku].iloc[0]
            sku_lt = int(pd.to_numeric(sku_row["Lead Time"], errors="coerce") or 0)
            sku_bo_d = int(pd.to_numeric(sku_row["Backorder Days"], errors="coerce") or 0)
            sku_eff_lt = max(0, sku_lt - sku_bo_d)
            sku_rop = int(pd.to_numeric(sku_row["ROP (s)"], errors="coerce") or 0)
            sku_q = float(pd.to_numeric(sku_row["Order Quantity (Q)"], errors="coerce") or 0.0)
            sku_moq = float(pd.to_numeric(sku_row["MOQ if any"], errors="coerce") or 0.0)
            eff_q = max(sku_q, sku_moq)

            daily_df_map = st.session_state.get("cr_daily_df_map", {})
            if selected_sim_sku in daily_df_map and sku_lt > 0 and eff_q > 0:
                sim_plot_df = run_continuous_simulation(
                    daily_df=daily_df_map[selected_sim_sku],
                    lead_time=sku_lt,
                    rop=sku_rop,
                    order_qty=sku_q,
                    moq=sku_moq,
                    backorder_days=sku_bo_d,
                )

                fig_phys = go.Figure()
                fig_phys.add_trace(go.Scatter(
                    x=sim_plot_df["Date"], y=sim_plot_df["Closing_Balance"], mode="lines",
                    name="Historical Balance", line=dict(color="gray", width=2, dash="dash"),
                ))
                fig_phys.add_trace(go.Scatter(
                    x=sim_plot_df["Date"], y=sim_plot_df["Physical Inventory"], mode="lines",
                    name="Simulated Physical Inventory", line=dict(color="skyblue", width=2),
                ))
                if sku_bo_d > 0:
                    fig_phys.add_trace(go.Scatter(
                        x=sim_plot_df["Date"], y=-sim_plot_df["Backorders"], mode="lines",
                        name="Active Backorders (Negative)", line=dict(color="#FFA15A", width=1.8),
                    ))

                reorders = sim_plot_df[sim_plot_df["New Order"] > 0]
                fig_phys.add_trace(go.Scatter(
                    x=reorders["Date"], y=reorders["Physical Inventory"], mode="markers",
                    name="Reorder Trigger (IP ≤ ROP)", marker=dict(color="green", symbol="triangle-up", size=10),
                ))

                lost_days = sim_plot_df[sim_plot_df["Daily Lost Sales"] > 0]
                fig_phys.add_trace(go.Scatter(
                    x=lost_days["Date"], y=lost_days["Physical Inventory"], mode="markers",
                    name="Lost Sale (Wait Exceeded)", marker=dict(color="red", symbol="triangle-up", size=10),
                ))

                fig_phys.add_hline(y=sku_rop, line_dash="dash", line_color="#FFA15A", annotation_text="ROP (s)", annotation_font_color="white")
                st.plotly_chart(style_plotly_fig(fig_phys), use_container_width=True, key="cr_sec5_phys_inv_chart")
                st.caption(
                    f"**SKU:** {selected_sim_sku} | **LT:** {sku_lt}d | **Backorder Days:** {sku_bo_d}d | "
                    f"**Effective LT:** {sku_eff_lt}d | **ROP (s):** {sku_rop:,} | "
                    f"**Effective Q:** {eff_q:,.0f} | **Realized Fill Rate:** {sku_row['Realized Fill Rate %']:.2f}%"
                )
            else:
                st.info(f"Enter a positive **Lead Time** and **Order Quantity (Q)** (or MOQ) for **{selected_sim_sku}** in Section 1.")

    # SECTION 6: Combined Ordering Simulation by Category
    with st.expander("6. Combined Ordering Simulation by Category", expanded=True):
        cat_options = sorted(final_df["Ordering Category"].unique().tolist())
        selected_cat_sim = st.selectbox(
            "Select an Ordering Category to simulate combined orders:",
            options=cat_options,
            key="cr_sec6_selected_category",
        )

        cat_df = final_df[final_df["Ordering Category"] == selected_cat_sim].reset_index(drop=True)
        daily_df_map = st.session_state.get("cr_daily_df_map", {})

        valid_cat_skus = [
            r for _, r in cat_df.iterrows()
            if r["SKU Name"] in daily_df_map
            and int(pd.to_numeric(r["Lead Time"], errors="coerce") or 0) > 0
            and int(pd.to_numeric(r["Effective Order Qty (Q)"], errors="coerce") or 0) > 0
        ]

        if valid_cat_skus:
            sim_results = {}
            all_dates = None
            for r in valid_cat_skus:
                sku = r["SKU Name"]
                s_df = run_continuous_simulation(
                    daily_df=daily_df_map[sku],
                    lead_time=int(pd.to_numeric(r["Lead Time"], errors="coerce") or 0),
                    rop=int(pd.to_numeric(r["ROP (s)"], errors="coerce") or 0),
                    order_qty=float(pd.to_numeric(r["Order Quantity (Q)"], errors="coerce") or 0.0),
                    moq=float(pd.to_numeric(r["MOQ if any"], errors="coerce") or 0.0),
                    backorder_days=int(pd.to_numeric(r["Backorder Days"], errors="coerce") or 0),
                ).set_index("Date")
                sim_results[sku] = (s_df, float(pd.to_numeric(r["Unit Value"], errors="coerce") or 0.0))
                all_dates = s_df.index if all_dates is None else all_dates.union(s_df.index)

            all_dates = all_dates.sort_values()
            total_inv_qty = pd.Series(0.0, index=all_dates)
            total_bo_qty = pd.Series(0.0, index=all_dates)
            orders_list = []

            for sku, (s_df, _) in sim_results.items():
                aligned = s_df.reindex(all_dates).fillna(0.0)
                total_inv_qty += aligned["Physical Inventory"]
                total_bo_qty += aligned["Backorders"]
                ord_rows = aligned[aligned["New Order"] > 0][["New Order"]].copy()
                if not ord_rows.empty:
                    ord_rows["Date"] = ord_rows.index.strftime("%Y-%m-%d")
                    ord_rows["SKU Name"] = sku
                    orders_list.append(ord_rows.reset_index(drop=True))

            k_c1, k_c2, k_c3, k_c4 = st.columns(4)
            k_c1.metric("SKUs Simulated", f"{len(valid_cat_skus)}")
            k_c2.metric("Avg Total Inv (Qty)", f"{total_inv_qty.mean():,.0f}")
            k_c3.metric("Avg Active Backorders", f"{total_bo_qty.mean():,.1f}")
            k_c4.metric("Total SKU Order Lines", f"{sum(len(x) for x in orders_list)}")

            fig_tot_qty = go.Figure()
            fig_tot_qty.add_trace(go.Scatter(
                x=all_dates, y=total_inv_qty, mode="lines", name="Total Physical Inventory (Qty)",
                line=dict(color="skyblue", width=2.5), fill="tozeroy", fillcolor="rgba(135, 206, 235, 0.15)",
            ))
            fig_tot_qty = style_plotly_fig(fig_tot_qty)
            fig_tot_qty.update_layout(xaxis_title="Date", yaxis_title="Total Inventory (Units)")
            st.plotly_chart(fig_tot_qty, use_container_width=True, key="cr_sec6_tot_qty_chart")
        else:
            st.info(f"Enter positive **Lead Time** and **Order Quantity (Q)** values in Section 1 for **{selected_cat_sim}**.")

    # ---------------------------------------------------------
    # SECTION 7: Forecasted Demand Planning & Dashboard (Forecast-Only)
    # ---------------------------------------------------------
    with st.expander("7. Forecasted Demand Planning & Dashboard (Distribution-Preserving)", expanded=True):
        st.caption(
            "Enter the **Forecasted Demand** and **Demand Time Frame** for each SKU. "
            "Each SKU's historical daily demand distribution is scaled proportionally, and "
            "**ROP (s)**, **Safety Stock**, and **Expected Fill Rate (Bootstrap)** are recalculated "
            "using each SKU's `Effective LT = max(0, Lead Time − Backorder Days)`."
        )

        fc_init_df = pd.DataFrame({
            "SKU Name": final_df["SKU Name"].tolist(),
            "Forecasted Demand": (pd.to_numeric(final_df["Average Demand"], errors="coerce").fillna(0.0) * 30.0).round(2),
            "Demand Time Frame": ["Monthly"] * len(final_df),
        })

        fc_input_df = st.data_editor(
            fc_init_df,
            use_container_width=True,
            hide_index=True,
            disabled=["SKU Name"],
            column_config={
                "SKU Name": st.column_config.TextColumn("SKU Name", pinned=True),
                "Forecasted Demand": st.column_config.NumberColumn("Forecasted Demand (Units)", min_value=0.0, format="%.2f"),
                "Demand Time Frame": st.column_config.SelectboxColumn(
                    "Demand Time Frame",
                    options=list(TIMEFRAME_DAYS.keys()),
                    default="Monthly",
                ),
            },
            key="cr_sec7_forecast_editor",
        )

        days_arr = fc_input_df["Demand Time Frame"].map(TIMEFRAME_DAYS).fillna(30.0).to_numpy(dtype=float)
        fc_demand_arr = pd.to_numeric(fc_input_df["Forecasted Demand"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        fc_daily_avg_arr = fc_demand_arr / days_arr
        hist_daily_avg_arr = pd.to_numeric(final_df["Average Demand"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        scale_arr = np.where(hist_daily_avg_arr > 0, fc_daily_avg_arr / hist_daily_avg_arr, 0.0)

        fc_daily_map = {}
        hist_daily_map = st.session_state.get("cr_daily_map", {})
        for i, sku in enumerate(fc_input_df["SKU Name"].tolist()):
            factor = float(scale_arr[i])
            if sku in hist_daily_map:
                fc_daily_map[sku] = hist_daily_map[sku] * factor

        fc_policy_base = final_df[TEMPLATE_COLS].copy()
        fc_policy_base["Average Demand"] = np.round(fc_daily_avg_arr, 2)

        st.subheader("Forecasted SKU Input Table (Editable — Same Distribution, New Demand)")
        fc_edited_df = st.data_editor(
            fc_policy_base,
            use_container_width=True,
            hide_index=True,
            disabled=["SKU Name", "Average Demand", "CoV", "Hist Avg Inv (Qty)", "Hist Fill Rate %"],
            column_config={
                "SKU Name": st.column_config.TextColumn("SKU Name", pinned=True),
                "Average Demand": st.column_config.NumberColumn("Forecasted Avg Demand/Day", format="%.2f"),
                "CoV": st.column_config.NumberColumn("CoV (Preserved)", format="%.2f"),
                "Unit Value": st.column_config.NumberColumn("Unit Value", min_value=0.0, format="%.2f"),
                "Value Contrib %": st.column_config.NumberColumn("Value Contrib (%)", min_value=0.0, max_value=100.0, format="%.2f%%"),
                "Lead Time": st.column_config.NumberColumn("Lead Time (Days)", min_value=0, step=1),
                "Backorder Days": st.column_config.NumberColumn("Backorder Days", min_value=0, step=1),
                "Order Quantity (Q)": st.column_config.NumberColumn("Order Quantity (Q)", min_value=0, step=1),
                "MOQ if any": st.column_config.NumberColumn("MOQ if any", min_value=0, step=1),
                "Ordering Category": st.column_config.TextColumn("Ordering Category"),
                "Service Level": st.column_config.NumberColumn("Service Level (%)", min_value=50.0, max_value=99.9, step=0.5, format="%.1f%%"),
                "Hist Fill Rate %": st.column_config.NumberColumn("Hist Fill Rate (%)", format="%.2f%%"),
            },
            key="cr_sec7_policy_editor",
        )

        fc_final_df = compute_cr_policy_table(fc_edited_df, fc_daily_map, {}, int(block_size))
        fc_final_df["Scale Factor"] = np.round(scale_arr, 2)

        fc_summary_cols = [
            "SKU Name", "Scale Factor", "Average Demand", "CoV", "Unit Value",
            "Lead Time", "Backorder Days", "Effective LT (Days)", "Order Quantity (Q)",
            "MOQ if any", "Effective Order Qty (Q)", "Days of Supply per Order",
            "Ordering Category", "Service Level", "ROP (s)", "Safety Stock",
            "Expected Fill Rate % (Bootstrap)", "Sim Avg Inv (Qty)", "Sim Avg Inv (Value)",
        ]

        st.subheader("Forecasted SKU Summary Table (Recalculated ROP / Safety Stock)")
        st.dataframe(
            fc_final_df[fc_summary_cols].style.format(TABLE_FORMATS, na_rep="—"),
            use_container_width=True,
            hide_index=True,
            column_config={"SKU Name": st.column_config.TextColumn("SKU Name", pinned=True)},
        )

        st.download_button(
            label="📥 Download Forecasted Results Table (.xlsx)",
            data=to_excel_bytes(fc_final_df[fc_summary_cols], sheet_name="Forecast_CR_Results"),
            file_name="SKU_CR_Forecasted_ROPs.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="cr_download_forecast_results",
        )

        st.subheader("Forecast Dashboard")
        total_fc_avg_inv = float(fc_final_df["Sim Avg Inv (Qty)"].sum())
        avg_fc_boot_fr = float(fc_final_df["Expected Fill Rate % (Bootstrap)"].mean())
        avg_fc_rop = float(fc_final_df["ROP (s)"].mean())
        has_any_val = fc_final_df["Sim Avg Inv (Value)"].notna().any()
        total_fc_wc = float(fc_final_df["Sim Avg Inv (Value)"].sum()) if has_any_val else None

        fk1, fk2, fk3, fk4 = st.columns(4)
        fk1.metric("Avg Forecast Fill Rate (Bootstrap)", f"{avg_fc_boot_fr:.2f}%")
        fk2.metric("Total Forecast Avg Inv (Qty)", f"{total_fc_avg_inv:,.0f}")
        if total_fc_wc is not None:
            fk3.metric("Avg Working Capital (Value)", f"{total_fc_wc:,.0f}")
        else:
            fk3.metric("Avg Working Capital (Value)", "Enter Unit Value")
        fk4.metric("Avg Forecast ROP (s)", f"{avg_fc_rop:,.0f}")

        fig_fc_rop = go.Figure()
        fig_fc_rop.add_trace(go.Bar(
            x=fc_final_df["SKU Name"],
            y=fc_final_df["ROP (s)"],
            name="Forecasted ROP (s)",
            marker_color="#FFA15A",
            text=[f"{v:,.0f}" for v in fc_final_df["ROP (s)"]],
            textposition="outside",
        ))
        fig_fc_rop = style_plotly_fig(fig_fc_rop)
        fig_fc_rop.update_layout(xaxis_title="SKU Name", yaxis_title="Reorder Point — ROP (Units)")
        st.plotly_chart(fig_fc_rop, use_container_width=True, key="cr_sec7_rop_only_chart")
