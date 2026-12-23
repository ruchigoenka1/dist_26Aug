import io
import os
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from openpyxl.styles import Alignment, Font, PatternFill

st.set_page_config(page_title="Participant SKU Ordering & Inventory Dashboard", layout="wide")
st.title("SKU Demand Summary, Ordering Planner & Impact Dashboard")
st.caption(
    "Upload one file per SKU (Excel or CSV) — SKU Name is picked from the file name. "
    "Edit parameters inline or download/re-upload the template (.xlsx or .csv) to compare Historical vs. Simulated inventory, "
    "savings, fill rates, day-by-day behaviour, and Forecasted Demand scenarios."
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
        "Review Period": 0,
        "MOQ if any": 0,
        "Ordering Category": "",
        "Service Level": 95.0,
        "Hist Avg Inv (Qty)": round(hist_avg_inv_qty, 0),
        "Hist Fill Rate %": 100.00,
    }
    return row, in_stock_series, daily[["Demand", "Closing_Balance"]].copy()


def block_bootstrap_target_ss_fillrate(
    daily_demand: np.ndarray,
    protection_days: int,
    service_level_pct: float,
    moq: float = 0.0,
    block_size: int = 7,
    n_sims: int = 10000,
    seed: int = 42,
) -> tuple[int, float, float]:
    """Fully vectorized block bootstrap over protection_days (LT + RP)."""
    if protection_days <= 0 or daily_demand.size == 0:
        return 0, 0.0, 0.0

    rng = np.random.default_rng(seed)
    n = daily_demand.size
    b = max(1, min(block_size, n))
    n_blocks = int(np.ceil(protection_days / b))
    max_start = n - b

    starts = rng.integers(0, max_start + 1, size=(n_sims, n_blocks))
    offsets = np.arange(b)
    idx = (starts[:, :, None] + offsets[None, None, :]).reshape(n_sims, -1)[:, :protection_days]
    sim_totals = daily_demand[idx].sum(axis=1)

    mean_demand = float(sim_totals.mean())
    target = float(np.percentile(sim_totals, np.clip(service_level_pct, 50.0, 99.9)))
    ss = max(0.0, target - mean_demand)
    if moq > 0:
        target = max(target, moq)

    if mean_demand > 0:
        expected_shortage = float(np.maximum(0.0, sim_totals - target).mean())
        bootstrap_fill_rate = (1.0 - (expected_shortage / mean_demand)) * 100.0
    else:
        bootstrap_fill_rate = 100.0

    return int(np.ceil(target)), ss, round(float(np.clip(bootstrap_fill_rate, 0.0, 100.0)), 2)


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


def run_periodic_simulation(
    daily_df: pd.DataFrame,
    lead_time: int,
    review_period: int,
    target_level: int,
    moq: float = 0.0,
) -> pd.DataFrame:
    """Periodic review (R, S) simulation with pre-allocated NumPy arrays."""
    sim_df = daily_df.copy().reset_index(drop=False)
    sim_demand = sim_df["Demand"].to_numpy(dtype=float)
    num_days = sim_demand.size

    phys_balances = np.empty(num_days, dtype=float)
    daily_lost_sales = np.empty(num_days, dtype=float)
    new_orders = np.zeros(num_days, dtype=float)
    arrivals = np.zeros(num_days, dtype=float)

    inventory = float(target_level) if target_level > 0 else 0.0
    pipeline_qty = 0.0

    for day in range(num_days):
        if arrivals[day] > 0.0:
            inventory += arrivals[day]
            pipeline_qty -= arrivals[day]

        demand_today = sim_demand[day]
        if inventory >= demand_today:
            inventory -= demand_today
            lost_today = 0.0
        else:
            lost_today = demand_today - inventory
            inventory = 0.0

        inv_position = inventory + pipeline_qty

        if review_period > 0 and day % review_period == 0 and inv_position < target_level:
            order_qty = target_level - inv_position
            if moq > 0 and order_qty < moq:
                order_qty = moq
            new_orders[day] = order_qty
            pipeline_qty += order_qty
            arrival_day = day + lead_time
            if arrival_day < num_days:
                arrivals[arrival_day] += order_qty

        phys_balances[day] = inventory
        daily_lost_sales[day] = lost_today

    sim_df["Physical Inventory"] = phys_balances
    sim_df["Daily Lost Sales"] = daily_lost_sales
    sim_df["New Order"] = new_orders
    return sim_df


def compute_policy_table(
    df_inputs: pd.DataFrame,
    daily_map: dict,
    daily_df_map: dict,
    block_size: int,
) -> pd.DataFrame:
    """Computes bootstrap targets, safety stock, replay fill rates, and vectorized savings."""
    out = df_inputs.copy()
    n_rows = len(out)

    add_arr = pd.to_numeric(out["Average Demand"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    lt_arr = pd.to_numeric(out["Lead Time"], errors="coerce").fillna(0).to_numpy(dtype=int)
    rp_arr = pd.to_numeric(out["Review Period"], errors="coerce").fillna(0).to_numpy(dtype=int)
    moq_arr = pd.to_numeric(out["MOQ if any"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    sl_arr = pd.to_numeric(out["Service Level"], errors="coerce").fillna(95.0).to_numpy(dtype=float)
    unit_val_arr = pd.to_numeric(out["Unit Value"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    hist_inv_arr = pd.to_numeric(out["Hist Avg Inv (Qty)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)

    target_levels = np.zeros(n_rows, dtype=int)
    safety_stocks = np.zeros(n_rows, dtype=float)
    sim_avg_inv_qty = np.zeros(n_rows, dtype=float)
    bootstrap_fr = np.zeros(n_rows, dtype=float)
    realized_fr = np.zeros(n_rows, dtype=float)

    skus = out["SKU Name"].tolist()
    for i, sku in enumerate(skus):
        lt, rp, moq, sl, add = int(lt_arr[i]), int(rp_arr[i]), float(moq_arr[i]), float(sl_arr[i]), float(add_arr[i])
        protection_days = lt + rp
        avg_order_qty = max(moq, add * rp)

        if protection_days > 0 and sku in daily_map:
            tl, ss, b_fr = block_bootstrap_target_ss_fillrate(
                daily_demand=daily_map[sku],
                protection_days=protection_days,
                service_level_pct=sl,
                moq=moq,
                block_size=int(block_size),
                n_sims=10000,
                seed=42,
            )
            target_levels[i] = tl
            safety_stocks[i] = np.round(ss, 0)
            sim_avg_inv_qty[i] = np.round(ss + 0.5 * avg_order_qty, 0)
            bootstrap_fr[i] = b_fr

        if rp > 0 and target_levels[i] > 0 and sku in daily_df_map:
            replay_df = run_periodic_simulation(
                daily_df=daily_df_map[sku],
                lead_time=lt,
                review_period=rp,
                target_level=int(target_levels[i]),
                moq=moq,
            )
            tot_dem = float(replay_df["Demand"].sum())
            tot_lost = float(replay_df["Daily Lost Sales"].sum())
            realized_fr[i] = round(((tot_dem - tot_lost) / tot_dem * 100.0), 2) if tot_dem > 0 else 100.0

    # Vectorized derived columns
    has_value = unit_val_arr > 0
    inv_saving_qty = np.round(hist_inv_arr - sim_avg_inv_qty, 0)

    out["Suggested Review Period"] = np.where(
        (moq_arr > 0) & (add_arr > 0),
        np.ceil(moq_arr / np.where(add_arr > 0, add_arr, 1.0)).astype(int),
        rp_arr,
    )
    out["Avg Order Size"] = np.ceil(np.maximum(moq_arr, add_arr * rp_arr)).astype(int)
    out["Target Level"] = target_levels
    out["Safety Stock"] = safety_stocks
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
    "Review Period": "{:.0f}",
    "MOQ if any": "{:,.0f}",
    "Suggested Review Period": "{:.0f}",
    "Avg Order Size": "{:,.0f}",
    "Service Level": "{:.1f}%",
    "Target Level": "{:,.0f}",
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
    "Review Period",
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
    "Review Period",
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
    "Review Period",
    "MOQ if any",
    "Suggested Review Period",
    "Avg Order Size",
    "Ordering Category",
    "Service Level",
    "Target Level",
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

if "participant_daily_map" not in st.session_state:
    st.session_state["participant_daily_map"] = {}
if "participant_daily_df_map" not in st.session_state:
    st.session_state["participant_daily_df_map"] = {}


# ---------------------------------------------------------
# SECTION 1: Upload SKU Files, Edit/Re-upload Template & Results
# ---------------------------------------------------------
final_df = None

with st.expander("1. Upload SKU Files & Set Parameters", expanded=True):
    c1, c2 = st.columns([3, 1])
    with c1:
        uploaded_files = st.file_uploader(
            "Upload one or more raw SKU files (.xlsx or .csv) — file name = SKU Name",
            type=["xlsx", "csv"],
            accept_multiple_files=True,
        )
    with c2:
        block_size = st.number_input(
            "Block Size (Days)",
            min_value=1, max_value=30, value=7, step=1,
            help="Contiguous block size for Block Bootstrapping (10,000 sims, seed=42).",
        )

    if uploaded_files:
        rows = []
        skipped = []
        daily_map = {}
        daily_df_map = {}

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
            st.session_state["participant_daily_map"] = daily_map
            st.session_state["participant_daily_df_map"] = daily_df_map

            st.download_button(
                label="📥 Download Input Template (.xlsx) to Fill in Excel",
                data=to_excel_bytes(base_df[TEMPLATE_COLS], sheet_name="SKU_Inputs", editable_cols=set(EDITABLE_COLS)),
                file_name="SKU_Input_Template.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="download_blank_template",
            )

            input_mode = st.radio(
                "Choose how to update input columns:",
                ["Edit directly in table below", "Re-upload completed template (.xlsx or .csv)"],
                horizontal=True,
            )

            if input_mode == "Re-upload completed template (.xlsx or .csv)":
                filled_tpl = st.file_uploader(
                    "Upload completed `SKU_Input_Template.xlsx` or `.csv`",
                    type=["xlsx", "csv"],
                    key="filled_template",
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

            # Ensure column dtypes match st.data_editor column_config
            working_df["Ordering Category"] = (
                working_df["Ordering Category"].fillna("").astype(str).replace("nan", "").str.strip()
            )
            for col in ["Unit Value", "Value Contrib %", "Service Level"]:
                working_df[col] = pd.to_numeric(working_df[col], errors="coerce").fillna(0.0).astype(float)
            for col in ["Lead Time", "Review Period", "MOQ if any"]:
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
                    "Review Period": st.column_config.NumberColumn("Review Period (Days)", min_value=0, step=1),
                    "MOQ if any": st.column_config.NumberColumn("MOQ if any", min_value=0, step=1),
                    "Ordering Category": st.column_config.TextColumn(
                        "Ordering Category",
                        help="Group SKUs ordered together. Leave blank for Unassigned.",
                    ),
                    "Service Level": st.column_config.NumberColumn(
                        "Service Level (%)", min_value=50.0, max_value=99.9, step=0.5, format="%.1f%%"
                    ),
                    "Hist Fill Rate %": st.column_config.NumberColumn("Hist Fill Rate (%)", format="%.2f%%"),
                },
            )

            st.download_button(
                label="📥 Download Edited Input Table (.xlsx)",
                data=to_excel_bytes(
                    edited_df[TEMPLATE_COLS],
                    sheet_name="SKU_Inputs",
                    editable_cols=set(EDITABLE_COLS),
                ),
                file_name="SKU_Input_Table_Edited.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="download_edited_input_table",
            )

            final_df = compute_policy_table(edited_df, daily_map, daily_df_map, int(block_size))

            st.subheader("Final SKU Summary Table (Green = Saving, Red = Increase)")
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
                data=to_excel_bytes(final_df[FINAL_COLS], sheet_name="Full_Results"),
                file_name="SKU_Target_Levels_Full.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="download_full_results",
            )
    else:
        st.info("Upload one or more `.xlsx` or `.csv` files above to get started.")


# ---------------------------------------------------------
# SECTIONS 2, 3, 4, 5, 6, 7 (All Collapsible)
# ---------------------------------------------------------
if final_df is not None and not final_df.empty:
    # SECTION 2: Filter by Ordering Category
    with st.expander("2. Filter SKUs by Ordering Category", expanded=True):
        categories = sorted(final_df["Ordering Category"].unique().tolist())
        selected_cats = st.multiselect(
            "Select Ordering Category (blank entries are shown as 'Unassigned'):",
            options=categories,
            default=categories,
        )

        filtered_df = final_df[final_df["Ordering Category"].isin(selected_cats)].reset_index(drop=True)

        c_a, c_b, c_c, c_d = st.columns(4)
        c_a.metric("SKUs in Selection", len(filtered_df))
        c_b.metric("Total Avg Order Size", f"{filtered_df['Avg Order Size'].sum():,.0f}")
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
            data=to_excel_bytes(filtered_df[FINAL_COLS], sheet_name="Filtered_SKUs"),
            file_name="SKU_Target_Levels_Filtered.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="download_filtered_results",
        )

        all_have_value_sec2 = (
            not filtered_df.empty
            and (pd.to_numeric(filtered_df["Unit Value"], errors="coerce").fillna(0.0) > 0).all()
        )
        if all_have_value_sec2:
            st.subheader("Average Inventory Value: Historical vs. Simulated (Selected Categories)")
            val_saving_pct_s2 = np.where(
                filtered_df["Hist Avg Inv (Value)"] > 0,
                np.round(filtered_df["Inv Saving (Value)"] / filtered_df["Hist Avg Inv (Value)"] * 100.0, 1),
                0.0,
            )

            fig_val_s2 = go.Figure()
            fig_val_s2.add_trace(go.Bar(
                x=filtered_df["SKU Name"],
                y=filtered_df["Hist Avg Inv (Value)"],
                name="Hist Avg Inv (Value)",
                marker_color="#7CC4FA",
                text=[f"{v:,.0f}" for v in filtered_df["Hist Avg Inv (Value)"]],
                textposition="outside",
                yaxis="y1",
            ))
            fig_val_s2.add_trace(go.Bar(
                x=filtered_df["SKU Name"],
                y=filtered_df["Sim Avg Inv (Value)"],
                name="Sim Avg Inv (Value)",
                marker_color="#0068C9",
                text=[f"{v:,.0f}" for v in filtered_df["Sim Avg Inv (Value)"]],
                textposition="outside",
                yaxis="y1",
            ))
            fig_val_s2.add_trace(go.Scatter(
                x=filtered_df["SKU Name"],
                y=val_saving_pct_s2,
                name="Saving % (Hist − Sim)",
                mode="lines+markers+text",
                line=dict(color="#00CC96", width=2.5),
                marker=dict(size=9, color=["#00CC96" if v >= 0 else "#EF553B" for v in val_saving_pct_s2]),
                text=[f"{v:+.1f}%" for v in val_saving_pct_s2],
                textposition="top center",
                yaxis="y2",
            ))
            fig_val_s2 = style_plotly_fig(fig_val_s2)
            fig_val_s2.update_layout(
                barmode="group",
                yaxis=dict(title="Avg Inventory Value", showline=True, linewidth=1, linecolor="gray", gridcolor="#2b2b2b", rangemode="tozero"),
                yaxis2=dict(title="Saving (%)", overlaying="y", side="right", showgrid=False, zeroline=True, zerolinecolor="#555555", ticksuffix="%"),
            )
            st.plotly_chart(fig_val_s2, use_container_width=True, key="sec2_inv_val_chart")
        elif not filtered_df.empty:
            st.info("Enter a positive **Unit Value** for **all SKUs** in this selection to unlock the Average Inventory Value comparison chart.")

    # SECTION 3: Visual Impact Dashboard (Historical Demand Replay)
    with st.expander("3. Visual Impact Dashboard (Historical Demand Replay)", expanded=True):
        all_skus = final_df["SKU Name"].tolist()
        selected_skus = st.multiselect(
            "Choose one or more SKUs to compare:",
            options=all_skus,
            default=all_skus[: min(10, len(all_skus))],
        )

        dash_df = final_df[final_df["SKU Name"].isin(selected_skus)].reset_index(drop=True)

        if not dash_df.empty:
            st.subheader("Portfolio Snapshot (Selected SKUs)")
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

            if dash_df["Hist Avg Inv (Value)"].notna().any():
                total_hist_val = dash_df["Hist Avg Inv (Value)"].sum()
                total_sim_val = dash_df["Sim Avg Inv (Value)"].sum()
                total_save_val = dash_df["Inv Saving (Value)"].sum()
                save_val_pct = (total_save_val / total_hist_val * 100.0) if total_hist_val > 0 else 0.0

                v1, v2, v3 = st.columns(3)
                v1.metric("Hist Avg Inv (Value)", f"{total_hist_val:,.0f}")
                v2.metric("Sim Avg Inv (Value)", f"{total_sim_val:,.0f}")
                v3.metric("Inv Saving (Value)", f"{total_save_val:,.0f}", delta=f"{save_val_pct:.2f}% saved", delta_color="normal")

            st.subheader("Average Inventory: Historical vs. Simulated (Qty)")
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
            st.plotly_chart(fig_inv, use_container_width=True, key="sec3_inv_qty_chart")

            min_fr = float(min(dash_df["Realized Fill Rate %"].min(), dash_df["Hist Fill Rate %"].min()))
            zoom_floor = max(0.0, min_fr - 2.0) if min_fr < 100.0 else 95.0

            st.subheader("Fill Rate %: Historical vs. Realized Replay (Same Historical Demand)")
            fig_fr_line = go.Figure()
            fig_fr_line.add_trace(go.Scatter(
                x=dash_df["SKU Name"], y=dash_df["Hist Fill Rate %"], mode="lines+markers",
                name="Hist Fill Rate %", line=dict(color="#7CC4FA", width=2, dash="dash"), marker=dict(size=8),
            ))
            fig_fr_line.add_trace(go.Scatter(
                x=dash_df["SKU Name"], y=dash_df["Realized Fill Rate %"], mode="lines+markers+text",
                name="Realized Fill Rate % (Replay)", line=dict(color="#00CC96", width=2.5), marker=dict(size=9),
                text=[f"{v:.2f}%" for v in dash_df["Realized Fill Rate %"]], textposition="bottom center",
            ))
            fig_fr_line.update_layout(yaxis_title="Fill Rate (%)")
            st.plotly_chart(style_plotly_fig(fig_fr_line, y_range=[zoom_floor, 100.5]), use_container_width=True, key="sec3_fr_line_chart")
            st.caption("Matches the day-by-day replay in Section 5 using your exact chronological historical demand.")

            all_have_value_sec3 = (
                not dash_df.empty
                and (pd.to_numeric(dash_df["Unit Value"], errors="coerce").fillna(0.0) > 0).all()
            )
            if all_have_value_sec3:
                st.subheader("Average Inventory Value: Historical vs. Simulated (Selected SKUs)")
                val_saving_pct = np.where(
                    dash_df["Hist Avg Inv (Value)"] > 0,
                    np.round(dash_df["Inv Saving (Value)"] / dash_df["Hist Avg Inv (Value)"] * 100.0, 1),
                    0.0,
                )

                fig_val = go.Figure()
                fig_val.add_trace(go.Bar(
                    x=dash_df["SKU Name"], y=dash_df["Hist Avg Inv (Value)"], name="Hist Avg Inv (Value)",
                    marker_color="#7CC4FA", text=[f"{v:,.0f}" for v in dash_df["Hist Avg Inv (Value)"]], textposition="outside", yaxis="y1",
                ))
                fig_val.add_trace(go.Bar(
                    x=dash_df["SKU Name"], y=dash_df["Sim Avg Inv (Value)"], name="Sim Avg Inv (Value)",
                    marker_color="#0068C9", text=[f"{v:,.0f}" for v in dash_df["Sim Avg Inv (Value)"]], textposition="outside", yaxis="y1",
                ))
                fig_val.add_trace(go.Scatter(
                    x=dash_df["SKU Name"], y=val_saving_pct, name="Saving % (Hist − Sim)", mode="lines+markers+text",
                    line=dict(color="#00CC96", width=2.5),
                    marker=dict(size=9, color=["#00CC96" if v >= 0 else "#EF553B" for v in val_saving_pct]),
                    text=[f"{v:+.1f}%" for v in val_saving_pct], textposition="top center", yaxis="y2",
                ))
                fig_val = style_plotly_fig(fig_val)
                fig_val.update_layout(
                    barmode="group",
                    yaxis=dict(title="Avg Inventory Value", showline=True, linewidth=1, linecolor="gray", gridcolor="#2b2b2b", rangemode="tozero"),
                    yaxis2=dict(title="Saving (%)", overlaying="y", side="right", showgrid=False, zeroline=True, zerolinecolor="#555555", ticksuffix="%"),
                )
                st.plotly_chart(fig_val, use_container_width=True, key="sec3_inv_val_chart")
            else:
                st.info("Enter a positive **Unit Value** for **all selected SKUs** above to unlock the Average Inventory Value comparison chart.")
        else:
            st.info("Select at least one SKU to display the dashboard.")

    # SECTION 4: Simulated Fill Rate (Block Bootstrap Monte Carlo)
    with st.expander("4. Simulated Fill Rate (10,000-Sim Block Bootstrap Monte Carlo)", expanded=True):
        st.caption(
            f"Uses **10,000 resampled protection-period (Lead Time + Review Period) windows** built from "
            f"contiguous **{int(block_size)}-day blocks** of your in-stock daily demand (seed=42). "
            "Unlike the single historical replay in Section 3, this estimates future stockout risk across "
            "many possible demand streaks."
        )

        mc_cols = [
            "SKU Name", "Service Level", "Lead Time", "Review Period",
            "Target Level", "Safety Stock", "Realized Fill Rate %", "Expected Fill Rate % (Bootstrap)",
        ]
        st.dataframe(
            final_df[mc_cols].style.format(TABLE_FORMATS, na_rep="—"),
            use_container_width=True,
            hide_index=True,
            column_config={"SKU Name": st.column_config.TextColumn("SKU Name", pinned=True)},
        )

        min_mc_fr = float(min(final_df["Expected Fill Rate % (Bootstrap)"].min(), final_df["Realized Fill Rate %"].min()))
        mc_zoom_floor = max(0.0, min_mc_fr - 2.0) if min_mc_fr < 100.0 else 95.0

        fig_mc = go.Figure()
        fig_mc.add_trace(go.Scatter(
            x=final_df["SKU Name"], y=final_df["Realized Fill Rate %"], mode="lines+markers",
            name="Realized Fill Rate % (Historical Replay)", line=dict(color="#7CC4FA", width=2, dash="dash"), marker=dict(size=8),
        ))
        fig_mc.add_trace(go.Scatter(
            x=final_df["SKU Name"], y=final_df["Expected Fill Rate % (Bootstrap)"], mode="lines+markers+text",
            name="Expected Fill Rate % (Bootstrap Monte Carlo)", line=dict(color="#FFA15A", width=2.5), marker=dict(size=9),
            text=[f"{v:.2f}%" for v in final_df["Expected Fill Rate % (Bootstrap)"]], textposition="bottom center",
        ))
        fig_mc.update_layout(yaxis_title="Fill Rate (%)")
        st.plotly_chart(style_plotly_fig(fig_mc, y_range=[mc_zoom_floor, 100.5]), use_container_width=True, key="sec4_bootstrap_fr_chart")

    # SECTION 5: Physical Inventory vs Historical (Day-by-Day Replay)
    with st.expander("5. Physical Inventory vs Historical (Day-by-Day Replay)", expanded=True):
        sim_sku_options = final_df["SKU Name"].tolist()
        if sim_sku_options:
            selected_sim_sku = st.selectbox(
                "Select an SKU to view day-by-day Physical Inventory vs. Historical simulation:",
                options=sim_sku_options,
                key="sec5_selected_sku",
            )

            sku_row = final_df[final_df["SKU Name"] == selected_sim_sku].iloc[0]
            sku_lt = int(pd.to_numeric(sku_row["Lead Time"], errors="coerce") or 0)
            sku_rp = int(pd.to_numeric(sku_row["Review Period"], errors="coerce") or 0)
            sku_tl = int(pd.to_numeric(sku_row["Target Level"], errors="coerce") or 0)
            sku_moq = float(pd.to_numeric(sku_row["MOQ if any"], errors="coerce") or 0.0)

            daily_df_map = st.session_state.get("participant_daily_df_map", {})
            if selected_sim_sku in daily_df_map and sku_rp > 0 and sku_tl > 0:
                sim_plot_df = run_periodic_simulation(
                    daily_df=daily_df_map[selected_sim_sku],
                    lead_time=sku_lt, review_period=sku_rp, target_level=sku_tl, moq=sku_moq,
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

                reorders = sim_plot_df[sim_plot_df["New Order"] > 0]
                fig_phys.add_trace(go.Scatter(
                    x=reorders["Date"], y=reorders["Physical Inventory"], mode="markers",
                    name="Reorder Trigger", marker=dict(color="green", symbol="triangle-up", size=10),
                ))

                actual_stockouts = sim_plot_df[sim_plot_df["Daily Lost Sales"] > 0]
                fig_phys.add_trace(go.Scatter(
                    x=actual_stockouts["Date"], y=actual_stockouts["Physical Inventory"], mode="markers",
                    name="Lost Sale (Stockout)", marker=dict(color="red", symbol="triangle-up", size=10),
                ))

                fig_phys.add_hline(y=sku_tl, line_dash="dash", line_color="gray", annotation_text="Target Level (S)", annotation_font_color="white")
                st.plotly_chart(style_plotly_fig(fig_phys), use_container_width=True, key="sec5_phys_inv_chart")
                st.caption(
                    f"**SKU:** {selected_sim_sku} | **Lead Time:** {sku_lt}d | **Review Period:** {sku_rp}d | "
                    f"**Target Level (S):** {sku_tl:,} | **MOQ:** {sku_moq:,.0f} | "
                    f"**Realized Fill Rate (Replay):** {sku_row['Realized Fill Rate %']:.2f}%"
                )

                st.subheader("Order Placement & MOQ Diagnostics")
                orders_placed = sim_plot_df[sim_plot_df["New Order"] > 0]
                total_orders = len(orders_placed)

                o1, o2, o3, o4 = st.columns(4)
                o1.metric("Total Orders Placed", f"{total_orders}")
                if total_orders > 0:
                    o2.metric("Average Order Size", f"{orders_placed['New Order'].mean():,.1f}")
                    o3.metric("Min Order Size", f"{orders_placed['New Order'].min():,.0f}")
                    o4.metric("Max Order Size", f"{orders_placed['New Order'].max():,.0f}")
                else:
                    o2.metric("Average Order Size", "0")
                    o3.metric("Min Order Size", "0")
                    o4.metric("Max Order Size", "0")

                fig_orders = go.Figure()
                fig_orders.add_trace(go.Scatter(
                    x=sim_plot_df["Date"], y=sim_plot_df["New Order"], mode="lines",
                    name="Order Quantity", line=dict(color="#00CC96", width=2),
                ))
                if total_orders > 0:
                    fig_orders.add_trace(go.Scatter(
                        x=orders_placed["Date"], y=orders_placed["New Order"], mode="markers",
                        name="Order Placed", marker=dict(color="#00CC96", size=8),
                    ))
                fig_orders = style_plotly_fig(fig_orders)
                fig_orders.update_layout(title=dict(text="Replenishment Order Sizes Over Time", x=0.01, font=dict(size=16)), xaxis_title="Date", yaxis_title="Order Quantity")
                st.plotly_chart(fig_orders, use_container_width=True, key="sec5_orders_chart")
            else:
                st.info(f"Enter a positive **Lead Time** and **Review Period** for **{selected_sim_sku}** in Section 1 to generate the day-by-day simulation chart.")

    # SECTION 6: Combined Ordering Simulation by Category
    with st.expander("6. Combined Ordering Simulation by Category", expanded=True):
        cat_options = sorted(final_df["Ordering Category"].unique().tolist())
        selected_cat_sim = st.selectbox(
            "Select an Ordering Category to simulate combined orders:",
            options=cat_options,
            key="sec6_selected_category",
        )

        cat_df = final_df[final_df["Ordering Category"] == selected_cat_sim].reset_index(drop=True)
        daily_df_map = st.session_state.get("participant_daily_df_map", {})

        valid_cat_skus = [
            r for _, r in cat_df.iterrows()
            if r["SKU Name"] in daily_df_map
            and int(pd.to_numeric(r["Review Period"], errors="coerce") or 0) > 0
            and int(pd.to_numeric(r["Target Level"], errors="coerce") or 0) > 0
        ]

        if valid_cat_skus:
            all_have_value_cat = all(float(pd.to_numeric(r["Unit Value"], errors="coerce") or 0.0) > 0 for r in valid_cat_skus)

            sim_results = {}
            all_dates = None
            for r in valid_cat_skus:
                sku = r["SKU Name"]
                s_df = run_periodic_simulation(
                    daily_df=daily_df_map[sku],
                    lead_time=int(pd.to_numeric(r["Lead Time"], errors="coerce") or 0),
                    review_period=int(pd.to_numeric(r["Review Period"], errors="coerce") or 0),
                    target_level=int(pd.to_numeric(r["Target Level"], errors="coerce") or 0),
                    moq=float(pd.to_numeric(r["MOQ if any"], errors="coerce") or 0.0),
                ).set_index("Date")
                sim_results[sku] = (s_df, float(pd.to_numeric(r["Unit Value"], errors="coerce") or 0.0))
                all_dates = s_df.index if all_dates is None else all_dates.union(s_df.index)

            all_dates = all_dates.sort_values()
            total_inv_qty = pd.Series(0.0, index=all_dates)
            total_inv_val = pd.Series(0.0, index=all_dates)
            demand_dict = {}
            orders_list = []

            for sku, (s_df, uv) in sim_results.items():
                aligned = s_df.reindex(all_dates).fillna(0.0)
                total_inv_qty += aligned["Physical Inventory"]
                if all_have_value_cat:
                    total_inv_val += aligned["Physical Inventory"] * uv
                demand_dict[sku] = aligned["Demand"]

                ord_rows = aligned[aligned["New Order"] > 0][["New Order"]].copy()
                if not ord_rows.empty:
                    ord_rows["Date"] = ord_rows.index.strftime("%Y-%m-%d")
                    ord_rows["SKU Name"] = sku
                    orders_list.append(ord_rows.reset_index(drop=True))

            k_c1, k_c2, k_c3, k_c4 = st.columns(4)
            k_c1.metric("SKUs Simulated", f"{len(valid_cat_skus)}")
            k_c2.metric("Avg Total Inv (Qty)", f"{total_inv_qty.mean():,.0f}")
            k_c3.metric("Avg Total Inv (Value)", f"{total_inv_val.mean():,.0f}" if all_have_value_cat else "Enter All Unit Values")
            k_c4.metric("Total SKU Order Lines", f"{sum(len(x) for x in orders_list)}")

            st.subheader(f"Total Inventory Over Time — Quantity ({selected_cat_sim})")
            fig_tot_qty = go.Figure()
            fig_tot_qty.add_trace(go.Scatter(
                x=all_dates, y=total_inv_qty, mode="lines", name="Total Physical Inventory (Qty)",
                line=dict(color="skyblue", width=2.5), fill="tozeroy", fillcolor="rgba(135, 206, 235, 0.15)",
            ))
            fig_tot_qty = style_plotly_fig(fig_tot_qty)
            fig_tot_qty.update_layout(xaxis_title="Date", yaxis_title="Total Inventory (Units)")
            st.plotly_chart(fig_tot_qty, use_container_width=True, key="sec6_tot_qty_chart")

            if all_have_value_cat:
                st.subheader(f"Total Inventory Over Time — Value ({selected_cat_sim})")
                fig_tot_val = go.Figure()
                fig_tot_val.add_trace(go.Scatter(
                    x=all_dates, y=total_inv_val, mode="lines", name="Total Physical Inventory (Value)",
                    line=dict(color="#00CC96", width=2.5), fill="tozeroy", fillcolor="rgba(0, 204, 150, 0.15)",
                ))
                fig_tot_val = style_plotly_fig(fig_tot_val)
                fig_tot_val.update_layout(xaxis_title="Date", yaxis_title="Total Inventory (Value)")
                st.plotly_chart(fig_tot_val, use_container_width=True, key="sec6_tot_val_chart")
            else:
                st.info("Enter a positive **Unit Value** for **every SKU** in this category to unlock the Total Inventory Value chart.")

            st.subheader(f"Simulated Daily Demand by SKU ({selected_cat_sim})")
            fig_dem = go.Figure()
            for sku, d_series in demand_dict.items():
                fig_dem.add_trace(go.Scatter(x=all_dates, y=d_series, mode="lines", name=sku, line=dict(width=1.8)))
            fig_dem = style_plotly_fig(fig_dem)
            fig_dem.update_layout(xaxis_title="Date", yaxis_title="Daily Demand (Units)")
            st.plotly_chart(fig_dem, use_container_width=True, key="sec6_demand_chart")

            st.subheader(f"Quantity Ordered by Each Product ({selected_cat_sim})")
            if orders_list:
                ord_all_df = pd.concat(orders_list, ignore_index=True)
                ord_by_sku = ord_all_df.groupby("SKU Name", as_index=False)["New Order"].sum()

                fig_ord_sku = go.Figure()
                fig_ord_sku.add_trace(go.Bar(
                    x=ord_by_sku["SKU Name"], y=ord_by_sku["New Order"], name="Total Ordered Qty",
                    marker_color="#00CC96", text=[f"{v:,.0f}" for v in ord_by_sku["New Order"]], textposition="outside",
                ))
                fig_ord_sku = style_plotly_fig(fig_ord_sku)
                fig_ord_sku.update_layout(xaxis_title="SKU Name", yaxis_title="Total Quantity Ordered (Units)")
                st.plotly_chart(fig_ord_sku, use_container_width=True, key="sec6_ord_sku_chart")

                st.subheader(f"Orders Placed by Date — SKU Breakdown ({selected_cat_sim})")
                pivot_ord = ord_all_df.pivot_table(index="Date", columns="SKU Name", values="New Order", aggfunc="sum", fill_value=0).sort_index()

                fig_ord_date = go.Figure()
                for sku_col in pivot_ord.columns:
                    fig_ord_date.add_trace(go.Bar(
                        x=pivot_ord.index.tolist(), y=pivot_ord[sku_col], name=sku_col,
                        text=[f"{v:,.0f}" if v > 0 else "" for v in pivot_ord[sku_col]], textposition="inside",
                    ))
                fig_ord_date = style_plotly_fig(fig_ord_date)
                fig_ord_date.update_layout(
                    barmode="stack",
                    xaxis=dict(title="Order Date", type="category"),
                    yaxis_title="Quantity Ordered (Units)",
                )
                st.plotly_chart(fig_ord_date, use_container_width=True, key="sec6_ord_date_stacked_chart")

                st.subheader(f"Order Details Table ({selected_cat_sim})")
                order_dates = sorted(ord_all_df["Date"].unique().tolist())
                selected_order_date = st.selectbox(
                    "Filter by Order Date (shows only dates with orders placed):",
                    options=["All Order Dates"] + order_dates,
                    key="sec6_order_date_filter",
                )

                if selected_order_date == "All Order Dates":
                    display_ord_df = ord_all_df[["Date", "SKU Name", "New Order"]].sort_values(["Date", "SKU Name"]).reset_index(drop=True)
                else:
                    display_ord_df = ord_all_df[ord_all_df["Date"] == selected_order_date][["Date", "SKU Name", "New Order"]].sort_values("SKU Name").reset_index(drop=True)

                display_ord_df = display_ord_df.rename(columns={"New Order": "Order Qty"})
                st.dataframe(display_ord_df.style.format({"Order Qty": "{:,.0f}"}), use_container_width=True, hide_index=True)

                with st.expander("View Combined Order Matrix (Date × SKU)", expanded=False):
                    pivot_matrix = pivot_ord.copy()
                    pivot_matrix["Total Ordered (Qty)"] = pivot_matrix.sum(axis=1)
                    st.dataframe(pivot_matrix.style.format("{:,.0f}"), use_container_width=True)
            else:
                st.info("No orders were triggered during the simulation period for this category.")
        else:
            st.info(f"Enter positive **Lead Time** and **Review Period** values in Section 1 for the SKUs in **{selected_cat_sim}** to run the combined ordering simulation.")

    # ---------------------------------------------------------
    # SECTION 7: Forecasted Demand Planning & Simulation
    # ---------------------------------------------------------
    with st.expander("7. Forecasted Demand Planning & Simulation (Distribution-Preserving)", expanded=True):
        st.caption(
            "Enter the **Forecasted Demand** and **Demand Time Frame** for each SKU. "
            "Each SKU's historical daily demand distribution is scaled proportionally (preserving CoV and intermittency), "
            "and **Target Level (S) / Reorder Point**, **Safety Stock**, and simulations are recalculated from the new demand."
        )

        # Step 1: Forecast Input Table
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
            key="sec7_forecast_editor",
        )

        # Vectorized scaling factors
        days_arr = fc_input_df["Demand Time Frame"].map(TIMEFRAME_DAYS).fillna(30.0).to_numpy(dtype=float)
        fc_demand_arr = pd.to_numeric(fc_input_df["Forecasted Demand"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        fc_daily_avg_arr = fc_demand_arr / days_arr
        hist_daily_avg_arr = pd.to_numeric(final_df["Average Demand"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        scale_arr = np.where(hist_daily_avg_arr > 0, fc_daily_avg_arr / hist_daily_avg_arr, 0.0)

        # Build scaled daily demand maps preserving exact historical distribution
        fc_daily_map = {}
        fc_daily_df_map = {}
        hist_daily_map = st.session_state.get("participant_daily_map", {})
        hist_daily_df_map = st.session_state.get("participant_daily_df_map", {})

        for i, sku in enumerate(fc_input_df["SKU Name"].tolist()):
            factor = float(scale_arr[i])
            if sku in hist_daily_map:
                fc_daily_map[sku] = hist_daily_map[sku] * factor
            if sku in hist_daily_df_map:
                scaled_full = hist_daily_df_map[sku].copy()
                scaled_full["Demand"] = scaled_full["Demand"].to_numpy(dtype=float) * factor
                fc_daily_df_map[sku] = scaled_full

        # Step 2: Editable Policy Input Table with Forecasted Demand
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
                "Review Period": st.column_config.NumberColumn("Review Period (Days)", min_value=0, step=1),
                "MOQ if any": st.column_config.NumberColumn("MOQ if any", min_value=0, step=1),
                "Ordering Category": st.column_config.TextColumn("Ordering Category"),
                "Service Level": st.column_config.NumberColumn("Service Level (%)", min_value=50.0, max_value=99.9, step=0.5, format="%.1f%%"),
                "Hist Fill Rate %": st.column_config.NumberColumn("Hist Fill Rate (%)", format="%.2f%%"),
            },
            key="sec7_policy_editor",
        )

        # Recalculate Target Level / Reorder Point & Simulations on Forecasted Distribution
        fc_final_df = compute_policy_table(fc_edited_df, fc_daily_map, fc_daily_df_map, int(block_size))
        fc_final_df["Scale Factor"] = np.round(scale_arr, 2)

        st.subheader("Forecasted SKU Summary Table (Recalculated Reorder Point / Target Level)")
        st.dataframe(
            fc_final_df[["SKU Name", "Scale Factor"] + FINAL_COLS[1:]]
            .style.map(style_savings, subset=["Inv Saving (Qty)", "Inv Saving (Value)"])
            .format(TABLE_FORMATS, na_rep="—"),
            use_container_width=True,
            hide_index=True,
            column_config={"SKU Name": st.column_config.TextColumn("SKU Name", pinned=True)},
        )

        st.download_button(
            label="📥 Download Forecasted Results Table (.xlsx)",
            data=to_excel_bytes(fc_final_df[["SKU Name", "Scale Factor"] + FINAL_COLS[1:]], sheet_name="Forecast_Results"),
            file_name="SKU_Forecasted_Target_Levels.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="download_forecast_results",
        )

        # Step 3: Forecast Impact Dashboard
        st.subheader("Forecast Impact Dashboard: Historical vs. Forecasted")
        fk1, fk2, fk3, fk4 = st.columns(4)
        fk1.metric("Total Hist Avg Inv (Qty)", f"{final_df['Sim Avg Inv (Qty)'].sum():,.0f}")
        fk2.metric("Total Forecast Sim Avg Inv (Qty)", f"{fc_final_df['Sim Avg Inv (Qty)'].sum():,.0f}")
        fk3.metric("Avg Forecast Bootstrap Fill Rate", f"{fc_final_df['Expected Fill Rate % (Bootstrap)'].mean():.2f}%")
        fk4.metric("Avg Forecast Replay Fill Rate", f"{fc_final_df['Realized Fill Rate %'].mean():.2f}%")

        fig_fc_tl = go.Figure()
        fig_fc_tl.add_trace(go.Bar(
            x=final_df["SKU Name"], y=final_df["Target Level"], name="Historical Target Level (S)",
            marker_color="#7CC4FA", text=[f"{v:,.0f}" for v in final_df["Target Level"]], textposition="outside",
        ))
        fig_fc_tl.add_trace(go.Bar(
            x=fc_final_df["SKU Name"], y=fc_final_df["Target Level"], name="Forecasted Target Level (S)",
            marker_color="#FFA15A", text=[f"{v:,.0f}" for v in fc_final_df["Target Level"]], textposition="outside",
        ))
        fig_fc_tl = style_plotly_fig(fig_fc_tl)
        fig_fc_tl.update_layout(barmode="group", yaxis_title="Target Level / Reorder Point (Units)")
        st.plotly_chart(fig_fc_tl, use_container_width=True, key="sec7_target_compare_chart")

        # Step 4: Day-by-Day Forecasted Simulation Chart
        fc_sim_sku = st.selectbox(
            "Select an SKU to view day-by-day Forecasted Physical Inventory simulation:",
            options=fc_final_df["SKU Name"].tolist(),
            key="sec7_selected_sim_sku",
        )
        fc_row = fc_final_df[fc_final_df["SKU Name"] == fc_sim_sku].iloc[0]
        fc_lt = int(pd.to_numeric(fc_row["Lead Time"], errors="coerce") or 0)
        fc_rp = int(pd.to_numeric(fc_row["Review Period"], errors="coerce") or 0)
        fc_tl = int(pd.to_numeric(fc_row["Target Level"], errors="coerce") or 0)
        fc_moq = float(pd.to_numeric(fc_row["MOQ if any"], errors="coerce") or 0.0)

        if fc_sim_sku in fc_daily_df_map and fc_rp > 0 and fc_tl > 0:
            fc_sim_df = run_periodic_simulation(
                daily_df=fc_daily_df_map[fc_sim_sku],
                lead_time=fc_lt, review_period=fc_rp, target_level=fc_tl, moq=fc_moq,
            )

            fig_fc_phys = go.Figure()
            fig_fc_phys.add_trace(go.Scatter(
                x=fc_sim_df["Date"], y=fc_sim_df["Physical Inventory"], mode="lines",
                name="Forecasted Physical Inventory", line=dict(color="#FFA15A", width=2),
            ))
            fc_reorders = fc_sim_df[fc_sim_df["New Order"] > 0]
            fig_fc_phys.add_trace(go.Scatter(
                x=fc_reorders["Date"], y=fc_reorders["Physical Inventory"], mode="markers",
                name="Reorder Trigger", marker=dict(color="green", symbol="triangle-up", size=10),
            ))
            fc_stockouts = fc_sim_df[fc_sim_df["Daily Lost Sales"] > 0]
            fig_fc_phys.add_trace(go.Scatter(
                x=fc_stockouts["Date"], y=fc_stockouts["Physical Inventory"], mode="markers",
                name="Lost Sale (Stockout)", marker=dict(color="red", symbol="triangle-up", size=10),
            ))
            fig_fc_phys.add_hline(y=fc_tl, line_dash="dash", line_color="gray", annotation_text="Forecast Target Level (S)", annotation_font_color="white")
            st.plotly_chart(style_plotly_fig(fig_fc_phys), use_container_width=True, key="sec7_phys_inv_chart")
            st.caption(
                f"**SKU:** {fc_sim_sku} | **Scale:** {fc_row['Scale Factor']:.2f}x | **Lead Time:** {fc_lt}d | "
                f"**Review Period:** {fc_rp}d | **Forecast Target Level (S):** {fc_tl:,} | **MOQ:** {fc_moq:,.0f} | "
                f"**Realized Fill Rate:** {fc_row['Realized Fill Rate %']:.2f}% | "
                f"**Expected (Bootstrap):** {fc_row['Expected Fill Rate % (Bootstrap)']:.2f}%"
            )
        else:
            st.info(f"Enter a positive **Lead Time** and **Review Period** for **{fc_sim_sku}** in the Forecasted SKU Input Table above to run the day-by-day simulation.")
