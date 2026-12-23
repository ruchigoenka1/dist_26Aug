import io
import os
import numpy as np
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Participant SKU Ordering & Target Level Tool", layout="wide")
st.title("SKU Demand Summary & Ordering Together Planner")
st.caption(
    "Upload one file per SKU (Excel or CSV). The SKU Name is picked automatically from the file name. "
    "Edit Lead Time, Review Period, MOQ, Ordering Category, and Service Level to calculate Target Levels, Avg Order Size, and Suggested Review Period."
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


def extract_sku_metrics(df: pd.DataFrame, sku_name: str) -> tuple[dict, np.ndarray]:
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"]).sort_values("Date")

    for col in ["Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    daily = df.groupby("Date", as_index=False).agg(
        Demand=("Demand/Sales", "sum"),
        Closing_Balance=("Closing Balance", "last"),
    )

    # Reindex to continuous calendar days so non-transaction days count as 0 demand
    full_idx = pd.date_range(daily["Date"].min(), daily["Date"].max(), freq="D")
    daily = daily.set_index("Date").reindex(full_idx)
    daily.index.name = "Date"
    daily["Demand"] = daily["Demand"].fillna(0.0)
    daily["Closing_Balance"] = daily["Closing_Balance"].ffill().fillna(0.0)
    daily["Is_Stockout"] = daily["Closing_Balance"] <= 0

    in_stock_series = daily.loc[~daily["Is_Stockout"], "Demand"].to_numpy(dtype=float)
    total_demand = float(daily["Demand"].sum())
    in_stock_days = max(len(in_stock_series), 1)

    avg_demand = total_demand / in_stock_days
    std_demand = float(np.std(in_stock_series, ddof=1)) if len(in_stock_series) > 1 else 0.0
    cov = (std_demand / avg_demand) if avg_demand > 0 else 0.0

    row = {
        "SKU Name": sku_name,
        "Average Demand": round(avg_demand, 2),
        "CoV": round(cov, 2),
        "_total_demand": total_demand,  # Internal helper for Value Contrib
        "Lead Time": 0,
        "Review Period": 0,
        "MOQ if any": 0,
        "Suggested Review Period": 0,
        "Avg Order Size": 0,
        "Ordering Category": "",
        "Service Level": 95.0,
        "Target Level": 0,
    }
    return row, in_stock_series


def block_bootstrap_target_level(
    daily_demand: np.ndarray,
    protection_days: int,
    service_level_pct: float,
    moq: float = 0.0,
    block_size: int = 7,
    n_sims: int = 10000,
    seed: int = 42,
) -> int:
    if protection_days <= 0 or len(daily_demand) == 0:
        return 0

    rng = np.random.default_rng(seed)
    n = len(daily_demand)
    b = max(1, min(block_size, n))
    n_blocks = int(np.ceil(protection_days / b))
    max_start = n - b

    starts = rng.integers(0, max_start + 1, size=(n_sims, n_blocks))
    offsets = np.arange(b)
    idx = (starts[:, :, None] + offsets[None, None, :]).reshape(n_sims, -1)[:, :protection_days]
    sim_totals = daily_demand[idx].sum(axis=1)

    target = float(np.percentile(sim_totals, np.clip(service_level_pct, 50.0, 99.9)))
    if moq > 0:
        target = max(target, moq)
    return int(np.ceil(target))


def to_excel_bytes(df: pd.DataFrame, sheet_name: str = "SKU_Target_Levels") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
    return buf.getvalue()


# ---------------------------------------------------------
# SECTION 1: Upload SKU Files & Editable Table
# ---------------------------------------------------------
st.header("1. Upload SKU Files & Set Parameters")

c1, c2 = st.columns([3, 1])
with c1:
    uploaded_files = st.file_uploader(
        "Upload one or more SKU files (.xlsx or .csv) — file name = SKU Name",
        type=["xlsx", "csv"],
        accept_multiple_files=True,
    )
with c2:
    block_size = st.number_input(
        "Block Size (Days)",
        min_value=1, max_value=30, value=7, step=1,
        help="Contiguous block size for Block Bootstrapping (10,000 sims, fixed seed=42).",
    )

if "participant_daily_map" not in st.session_state:
    st.session_state["participant_daily_map"] = {}

if uploaded_files:
    rows = []
    skipped = []
    daily_map = {}

    for f in uploaded_files:
        sku_name = os.path.splitext(f.name)[0].strip()
        try:
            df_raw = read_uploaded_file(f)
        except Exception as exc:
            skipped.append(f"{f.name} (read error: {exc})")
            continue

        if REQUIRED_COLS.issubset(set(df_raw.columns)):
            metrics, series = extract_sku_metrics(df_raw, sku_name)
            rows.append(metrics)
            daily_map[sku_name] = series
        else:
            skipped.append(f"{f.name} (missing required columns)")

    if skipped:
        st.warning(f"Skipped files: {', '.join(skipped)}")

    if rows:
        base_df = pd.DataFrame(rows)
        st.session_state["participant_daily_map"] = daily_map

        # Compute Value Contrib % (volume share)
        grand_total = base_df["_total_demand"].sum()
        base_df["Value Contrib"] = np.where(
            grand_total > 0, (base_df["_total_demand"] / grand_total) * 100.0, 0.0
        ).round(2)

        ordered_cols = [
            "SKU Name",
            "Average Demand",
            "CoV",
            "Value Contrib",
            "Lead Time",
            "Review Period",
            "MOQ if any",
            "Suggested Review Period",
            "Avg Order Size",
            "Ordering Category",
            "Service Level",
            "Target Level",
        ]

        st.subheader("Edit Input Columns (Lead Time, Review Period, MOQ, Ordering Category, Service Level)")
        edited_df = st.data_editor(
            base_df[ordered_cols],
            use_container_width=True,
            hide_index=True,
            disabled=[
                "SKU Name",
                "Average Demand",
                "CoV",
                "Value Contrib",
                "Suggested Review Period",
                "Avg Order Size",
                "Target Level",
            ],
            column_config={
                "Value Contrib": st.column_config.NumberColumn("Value Contrib (%)", format="%.2f%%"),
                "Lead Time": st.column_config.NumberColumn("Lead Time (Days)", min_value=0, step=1),
                "Review Period": st.column_config.NumberColumn("Review Period (Days)", min_value=0, step=1),
                "MOQ if any": st.column_config.NumberColumn("MOQ if any", min_value=0, step=1),
                "Suggested Review Period": st.column_config.NumberColumn(
                    "Suggested Review Period (Days)",
                    help="MOQ ÷ Average Demand (rounded up). Falls back to current Review Period if MOQ = 0.",
                    format="%d",
                ),
                "Avg Order Size": st.column_config.NumberColumn(
                    "Avg Order Size (Units)",
                    help="Expected quantity per order: max(MOQ, Average Demand × Review Period).",
                    format="%d",
                ),
                "Ordering Category": st.column_config.TextColumn(
                    "Ordering Category",
                    help="Group SKUs ordered together (e.g., Vendor A, Weekly PO). Leave blank for Unassigned.",
                ),
                "Service Level": st.column_config.NumberColumn(
                    "Service Level (%)", min_value=50.0, max_value=99.9, step=0.5, format="%.1f%%"
                ),
                "Target Level": st.column_config.NumberColumn("Target Level (Units)", format="%d"),
            },
        )

        # Calculate Target Level via Block Bootstrapping over (Lead Time + Review Period)
        final_df = edited_df.copy()
        target_levels = []
        for _, r in final_df.iterrows():
            sku = r["SKU Name"]
            lt = int(pd.to_numeric(r["Lead Time"], errors="coerce") or 0)
            rp = int(pd.to_numeric(r["Review Period"], errors="coerce") or 0)
            moq = float(pd.to_numeric(r["MOQ if any"], errors="coerce") or 0)
            sl = float(pd.to_numeric(r["Service Level"], errors="coerce") or 95.0)
            protection_days = lt + rp

            if protection_days > 0 and sku in daily_map:
                tl = block_bootstrap_target_level(
                    daily_demand=daily_map[sku],
                    protection_days=protection_days,
                    service_level_pct=sl,
                    moq=moq,
                    block_size=int(block_size),
                    n_sims=10000,
                    seed=42,
                )
            else:
                tl = 0
            target_levels.append(tl)

        final_df["Target Level"] = target_levels

        # Calculate Avg Order Size & Suggested Review Period
        avg_dem_arr = pd.to_numeric(final_df["Average Demand"], errors="coerce").fillna(0)
        rp_arr = pd.to_numeric(final_df["Review Period"], errors="coerce").fillna(0)
        moq_arr = pd.to_numeric(final_df["MOQ if any"], errors="coerce").fillna(0)

        final_df["Avg Order Size"] = np.ceil(
            np.maximum(moq_arr, avg_dem_arr * rp_arr)
        ).astype(int)

        final_df["Suggested Review Period"] = np.where(
            (moq_arr > 0) & (avg_dem_arr > 0),
            np.ceil(moq_arr / avg_dem_arr).astype(int),
            rp_arr.astype(int),
        )

        # Normalize blank Ordering Category to "Unassigned"
        final_df["Ordering Category"] = (
            final_df["Ordering Category"]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace("", "Unassigned")
        )

        st.subheader("Final SKU Summary Table")
        st.dataframe(final_df[ordered_cols], use_container_width=True, hide_index=True)

        st.download_button(
            label="📥 Download Full Table (.xlsx)",
            data=to_excel_bytes(final_df[ordered_cols]),
            file_name="SKU_Target_Levels_All.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        st.divider()

        # ---------------------------------------------------------
        # SECTION 2: Filter by Ordering Together Category
        # ---------------------------------------------------------
        st.header("2. Filter SKUs by Ordering Category")

        categories = sorted(final_df["Ordering Category"].unique().tolist())
        selected_cats = st.multiselect(
            "Select Ordering Category (blank entries are shown as 'Unassigned'):",
            options=categories,
            default=categories,
        )

        filtered_df = final_df[final_df["Ordering Category"].isin(selected_cats)].reset_index(drop=True)

        c_a, c_b, c_c, c_d = st.columns(4)
        c_a.metric("SKUs in Selection", len(filtered_df))
        c_b.metric("Total Avg Daily Demand", f"{filtered_df['Average Demand'].sum():,.2f}")
        c_c.metric("Total Avg Order Size", f"{filtered_df['Avg Order Size'].sum():,}")
        c_d.metric("Total Target Level (Units)", f"{filtered_df['Target Level'].sum():,}")

        st.dataframe(filtered_df[ordered_cols], use_container_width=True, hide_index=True)

        st.download_button(
            label="📥 Download Filtered Category Table (.xlsx)",
            data=to_excel_bytes(filtered_df[ordered_cols], sheet_name="Filtered_SKUs"),
            file_name="SKU_Target_Levels_Filtered.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
else:
    st.info("Upload one or more `.xlsx` or `.csv` files above to get started.")
