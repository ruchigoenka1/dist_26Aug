import io
import numpy as np
import pandas as pd
import streamlit as st
from scipy.stats import norm
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.worksheet.datavalidation import DataValidation

st.set_page_config(page_title="SKU Demand Mapping & Policy Builder", layout="wide")
st.title("SKU Demand Mapping & Inventory Policy Builder")
st.caption(
    "Step 1: Upload raw SKU sheets to auto-calculate demand metrics and download an editable Excel template. "
    "Step 2: Fill the remaining parameters (inline or via Excel re-upload) to derive Service Level, Policy, SS & ROP."
)

# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------
REQUIRED_COLS = {"Date", "Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"}

def analyze_sku_sheet(df: pd.DataFrame, sku_name: str) -> dict:
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"]).sort_values("Date")

    for col in ["Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    # Collapse duplicate dates if any
    daily = df.groupby("Date", as_index=False).agg(
        Opening_Balance=("Opening Balance", "first"),
        Demand=("Demand/Sales", "sum"),
        Receiving=("Receiving", "sum"),
        Closing_Balance=("Closing Balance", "last"),
    )

    # Reindex to continuous calendar days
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
    add_raw = total_demand / total_days if total_days > 0 else 0.0
    add_unconstrained = total_demand / in_stock_days

    # Demand Variation & Intermittency (using positive demand days for CV2 / Syntetos-Boylan)
    in_stock_demand = daily.loc[~daily["Is_Stockout"], "Demand"]
    std_daily = float(in_stock_demand.std(ddof=1)) if len(in_stock_demand) > 1 else 0.0
    cv_daily = (std_daily / add_unconstrained) if add_unconstrained > 0 else 0.0

    nonzero_demand = daily.loc[daily["Demand"] > 0, "Demand"]
    demand_days = len(nonzero_demand)
    adi = (total_days / demand_days) if demand_days > 0 else float(total_days)

    cv2 = ((nonzero_demand.std(ddof=1) / nonzero_demand.mean()) ** 2) if demand_days > 1 else 0.0

    # Syntetos-Boylan Demand Pattern Classification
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

    return {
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

        # Add Excel dropdown validations for key categorical columns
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


def derive_policy(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()

    # Numeric coercion for safe calculation
    num_cols = [
        "Total Demand", "Average Daily Demand", "Daily Demand Std Dev",
        "Demand CV (All Days)", "ADI (Days/Order)", "Unit Cost", "Gross Margin %",
        "Lead Time (Days)", "Lead Time Variation (Days)", "MOQ", "Order Multiple",
        "Shelf Life (Days)", "Supplier OTIF %"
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
        basis = "Volume (enter Unit Cost for true Value ABC)"

    total_val = out["Annualized Value"].sum()
    out["Value Contribution %"] = np.where(total_val > 0, (out["Annualized Value"] / total_val) * 100, 0.0)
    out = out.sort_values("Value Contribution %", ascending=False)
    cum_pct = out["Value Contribution %"].cumsum()
    out["ABC Class"] = np.where(cum_pct <= 80, "A", np.where(cum_pct <= 95, "B", "C"))
    out["ABC Basis"] = basis

    # 2. XYZ Classification (based on Demand CV)
    out["XYZ Class"] = np.where(
        out["Demand CV (All Days)"] < 0.5, "X",
        np.where(out["Demand CV (All Days)"] <= 1.0, "Y", "Z")
    )

    # 3. Target Service Level Matrix (Criticality x ABC Class)
    sl_matrix = {
        ("Vital", "A"): 0.99, ("Vital", "B"): 0.98, ("Vital", "C"): 0.95,
        ("Essential", "A"): 0.97, ("Essential", "B"): 0.95, ("Essential", "C"): 0.90,
        ("Desirable", "A"): 0.92, ("Desirable", "B"): 0.88, ("Desirable", "C"): 0.85,
    }

    def get_sl(row):
        if str(row.get("Lifecycle Stage", "")).strip() == "Phase-out/EOL":
            return 0.0
        crit = str(row.get("Criticality", "Essential")).strip()
        abc = row["ABC Class"]
        return sl_matrix.get((crit, abc), 0.95)

    out["Target Service Level %"] = out.apply(get_sl, axis=1) * 100

    # 4. Recommended Inventory Policy
    def get_policy(row):
        lifecycle = str(row.get("Lifecycle Stage", "Active"))
        pattern = str(row.get("Demand Pattern", "Smooth"))
        abc = row["ABC Class"]
        crit = str(row.get("Criticality", "Essential"))

        if lifecycle == "Phase-out/EOL":
            return "No Replenishment (Run-out)"
        if lifecycle == "New Launch":
            return "Manual / Short-Review (R, S)"
        if pattern in ("Lumpy", "Intermittent") and crit == "Desirable":
            return "Make-to-Order / On-Demand"
        if abc == "A" or crit == "Vital":
            return "Continuous Review (s, Q)"
        return "Periodic Review (R, S)"

    out["Recommended Policy"] = out.apply(get_policy, axis=1)

    # 5. Safety Stock & Reorder Point
    lt = out["Lead Time (Days)"].fillna(0)
    lt_std = out["Lead Time Variation (Days)"].fillna(0)
    add = out["Average Daily Demand"].fillna(0)
    d_std = out["Daily Demand Std Dev"].fillna(0)

    z = out["Target Service Level %"].apply(lambda p: norm.ppf(p / 100.0) if 0 < p < 100 else 0.0)
    out["Z-Score"] = z.round(2)

    ss = z * np.sqrt(lt * (d_std ** 2) + (add ** 2) * (lt_std ** 2))
    out["Safety Stock (Units)"] = np.ceil(ss).fillna(0).astype(int)
    out["Reorder Point (ROP)"] = np.ceil(add * lt + ss).fillna(0).astype(int)

    # 6. Shelf Life Risk Flag
    moq = out["MOQ"].fillna(0)
    shelf_life = out["Shelf Life (Days)"]
    days_of_cover_at_order = np.where(add > 0, (out["Safety Stock (Units)"] + moq) / add, 0)
    out["Shelf Life Risk"] = np.where(
        shelf_life.notna() & (shelf_life > 0) & (days_of_cover_at_order > shelf_life * 0.7),
        "HIGH (Check MOQ vs Shelf Life)",
        "OK",
    )

    out["Value Contribution %"] = out["Value Contribution %"].round(2)
    out["Annualized Value"] = out["Annualized Value"].round(0)
    return out.sort_values("SKU Name").reset_index(drop=True)


# ---------------------------------------------------------
# SECTION 1: Upload Multiple SKU Sheets & Export Template
# ---------------------------------------------------------
st.header("1. Upload SKU Data & Download Input Template")

uploaded_files = st.file_uploader(
    "Upload one or more Excel files (.xlsx) — each sheet should represent one SKU",
    type=["xlsx"],
    accept_multiple_files=True,
)

if uploaded_files:
    summary_rows = []
    skipped_sheets = []

    for f in uploaded_files:
        xls = pd.ExcelFile(f)
        for sheet_name in xls.sheet_names:
            df_sheet = pd.read_excel(xls, sheet_name=sheet_name)
            if REQUIRED_COLS.issubset(set(df_sheet.columns)):
                summary_rows.append(analyze_sku_sheet(df_sheet, sheet_name))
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
st.header("2. Derive Inventory Policy, Service Level & Parameters")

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
    policy_df = derive_policy(input_df)

    st.subheader("Derived Policy, Service Level & Replenishment Parameters")
    display_cols = [
        "SKU Name", "ABC Class", "XYZ Class", "Demand Pattern", "Value Contribution %",
        "Criticality", "Lifecycle Stage", "Target Service Level %",
        "Recommended Policy", "Safety Stock (Units)", "Reorder Point (ROP)",
        "MOQ", "Shelf Life Risk",
    ]
    available_display = [c for c in display_cols if c in policy_df.columns]
    st.dataframe(policy_df[available_display], use_container_width=True, hide_index=True)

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
