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
    "Edit parameters inline or download/re-upload the Excel template to compare Historical vs. Simulated inventory, savings, fill rates, and day-by-day behaviour."
)

REQUIRED_COLS = {"Date", "Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"}


# ---------------------------------------------------------
# Helper Functions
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

    hist_avg_inv_qty = float(daily["Closing_Balance"].clip(lower=0).mean())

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
    if protection_days <= 0 or len(daily_demand) == 0:
        return 0, 0.0, 0.0

    rng = np.random.default_rng(seed)
    n = len(daily_demand)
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
        sim_fill_rate = (1.0 - (expected_shortage / mean_demand)) * 100.0
    else:
        sim_fill_rate = 100.0

    return int(np.ceil(target)), ss, round(np.clip(sim_fill_rate, 0.0, 100.0), 2)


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
    sim_df = daily_df.copy().reset_index(drop=False)
    sim_demand = sim_df["Demand"].to_numpy(dtype=float)
    num_days = len(sim_demand)

    inventory = float(target_level) if target_level > 0 else 0.0
    pipeline_orders = []
    phys_balances = []
    daily_lost_sales = []
    new_orders = []

    for day in range(num_days):
        demand_today = sim_demand[day]

        shipment_received = 0.0
        for order in pipeline_orders.copy():
            if order[0] == day:
                shipment_received += order[1]
                pipeline_orders.remove(order)
        inventory += shipment_received

        lost_today = 0.0
        if inventory >= demand_today:
            inventory -= demand_today
        else:
            lost_today = demand_today - inventory
            inventory = 0.0

        pipeline_qty = sum(qty for _, qty in pipeline_orders)
        inv_position = inventory + pipeline_qty

        new_order = 0.0
        if review_period > 0 and day % review_period == 0:
            if inv_position < target_level:
                order_qty = target_level - inv_position
                if moq > 0 and order_qty < moq:
                    order_qty = moq
                new_order = order_qty
                pipeline_orders.append((day + lead_time, new_order))

        phys_balances.append(inventory)
        daily_lost_sales.append(lost_today)
        new_orders.append(new_order)

    sim_df["Physical Inventory"] = phys_balances
    sim_df["Daily Lost Sales"] = daily_lost_sales
    sim_df["New Order"] = new_orders
    return sim_df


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
    "Hist Fill Rate %": "{:.2f}%",
    "Simulated Fill Rate %": "{:.2f}%",
    "Hist Avg Inv (Qty)": "{:,.0f}",
    "Sim Avg Inv (Qty)": "{:,.0f}",
    "Inv Saving (Qty)": "{:,.0f}",
    "Hist Avg Inv (Value)": "{:,.0f}",
    "Sim Avg Inv (Value)": "{:,.0f}",
    "Inv Saving (Value)": "{:,.0f}",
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
    "Simulated Fill Rate %",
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
# SECTION 1: Upload SKU Files, Edit/Re-upload Template & Results (Collapsible)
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
            )

            input_mode = st.radio(
                "Choose how to update input columns:",
                ["Edit directly in table below", "Re-upload completed Excel template"],
                horizontal=True,
            )

            if input_mode == "Re-upload completed Excel template":
                filled_tpl = st.file_uploader(
                    "Upload completed `SKU_Input_Template.xlsx`",
                    type=["xlsx"],
                    key="filled_template",
                )
                if filled_tpl:
                    uploaded_inputs = pd.read_excel(filled_tpl, sheet_name=0)
                    merge_cols = ["SKU Name"] + [c for c in EDITABLE_COLS if c in uploaded_inputs.columns]
                    working_df = base_df.drop(columns=[c for c in EDITABLE_COLS if c in uploaded_inputs.columns]).merge(
                        uploaded_inputs[merge_cols], on="SKU Name", how="left"
                    )
                else:
                    working_df = base_df.copy()
            else:
                working_df = base_df.copy()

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

            # Compute Derived Policy, Simulated Inventory, Fill Rate & Savings
            final_df = edited_df.copy()
            target_levels = []
            sim_avg_inv_qty_list = []
            sim_fill_rates = []

            for _, r in final_df.iterrows():
                sku = r["SKU Name"]
                add = float(pd.to_numeric(r["Average Demand"], errors="coerce") or 0.0)
                lt = int(pd.to_numeric(r["Lead Time"], errors="coerce") or 0)
                rp = int(pd.to_numeric(r["Review Period"], errors="coerce") or 0)
                moq = float(pd.to_numeric(r["MOQ if any"], errors="coerce") or 0.0)
                sl = float(pd.to_numeric(r["Service Level"], errors="coerce") or 95.0)
                protection_days = lt + rp

                avg_order_qty = max(moq, add * rp)
                if protection_days > 0 and sku in daily_map:
                    tl, ss, sim_fr = block_bootstrap_target_ss_fillrate(
                        daily_demand=daily_map[sku],
                        protection_days=protection_days,
                        service_level_pct=sl,
                        moq=moq,
                        block_size=int(block_size),
                        n_sims=10000,
                        seed=42,
                    )
                    sim_avg_inv = ss + 0.5 * avg_order_qty
                else:
                    tl, sim_avg_inv, sim_fr = 0, 0.0, 0.0

                target_levels.append(tl)
                sim_avg_inv_qty_list.append(round(sim_avg_inv, 0))
                sim_fill_rates.append(sim_fr)

            avg_dem_arr = pd.to_numeric(final_df["Average Demand"], errors="coerce").fillna(0.0)
            rp_arr = pd.to_numeric(final_df["Review Period"], errors="coerce").fillna(0.0)
            moq_arr = pd.to_numeric(final_df["MOQ if any"], errors="coerce").fillna(0.0)
            unit_val_arr = pd.to_numeric(final_df["Unit Value"], errors="coerce").fillna(0.0)
            has_value = unit_val_arr > 0

            final_df["Suggested Review Period"] = np.where(
                (moq_arr > 0) & (avg_dem_arr > 0),
                np.ceil(moq_arr / avg_dem_arr).astype(int),
                rp_arr.astype(int),
            )
            final_df["Avg Order Size"] = np.ceil(np.maximum(moq_arr, avg_dem_arr * rp_arr)).astype(int)
            final_df["Target Level"] = target_levels
            final_df["Simulated Fill Rate %"] = sim_fill_rates
            final_df["Sim Avg Inv (Qty)"] = sim_avg_inv_qty_list

            final_df["Inv Saving (Qty)"] = (
                pd.to_numeric(final_df["Hist Avg Inv (Qty)"], errors="coerce").fillna(0.0)
                - final_df["Sim Avg Inv (Qty)"]
            ).round(0)

            final_df["Hist Avg Inv (Value)"] = np.where(
                has_value, (final_df["Hist Avg Inv (Qty)"] * unit_val_arr).round(0), np.nan
            )
            final_df["Sim Avg Inv (Value)"] = np.where(
                has_value, (final_df["Sim Avg Inv (Qty)"] * unit_val_arr).round(0), np.nan
            )
            final_df["Inv Saving (Value)"] = np.where(
                has_value, (final_df["Inv Saving (Qty)"] * unit_val_arr).round(0), np.nan
            )

            final_df["Ordering Category"] = (
                final_df["Ordering Category"]
                .fillna("")
                .astype(str)
                .str.strip()
                .replace("", "Unassigned")
            )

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
            )
    else:
        st.info("Upload one or more `.xlsx` or `.csv` files above to get started.")


# ---------------------------------------------------------
# SECTIONS 2, 3, 4 (All Collapsible)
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
        )

    # SECTION 3: Visual Impact Dashboard (Dual-Axis Saving % Line + Separate Rows)
    with st.expander("3. Visual Impact Dashboard", expanded=True):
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
            k4.metric(
                "Inv Saving (Qty)",
                f"{total_save_qty:,.0f}",
                delta=f"{save_qty_pct:.2f}% saved",
                delta_color="normal",
            )
            k5.metric("Avg Simulated Fill Rate", f"{dash_df['Simulated Fill Rate %'].mean():.2f}%")

            if dash_df["Hist Avg Inv (Value)"].notna().any():
                total_hist_val = dash_df["Hist Avg Inv (Value)"].sum()
                total_sim_val = dash_df["Sim Avg Inv (Value)"].sum()
                total_save_val = dash_df["Inv Saving (Value)"].sum()
                save_val_pct = (total_save_val / total_hist_val * 100.0) if total_hist_val > 0 else 0.0

                v1, v2, v3 = st.columns(3)
                v1.metric("Hist Avg Inv (Value)", f"{total_hist_val:,.0f}")
                v2.metric("Sim Avg Inv (Value)", f"{total_sim_val:,.0f}")
                v3.metric(
                    "Inv Saving (Value)",
                    f"{total_save_val:,.0f}",
                    delta=f"{save_val_pct:.2f}% saved",
                    delta_color="normal",
                )

            # Row 1: Average Inventory Qty (2 Bars on Left Axis + Saving % Line on Right Axis)
            st.subheader("Average Inventory: Historical vs. Simulated (Qty)")
            inv_saving_pct = np.where(
                dash_df["Hist Avg Inv (Qty)"] > 0,
                (dash_df["Inv Saving (Qty)"] / dash_df["Hist Avg Inv (Qty)"] * 100.0).round(1),
                0.0,
            )

            fig_inv = go.Figure()
            fig_inv.add_trace(go.Bar(
                x=dash_df["SKU Name"],
                y=dash_df["Hist Avg Inv (Qty)"],
                name="Hist Avg Inv (Qty)",
                marker_color="#7CC4FA",
                text=[f"{v:,.0f}" for v in dash_df["Hist Avg Inv (Qty)"]],
                textposition="outside",
                yaxis="y1",
            ))
            fig_inv.add_trace(go.Bar(
                x=dash_df["SKU Name"],
                y=dash_df["Sim Avg Inv (Qty)"],
                name="Sim Avg Inv (Qty)",
                marker_color="#0068C9",
                text=[f"{v:,.0f}" for v in dash_df["Sim Avg Inv (Qty)"]],
                textposition="outside",
                yaxis="y1",
            ))
            fig_inv.add_trace(go.Scatter(
                x=dash_df["SKU Name"],
                y=inv_saving_pct,
                name="Saving % (Hist − Sim)",
                mode="lines+markers+text",
                line=dict(color="#00CC96", width=2.5),
                marker=dict(
                    size=9,
                    color=["#00CC96" if v >= 0 else "#EF553B" for v in inv_saving_pct],
                ),
                text=[f"{v:+.1f}%" for v in inv_saving_pct],
                textposition="top center",
                yaxis="y2",
            ))
            fig_inv = style_plotly_fig(fig_inv)
            fig_inv.update_layout(
                barmode="group",
                yaxis=dict(
                    title="Avg Inventory (Units)",
                    showline=True,
                    linewidth=1,
                    linecolor="gray",
                    gridcolor="#2b2b2b",
                    rangemode="tozero",
                ),
                yaxis2=dict(
                    title="Saving (%)",
                    overlaying="y",
                    side="right",
                    showgrid=False,
                    zeroline=True,
                    zerolinecolor="#555555",
                    ticksuffix="%",
                ),
                legend=dict(
                    orientation="h",
                    yanchor="bottom",
                    y=1.02,
                    xanchor="left",
                    x=0,
                ),
            )
            st.plotly_chart(fig_inv, use_container_width=True)

            # Row 2: Fill Rate % Line Trend (Full Width, Zoomed Axis)
            min_fr = float(min(dash_df["Simulated Fill Rate %"].min(), dash_df["Hist Fill Rate %"].min()))
            zoom_floor = max(0.0, min_fr - 2.0) if min_fr < 100.0 else 95.0
            fr_y_range = [zoom_floor, 100.5]

            st.subheader("Fill Rate %: Historical vs. Simulated — Line Trend")
            fig_fr_line = go.Figure()
            fig_fr_line.add_trace(go.Scatter(
                x=dash_df["SKU Name"],
                y=dash_df["Hist Fill Rate %"],
                mode="lines+markers",
                name="Hist Fill Rate %",
                line=dict(color="#7CC4FA", width=2, dash="dash"),
                marker=dict(size=8),
            ))
            fig_fr_line.add_trace(go.Scatter(
                x=dash_df["SKU Name"],
                y=dash_df["Simulated Fill Rate %"],
                mode="lines+markers+text",
                name="Simulated Fill Rate %",
                line=dict(color="#00CC96", width=2.5),
                marker=dict(size=9),
                text=[f"{v:.2f}%" for v in dash_df["Simulated Fill Rate %"]],
                textposition="bottom center",
            ))
            fig_fr_line.update_layout(yaxis_title="Fill Rate (%)")
            st.plotly_chart(style_plotly_fig(fig_fr_line, y_range=fr_y_range), use_container_width=True)

            # Optional Row 3: Inventory Value Comparison (2 Bars + Saving % Line on Right Axis)
            if dash_df["Hist Avg Inv (Value)"].notna().any():
                st.subheader("Average Inventory Value: Historical vs. Simulated")
                val_df = dash_df.dropna(subset=["Hist Avg Inv (Value)"])
                val_saving_pct = np.where(
                    val_df["Hist Avg Inv (Value)"] > 0,
                    (val_df["Inv Saving (Value)"] / val_df["Hist Avg Inv (Value)"] * 100.0).round(1),
                    0.0,
                )

                fig_val = go.Figure()
                fig_val.add_trace(go.Bar(
                    x=val_df["SKU Name"],
                    y=val_df["Hist Avg Inv (Value)"],
                    name="Hist Avg Inv (Value)",
                    marker_color="#7CC4FA",
                    text=[f"{v:,.0f}" for v in val_df["Hist Avg Inv (Value)"]],
                    textposition="outside",
                    yaxis="y1",
                ))
                fig_val.add_trace(go.Bar(
                    x=val_df["SKU Name"],
                    y=val_df["Sim Avg Inv (Value)"],
                    name="Sim Avg Inv (Value)",
                    marker_color="#0068C9",
                    text=[f"{v:,.0f}" for v in val_df["Sim Avg Inv (Value)"]],
                    textposition="outside",
                    yaxis="y1",
                ))
                fig_val.add_trace(go.Scatter(
                    x=val_df["SKU Name"],
                    y=val_saving_pct,
                    name="Saving % (Hist − Sim)",
                    mode="lines+markers+text",
                    line=dict(color="#00CC96", width=2.5),
                    marker=dict(
                        size=9,
                        color=["#00CC96" if v >= 0 else "#EF553B" for v in val_saving_pct],
                    ),
                    text=[f"{v:+.1f}%" for v in val_saving_pct],
                    textposition="top center",
                    yaxis="y2",
                ))
                fig_val = style_plotly_fig(fig_val)
                fig_val.update_layout(
                    barmode="group",
                    yaxis=dict(
                        title="Avg Inventory Value",
                        showline=True,
                        linewidth=1,
                        linecolor="gray",
                        gridcolor="#2b2b2b",
                        rangemode="tozero",
                    ),
                    yaxis2=dict(
                        title="Saving (%)",
                        overlaying="y",
                        side="right",
                        showgrid=False,
                        zeroline=True,
                        zerolinecolor="#555555",
                        ticksuffix="%",
                    ),
                    legend=dict(
                        orientation="h",
                        yanchor="bottom",
                        y=1.02,
                        xanchor="left",
                        x=0,
                    ),
                )
                st.plotly_chart(fig_val, use_container_width=True)
            else:
                st.info("Enter a positive **Unit Value** for any SKU above to unlock the Inventory Value comparison chart.")
        else:
            st.info("Select at least one SKU to display the dashboard.")

    # SECTION 4: Physical Inventory vs Historical + Order Placement & MOQ Diagnostics
    with st.expander("4. Physical Inventory vs Historical", expanded=True):
        sim_sku_options = final_df["SKU Name"].tolist()
        if sim_sku_options:
            selected_sim_sku = st.selectbox(
                "Select an SKU to view day-by-day Physical Inventory vs. Historical simulation:",
                options=sim_sku_options,
                key="sec4_selected_sku",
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
                    lead_time=sku_lt,
                    review_period=sku_rp,
                    target_level=sku_tl,
                    moq=sku_moq,
                )

                fig_phys = go.Figure()
                fig_phys.add_trace(
                    go.Scatter(
                        x=sim_plot_df["Date"],
                        y=sim_plot_df["Closing_Balance"],
                        mode="lines",
                        name="Historical Balance",
                        line=dict(color="gray", width=2, dash="dash"),
                    )
                )
                fig_phys.add_trace(
                    go.Scatter(
                        x=sim_plot_df["Date"],
                        y=sim_plot_df["Physical Inventory"],
                        mode="lines",
                        name="Simulated Physical Inventory",
                        line=dict(color="skyblue", width=2),
                    )
                )

                reorders = sim_plot_df[sim_plot_df["New Order"] > 0]
                fig_phys.add_trace(
                    go.Scatter(
                        x=reorders["Date"],
                        y=reorders["Physical Inventory"],
                        mode="markers",
                        name="Reorder Trigger",
                        marker=dict(color="green", symbol="triangle-up", size=10),
                    )
                )

                actual_stockouts = sim_plot_df[sim_plot_df["Daily Lost Sales"] > 0]
                fig_phys.add_trace(
                    go.Scatter(
                        x=actual_stockouts["Date"],
                        y=actual_stockouts["Physical Inventory"],
                        mode="markers",
                        name="Lost Sale (Stockout)",
                        marker=dict(color="red", symbol="triangle-up", size=10),
                    )
                )

                fig_phys.add_hline(
                    y=sku_tl,
                    line_dash="dash",
                    line_color="gray",
                    annotation_text="Target Level (S)",
                    annotation_font_color="white",
                )

                fig_phys = style_plotly_fig(fig_phys)
                st.plotly_chart(fig_phys, use_container_width=True)
                st.caption(
                    f"**SKU:** {selected_sim_sku} | **Lead Time:** {sku_lt}d | **Review Period:** {sku_rp}d | "
                    f"**Target Level (S):** {sku_tl:,} | **MOQ:** {sku_moq:,.0f}"
                )

                # Order Placement & MOQ Diagnostics (Simulated Case)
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
                fig_orders.add_trace(
                    go.Scatter(
                        x=sim_plot_df["Date"],
                        y=sim_plot_df["New Order"],
                        mode="lines",
                        name="Order Quantity",
                        line=dict(color="#00CC96", width=2),
                    )
                )
                if total_orders > 0:
                    fig_orders.add_trace(
                        go.Scatter(
                            x=orders_placed["Date"],
                            y=orders_placed["New Order"],
                            mode="markers",
                            name="Order Placed",
                            marker=dict(color="#00CC96", size=8),
                        )
                    )

                fig_orders = style_plotly_fig(fig_orders)
                fig_orders.update_layout(
                    title=dict(text="Replenishment Order Sizes Over Time", x=0.01, font=dict(size=16)),
                    xaxis_title="Date",
                    yaxis_title="Order Quantity",
                    legend=dict(
                        orientation="h",
                        yanchor="bottom",
                        y=1.02,
                        xanchor="right",
                        x=1,
                    ),
                )
                st.plotly_chart(fig_orders, use_container_width=True)
            else:
                st.info(
                    f"Enter a positive **Lead Time** and **Review Period** for **{selected_sim_sku}** "
                    "in Section 1 to generate the day-by-day simulation chart."
                )
