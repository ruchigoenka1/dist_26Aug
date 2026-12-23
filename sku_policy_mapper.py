import io
import numpy as np
import pandas as pd
import streamlit as st
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

st.set_page_config(page_title="SKU Demand Mapping & Policy Builder", layout="wide")
st.title("SKU Demand Mapping & Inventory Policy Builder")
st.caption(
    "Step 1: Upload raw SKU sheets to auto-calculate demand metrics and download an editable Excel template. "
    "Step 2: Fill the remaining parameters to derive Policy, Service Level, Block-Bootstrapped SS/ROP, Min-Max, and Working Capital Inflection Points."
)

REQUIRED_COLS = {"Date", "Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"}

SL_MATRIX = {
    ("Vital", "A"): 0.99,     ("Vital", "B"): 0.98,     ("Vital", "C"): 0.95,
    ("Essential", "A"): 0.97, ("Essential", "B"): 0.95, ("Essential", "C"): 0.90,
    ("Desirable", "A"): 0.92, ("Desirable", "B"): 0.88, ("Desirable", "C"): 0.85,
}

NO_STOCK_POLICIES = {
    "Purchase Against Order (MTO)",
    "No Replenishment (Run-out)",
}


# ---------------------------------------------------------
# Helper Functions: Data Processing & Excel Export
# ---------------------------------------------------------
def analyze_sku_sheet(df: pd.DataFrame, sku_name: str) -> tuple[dict, np.ndarray]:
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"]).sort_values("Date")

    for col in ["Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    daily = df.groupby("Date", as_index=False).agg(
        Opening_Balance=("Opening Balance", "first"),
        Demand=("Demand/Sales", "sum"),
        Receiving=("Receiving", "sum"),
        Closing_Balance=("Closing Balance", "last"),
    )

    # Reindex to continuous calendar days so gaps are treated as 0 demand
    min_date, max_date = daily["Date"].min(), daily["Date"].max()
    full_idx = pd.date_range(min_date, max_date, freq="D")
    daily = daily.set_index("Date").reindex(full_idx)
    daily.index.name = "Date"

    daily["Demand"] = daily["Demand"].fillna(0.0)
    daily["Receiving"] = daily["Receiving"].fillna(0.0)
    daily["Closing_Balance"] = daily["Closing_Balance"].ffill().fillna(0.0)
    daily["Is_Stockout"] = daily["Closing_Balance"] <= 0

    total_days = len(daily)
    stockout_days = int(daily["Is_Stockout"].sum())
    in_stock_days = max(total_days - stockout_days, 1)

    total_demand = float(daily["Demand"].sum())
    add_unconstrained = total_demand / in_stock_days

    in_stock_series = daily.loc[~daily["Is_Stockout"], "Demand"].to_numpy(dtype=float)
    std_daily = float(np.std(in_stock_series, ddof=1)) if len(in_stock_series) > 1 else 0.0
    cv_daily = (std_daily / add_unconstrained) if add_unconstrained > 0 else 0.0

    nonzero_demand = daily.loc[daily["Demand"] > 0, "Demand"]
    demand_days = len(nonzero_demand)
    adi = (total_days / demand_days) if demand_days > 0 else float(total_days)
    cv2 = ((nonzero_demand.std(ddof=1) / nonzero_demand.mean()) ** 2) if demand_days > 1 else 0.0

    # Syntetos-Boylan demand pattern
    if demand_days == 0:
        pattern = "No Demand"
    elif adi < 1.32 and cv2 < 0.49:
        pattern = "Smooth"
    elif adi < 1.32 and cv2 >= 0.49:
        pattern = "Erratic"
    elif adi >= 1.32 and cv2 < 0.49:
        pattern = "Intermittent"
    else:
        pattern = "Lumpy"

    receipts = daily.loc[daily["Receiving"] > 0, "Receiving"]
    avg_receipt_qty = float(receipts.mean()) if len(receipts) > 0 else 0.0
    receipt_count = int(len(receipts))

    summary = {
        "SKU Name": sku_name,
        "Start Date": min_date.date(),
        "End Date": max_date.date(),
        "Calendar Days": total_days,
        "Total Demand": round(total_demand, 2),
        "Average Daily Demand": round(add_unconstrained, 2),
        "Daily Demand Std Dev": round(std_daily, 2),
        "Demand CV (All Days)": round(cv_daily, 2),
        "ADI (Days/Order)": round(adi, 2),
        "CV² (Order Sizes)": round(cv2, 2),
        "Demand Pattern": pattern,
        "Stockout Days": stockout_days,
        "Receipt Count": receipt_count,
        "Avg Receipt Qty": round(avg_receipt_qty, 0),
        # --- User-fillable columns ---
        "Unit Cost": np.nan,
        "Gross Margin %": np.nan,
        "Lead Time (Days)": np.nan,
        "Lead Time Variation (Days)": np.nan,
        "MOQ": np.nan,
        "Order Multiple": np.nan,
        "Shelf Life (Days)": np.nan,
        "Supplier OTIF %": np.nan,
        "Criticality": "Essential",
        "Lifecycle Stage": "Active",
        "Seasonality Flag": "Steady",
        "Ordered With / Group": "",
        "Promo / One-Off Notes": "",
    }
    return summary, in_stock_series


def build_excel_template(df: pd.DataFrame) -> bytes:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="SKU_Master_Input")
        ws = writer.sheets["SKU_Master_Input"]

        calc_fill = PatternFill(start_color="E8F1F8", end_color="E8F1F8", fill_type="solid")
        input_fill = PatternFill(start_color="FFF4CC", end_color="FFF4CC", fill_type="solid")
        bold_font = Font(bold=True)

        user_cols = {
            "Unit Cost", "Gross Margin %", "Lead Time (Days)", "Lead Time Variation (Days)",
            "MOQ", "Order Multiple", "Shelf Life (Days)", "Supplier OTIF %",
            "Criticality", "Lifecycle Stage", "Seasonality Flag",
            "Ordered With / Group", "Promo / One-Off Notes",
        }

        for col_idx, col_name in enumerate(df.columns, start=1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = bold_font
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
            cell.fill = input_fill if col_name in user_cols else calc_fill
            ws.column_dimensions[cell.column_letter].width = max(16, len(col_name) + 3)

        max_row = len(df) + 1
        validations = {
            "Criticality": '"Vital,Essential,Desirable"',
            "Lifecycle Stage": '"New Launch,Active,Mature,Phase-out/EOL"',
            "Seasonality Flag": '"Steady,Peak Q4,Seasonal,Declining"',
        }
        col_map = {name: ws.cell(row=1, column=i).column_letter for i, name in enumerate(df.columns, start=1)}
        for col_name, formula in validations.items():
            if col_name in col_map:
                dv = DataValidation(type="list", formula1=formula, allow_blank=True)
                ws.add_data_validation(dv)
                dv.add(f"{col_map[col_name]}2:{col_map[col_name]}{max_row}")

        ws.freeze_panes = "B2"

    return output.getvalue()


# ---------------------------------------------------------
# Helper Functions: Block Bootstrap & Empirical Inflection
# ---------------------------------------------------------
def block_bootstrap_lt_demand(
    daily_demand: np.ndarray,
    lead_time_mean: float,
    lead_time_std: float = 0.0,
    block_size: int = 7,
    n_sims: int = 10000,
    seed: int = 42,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = len(daily_demand)
    lt_mean_int = max(1, int(round(lead_time_mean)))

    if n == 0:
        return np.zeros(n_sims, dtype=float)

    b = max(1, min(block_size, n))

    if lead_time_std > 0:
        lt_draws = np.round(
            rng.normal(loc=lead_time_mean, scale=lead_time_std, size=n_sims)
        ).astype(int)
        lt_draws = np.clip(lt_draws, 1, max(lt_mean_int * 3, 1))
        max_lt = int(lt_draws.max())
    else:
        lt_draws = np.full(n_sims, lt_mean_int, dtype=int)
        max_lt = lt_mean_int

    n_blocks = int(np.ceil(max_lt / b))
    max_start = n - b
    starts = rng.integers(0, max_start + 1, size=(n_sims, n_blocks))

    offsets = np.arange(b)
    idx = (starts[:, :, None] + offsets[None, None, :]).reshape(n_sims, -1)[:, :max_lt]
    sim_daily = daily_demand[idx]

    if lead_time_std > 0:
        day_mask = np.arange(max_lt)[None, :] < lt_draws[:, None]
        sim_daily = sim_daily * day_mask

    return sim_daily.sum(axis=1)


def compute_empirical_inflection(
    lt_sims: np.ndarray,
    unit_cost: float,
    target_sl_pct: float,
    slope_multiplier: float = 1.75,
) -> dict:
    mean_lt_demand = float(lt_sims.mean())

    target_rop = float(np.percentile(lt_sims, target_sl_pct))
    target_ss = max(0.0, target_rop - mean_lt_demand)

    p90 = float(np.percentile(lt_sims, 90))
    p95 = float(np.percentile(lt_sims, 95))
    p98 = float(np.percentile(lt_sims, 98))
    p99 = float(np.percentile(lt_sims, 99))

    wc_90_95 = max(0.0, p95 - p90) * unit_cost
    wc_95_98 = max(0.0, p98 - p95) * unit_cost
    wc_98_99 = max(0.0, p99 - p98) * unit_cost

    p_hi = float(np.percentile(lt_sims, min(target_sl_pct + 0.5, 99.9)))
    p_lo = float(np.percentile(lt_sims, max(target_sl_pct - 0.5, 50.0)))
    marginal_wc_1pct = max(0.0, p_hi - p_lo) * unit_cost

    sl_grid = np.arange(80, 100, 1)
    rop_grid = np.percentile(lt_sims, sl_grid)
    wc_grid = np.maximum(0.0, rop_grid - mean_lt_demand) * unit_cost
    deltas = np.diff(wc_grid)

    base_slice = deltas[:6]
    nonzero_base = base_slice[base_slice > 0]
    base_slope = (
        float(np.median(nonzero_base))
        if len(nonzero_base) > 0
        else (float(np.median(deltas[deltas > 0])) if np.any(deltas > 0) else 0.0)
    )

    inflection_sl = 95
    if base_slope > 0:
        steep_idx = np.where(deltas >= base_slope * slope_multiplier)[0]
        if len(steep_idx) > 0:
            inflection_sl = int(sl_grid[steep_idx[0] + 1])

    return {
        "rop": int(np.ceil(target_rop)),
        "ss": int(np.ceil(target_ss)),
        "wc_90_95": round(wc_90_95, 0),
        "wc_95_98": round(wc_95_98, 0),
        "wc_98_99": round(wc_98_99, 0),
        "marginal_wc_1pct": round(marginal_wc_1pct, 0),
        "inflection_sl": inflection_sl,
        "sl_grid": sl_grid,
        "wc_grid": wc_grid,
    }


def derive_policy(
    df: pd.DataFrame,
    daily_map: dict[str, np.ndarray],
    high_adi_threshold: float = 10.0,
    min_max_cycle_days: float = 15.0,
    block_size: int = 7,
    n_sims: int = 10000,
    seed: int = 42,
) -> tuple[pd.DataFrame, dict]:
    out = df.copy()

    num_cols = [
        "Total Demand", "Average Daily Demand", "Daily Demand Std Dev",
        "Demand CV (All Days)", "ADI (Days/Order)", "Unit Cost", "Gross Margin %",
        "Lead Time (Days)", "Lead Time Variation (Days)", "MOQ", "Order Multiple",
        "Shelf Life (Days)", "Supplier OTIF %",
    ]
    for c in num_cols:
        if c in out.columns:
            out[c] = pd.to_numeric(out[c], errors="coerce")

    # 1. Value Contribution & ABC Classification
    if out["Unit Cost"].notna().all() and (out["Unit Cost"] > 0).any():
        out["Annualized Value"] = out["Average Daily Demand"] * 365 * out["Unit Cost"]
        basis = "Value"
    else:
        out["Annualized Value"] = out["Average Daily Demand"] * 365
        basis = "Volume (enter Unit Cost for Value ABC)"

    total_val = out["Annualized Value"].sum()
    out["Value Contribution %"] = np.where(total_val > 0, (out["Annualized Value"] / total_val) * 100, 0.0)
    out = out.sort_values("Value Contribution %", ascending=False)
    cum_pct = out["Value Contribution %"].cumsum()
    out["ABC Class"] = np.where(cum_pct <= 80, "A", np.where(cum_pct <= 95, "B", "C"))
    out["ABC Basis"] = basis

    # 2. XYZ Classification
    out["XYZ Class"] = np.where(
        out["Demand CV (All Days)"] < 0.5, "X",
        np.where(out["Demand CV (All Days)"] <= 1.0, "Y", "Z")
    )

    # 3. Recommended Policy (with BZ/CZ High-ADI MTO & Min-Max)
    def get_policy(row):
        lifecycle = str(row.get("Lifecycle Stage", "Active")).strip()
        abc = row["ABC Class"]
        xyz = row["XYZ Class"]
        crit = str(row.get("Criticality", "Essential")).strip()
        adi = float(row.get("ADI (Days/Order)", 0) or 0)

        if lifecycle == "Phase-out/EOL":
            return "No Replenishment (Run-out)"
        if abc in ("B", "C") and xyz == "Z" and crit not in ("Vital", "Essential") and adi >= high_adi_threshold:
            return "Purchase Against Order (MTO)"
        if lifecycle == "New Launch":
            return "Min-Max (s, S) — Manual Review"
        if abc == "A" or crit == "Vital":
            return "Continuous Review (s, Q)"
        if abc in ("B", "C") and xyz in ("X", "Y"):
            return "Min-Max (s, S)"
        return "Periodic Review (R, S)"

    out["Recommended Policy"] = out.apply(get_policy, axis=1)

    # 4. Target Service Level % (N/A for MTO and EOL)
    def get_sl(row):
        if row["Recommended Policy"] in NO_STOCK_POLICIES:
            return np.nan
        crit = str(row.get("Criticality", "Essential")).strip()
        return SL_MATRIX.get((crit, row["ABC Class"]), 0.95) * 100

    out["Target Service Level %"] = out.apply(get_sl, axis=1)

    # Diagnostic warnings so users know immediately if inputs are missing
    if out["Lead Time (Days)"].isna().all() or (out["Lead Time (Days)"].fillna(0) <= 0).all():
        st.warning("Enter a positive value in **Lead Time (Days)** to calculate Safety Stock, ROP, and Working Capital jumps.")

    if not daily_map:
        st.warning("Daily demand history not found in session. Please upload the raw SKU workbook(s) in **Section 1** first so Block Bootstrapping can run.")

    # 5. Block-Bootstrapped SS, ROP, Min-Max & Empirical Inflection
    sim_curves = {}
    ss_list, rop_list, inf_list = [], [], []
    wc90_95_list, wc95_98_list, wc98_99_list, marg_list = [], [], [], []

    for _, row in out.iterrows():
        sku = row["SKU Name"]
        policy = row["Recommended Policy"]
        target_sl = row["Target Service Level %"]
        lt_val = float(row["Lead Time (Days)"] or 0) if pd.notna(row["Lead Time (Days)"]) else 0.0
        lt_std_val = float(row["Lead Time Variation (Days)"] or 0) if pd.notna(row["Lead Time Variation (Days)"]) else 0.0
        cost_val = float(row["Unit Cost"]) if pd.notna(row["Unit Cost"]) and row["Unit Cost"] > 0 else 1.0

        if (
            policy in NO_STOCK_POLICIES
            or pd.isna(target_sl)
            or lt_val <= 0
            or sku not in daily_map
        ):
            ss_list.append(0)
            rop_list.append(0)
            inf_list.append(np.nan)
            wc90_95_list.append(0)
            wc95_98_list.append(0)
            wc98_99_list.append(0)
            marg_list.append(0)
            continue

        lt_sims = block_bootstrap_lt_demand(
            daily_demand=daily_map[sku],
            lead_time_mean=lt_val,
            lead_time_std=lt_std_val,
            block_size=block_size,
            n_sims=n_sims,
            seed=seed,
        )
        res = compute_empirical_inflection(
            lt_sims=lt_sims,
            unit_cost=cost_val,
            target_sl_pct=float(target_sl),
        )
        sim_curves[sku] = (res["sl_grid"], res["wc_grid"])

        ss_list.append(res["ss"])
        rop_list.append(res["rop"])
        inf_list.append(res["inflection_sl"])
        wc90_95_list.append(res["wc_90_95"])
        wc95_98_list.append(res["wc_95_98"])
        wc98_99_list.append(res["wc_98_99"])
        marg_list.append(res["marginal_wc_1pct"])

    out["Safety Stock (Units)"] = ss_list
    out["Reorder Point (ROP)"] = rop_list
    out["Inflection SL %"] = inf_list
    out["WC Jump 90→95%"] = wc90_95_list
    out["WC Jump 95→98%"] = wc95_98_list
    out["WC Jump 98→99%"] = wc98_99_list
    out["Marginal WC / +1% SL"] = marg_list

    # Min-Max Parameters
    add = out["Average Daily Demand"].fillna(0)
    moq = out["MOQ"].fillna(0)
    no_stock_mask = out["Recommended Policy"].isin(NO_STOCK_POLICIES)
    cycle_qty = np.maximum(moq, add * min_max_cycle_days)

    out["Min (s)"] = out["Reorder Point (ROP)"]
    out["Max (S)"] = np.where(no_stock_mask, 0, np.ceil(out["Reorder Point (ROP)"] + cycle_qty)).astype(int)

    # Flags
    out["Capital Risk Flag"] = np.where(
        no_stock_mask,
        "N/A (MTO/EOL)",
        np.where(
            (out["XYZ Class"].isin(["Y", "Z"]))
            & out["Inflection SL %"].notna()
            & (out["Target Service Level %"] > out["Inflection SL %"]),
            "⚠️ Above Inflection (Steep WC)",
            "OK",
        ),
    )

    shelf_life = out["Shelf Life (Days)"]
    days_of_cover_at_order = np.where(add > 0, (out["Safety Stock (Units)"] + moq) / add, 0)
    out["Shelf Life Risk"] = np.where(
        no_stock_mask,
        "N/A (MTO/EOL)",
        np.where(
            shelf_life.notna() & (shelf_life > 0) & (days_of_cover_at_order > shelf_life * 0.7),
            "HIGH (Check MOQ vs Shelf Life)",
            "OK",
        ),
    )

    out["Value Contribution %"] = out["Value Contribution %"].round(2)
    out["Annualized Value"] = out["Annualized Value"].round(0)
    return out.sort_values("SKU Name").reset_index(drop=True), sim_curves


# ---------------------------------------------------------
# SECTION 1: Upload Multiple SKU Sheets & Export Template
# ---------------------------------------------------------
st.header("1. Upload SKU Data & Download Input Template")

uploaded_files = st.file_uploader(
    "Upload one or more Excel files (.xlsx) — each sheet should represent one SKU",
    type=["xlsx"],
    accept_multiple_files=True,
)

if "daily_demand_map" not in st.session_state:
    st.session_state["daily_demand_map"] = {}

if uploaded_files:
    summary_rows = []
    skipped_sheets = []

    for f in uploaded_files:
        xls = pd.ExcelFile(f)
        for sheet_name in xls.sheet_names:
            df_sheet = pd.read_excel(xls, sheet_name=sheet_name)
            if REQUIRED_COLS.issubset(set(df_sheet.columns)):
                summary, daily_series = analyze_sku_sheet(df_sheet, sheet_name)
                summary_rows.append(summary)
                st.session_state["daily_demand_map"][sheet_name] = daily_series
            else:
                skipped_sheets.append(f"{f.name} → {sheet_name}")

    if skipped_sheets:
        st.warning(f"Skipped sheets missing required columns: {', '.join(skipped_sheets)}")

    if summary_rows:
        master_df = pd.DataFrame(summary_rows)
        st.session_state["master_df"] = master_df

        st.subheader("Auto-Calculated Metrics + Editable Columns")
        st.dataframe(master_df, use_container_width=True, hide_index=True)

        excel_bytes = build_excel_template(master_df)
        st.download_button(
            label="📥 Download Excel Template (Fill Yellow Columns)",
            data=excel_bytes,
            file_name="SKU_Mapping_Input_Template.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
else:
    st.info("Upload your Excel workbook(s) (e.g., `Inventory_app_format_L1.xlsx`) to begin.")

st.divider()

# ---------------------------------------------------------
# SECTION 2: Fill Parameters & Derive Policy
# ---------------------------------------------------------
st.header("2. Derive Inventory Policy, Service Level & Inflection Point")

c1, c2, c3 = st.columns(3)
with c1:
    high_adi_threshold = st.number_input(
        "High ADI Threshold (Days/Order) for BZ/CZ MTO",
        min_value=2.0, max_value=90.0, value=10.0, step=1.0,
    )
with c2:
    min_max_cycle_days = st.number_input(
        "Order Cycle Days (for Max 'S')",
        min_value=1.0, max_value=90.0, value=15.0, step=1.0,
    )
with c3:
    block_size = st.number_input(
        "Block Size (Days) — 10,000 Sims (seed=42)",
        min_value=1, max_value=30, value=7, step=1,
    )

source_mode = st.radio(
    "Choose how to provide the additional SKU inputs:",
    ["Edit directly in table below", "Re-upload completed Excel template"],
    horizontal=True,
)

input_df = None
if source_mode == "Re-upload completed Excel template":
    filled_file = st.file_uploader("Upload completed `SKU_Mapping_Input_Template.xlsx`", type=["xlsx"], key="filled")
    if filled_file:
        input_df = pd.read_excel(filled_file, sheet_name=0)
else:
    if "master_df" in st.session_state:
        st.caption("Edit the input columns below (`Unit Cost`, `Lead Time (Days)`, `Criticality`, `MOQ`, etc.):")
        input_df = st.data_editor(
            st.session_state["master_df"],
            use_container_width=True,
            hide_index=True,
            column_config={
                "Criticality": st.column_config.SelectboxColumn(options=["Vital", "Essential", "Desirable"]),
                "Lifecycle Stage": st.column_config.SelectboxColumn(options=["New Launch", "Active", "Mature", "Phase-out/EOL"]),
                "Seasonality Flag": st.column_config.SelectboxColumn(options=["Steady", "Peak Q4", "Seasonal", "Declining"]),
            },
        )
    else:
        st.info("Upload raw SKU files in Section 1 first, or switch to 'Re-upload completed Excel template'.")

if input_df is not None and not input_df.empty:
    policy_df, sim_curves = derive_policy(
        df=input_df,
        daily_map=st.session_state.get("daily_demand_map", {}),
        high_adi_threshold=high_adi_threshold,
        min_max_cycle_days=min_max_cycle_days,
        block_size=int(block_size),
        n_sims=10000,
        seed=42,
    )

    st.subheader("Derived Policy, Parameters & Inflection Diagnostics")
    display_cols = [
        "SKU Name", "ABC Class", "XYZ Class", "ADI (Days/Order)", "Demand Pattern",
        "Criticality", "Target Service Level %", "Recommended Policy",
        "Safety Stock (Units)", "Min (s)", "Max (S)", "Inflection SL %",
        "WC Jump 90→95%", "WC Jump 95→98%", "WC Jump 98→99%", "Marginal WC / +1% SL",
        "Capital Risk Flag", "Shelf Life Risk",
    ]
    available_display = [c for c in display_cols if c in policy_df.columns]
    st.dataframe(policy_df[available_display], use_container_width=True, hide_index=True)

    # Interactive Inflection Curve Explorer
    st.subheader("Service Level vs. Working Capital Curve (Empirical Block Bootstrap)")
    selected_sku = st.selectbox("Select SKU to inspect curve:", policy_df["SKU Name"].tolist())
    sel_row = policy_df[policy_df["SKU Name"] == selected_sku].iloc[0]

    if selected_sku in sim_curves:
        sl_grid, wc_grid = sim_curves[selected_sku]
        chart_df = pd.DataFrame({
            "Service Level %": sl_grid,
            "Safety Stock Working Capital": wc_grid.round(0),
        }).set_index("Service Level %")
        st.line_chart(chart_df)
        st.caption(
            f"**Policy:** {sel_row['Recommended Policy']} | "
            f"**Target SL:** {sel_row['Target Service Level %']:.0f}% | "
            f"**Inflection SL:** {sel_row['Inflection SL %']:.0f}% | "
            f"**Marginal WC / +1% SL:** {sel_row['Marginal WC / +1% SL']:,.0f}"
        )
    else:
        st.info(
            f"No working capital curve available for **{selected_sku}** "
            f"(Policy: **{sel_row['Recommended Policy']}**, or enter a positive `Lead Time (Days)` and upload raw daily data in Section 1)."
        )

    # Export Final Policy Report
    report_io = io.BytesIO()
    with pd.ExcelWriter(report_io, engine="openpyxl") as writer:
        policy_df.to_excel(writer, index=False, sheet_name="Policy_Recommendations")
    st.download_button(
        label="📥 Download Final Policy & Parameters (.xlsx)",
        data=report_io.getvalue(),
        file_name="SKU_Policy_Recommendations.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
