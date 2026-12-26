import io
import re
import zipfile
from datetime import datetime

import pandas as pd
import streamlit as st
from gsheets_logger import log_event

st.title("Tally Daily Summary → Simulation Format Converter")
st.caption(
    "Upload one or more Tally Daily Summary Excel files (e.g., `SRO 15095.xlsx`, `SRO 15092.xlsx`) "
    "to convert them into the `L0_case_study_sample_format.xlsx` format."
)


def _extract_start_date_year(raw: pd.DataFrame) -> tuple[int, int]:
    """Extracts (start_year, start_month) from a cell like '1-Apr-26 to 31-Dec-26'."""
    pattern = re.compile(r"(\d{1,2}-[A-Za-z]{3}-\d{2,4})\s+to\s+(\d{1,2}-[A-Za-z]{3}-\d{2,4})", re.IGNORECASE)
    for r in range(min(25, len(raw))):
        for c in range(raw.shape[1]):
            val = str(raw.iat[r, c])
            m = pattern.search(val)
            if m:
                start_str = m.group(1)
                for fmt in ("%d-%b-%y", "%d-%b-%Y"):
                    try:
                        dt = datetime.strptime(start_str, fmt)
                        return dt.year, dt.month
                    except ValueError:
                        continue
    return datetime.now().year, 4


def _parse_date_series(date_strs: pd.Series, start_year: int, start_month: int) -> pd.Series:
    """Converts day-month strings like '1-Apr' into full YYYY-MM-DD dates, handling year rollover."""
    parsed = []
    for val in date_strs:
        s = str(val).strip()
        dt = None
        for fmt in ("%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            for fmt in ("%d-%b", "%d-%B"):
                try:
                    tmp = datetime.strptime(s, fmt)
                    yr = start_year + (1 if tmp.month < start_month else 0)
                    dt = tmp.replace(year=yr)
                    break
                except ValueError:
                    continue
        parsed.append(dt.strftime("%Y-%m-%d") if dt is not None else s)
    return pd.Series(parsed, index=date_strs.index)


def convert_tally_daily_summary(uploaded_file, fallback_year: int | None = None) -> tuple[pd.DataFrame, dict]:
    """Parses a Tally Daily Summary sheet into the Simulation_Data output DataFrame."""
    raw = pd.read_excel(uploaded_file, sheet_name=0, header=None)

    col0 = raw[0].astype(str).str.strip().str.lower()
    ob_matches = raw.index[col0 == "opening balance"].tolist()
    gt_matches = raw.index[col0 == "grand total"].tolist()

    if not ob_matches or not gt_matches:
        raise ValueError(
            "Could not find 'Opening Balance' or 'Grand Total' rows in column A. "
            "Please upload a standard Tally Daily Summary Excel export."
        )

    ob_idx = ob_matches[0]
    gt_idx = gt_matches[0]

    start_year, start_month = _extract_start_date_year(raw)
    if fallback_year is not None:
        start_year = fallback_year

    initial_ob = pd.to_numeric(raw.iloc[ob_idx, 5], errors="coerce")
    if pd.isna(initial_ob):
        initial_ob = 0

    data = raw.iloc[ob_idx + 1 : gt_idx, [0, 1, 3, 5]].copy()
    data.columns = ["Date_str", "Receiving", "Demand/Sales", "Closing Balance"]
    data = data[data["Date_str"].notna()].copy()

    for col in ["Receiving", "Demand/Sales", "Closing Balance"]:
        data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)

    data["Opening Balance"] = data["Closing Balance"].shift(1).fillna(initial_ob)
    data["Date"] = _parse_date_series(data["Date_str"], start_year, start_month)

    out_df = data[["Date", "Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"]].reset_index(drop=True)

    # Convert whole-number floats to ints for cleaner Excel output
    for col in ["Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"]:
        if (out_df[col] % 1 == 0).all():
            out_df[col] = out_df[col].astype(int)

    max_diff = float(
        (out_df["Opening Balance"] + out_df["Receiving"] - out_df["Demand/Sales"] - out_df["Closing Balance"])
        .abs()
        .max()
    )
    meta = {
        "rows": len(out_df),
        "opening": initial_ob,
        "total_receiving": float(out_df["Receiving"].sum()),
        "total_demand": float(out_df["Demand/Sales"].sum()),
        "final_closing": float(out_df["Closing Balance"].iloc[-1]),
        "max_diff": max_diff,
    }
    return out_df, meta


def to_excel_bytes(df: pd.DataFrame) -> bytes:
    """Writes DataFrame to an in-memory .xlsx with sheet name 'Simulation_Data'."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Simulation_Data", index=False)
    buf.seek(0)
    return buf.getvalue()


# =========================================================================
# UI
# =========================================================================
uploaded_files = st.file_uploader(
    "Upload Tally Daily Summary Excel file(s)",
    type=["xlsx", "xls"],
    accept_multiple_files=True,
)

override_year = st.checkbox("Manually override start year", value=False)
manual_year = None
if override_year:
    manual_year = st.number_input("Start year", min_value=2000, max_value=2100, value=2026, step=1)

if uploaded_files:
    converted_outputs: dict[str, bytes] = {}

    for f in uploaded_files:
        base_name = re.sub(r"\.(xlsx|xls)$", "", f.name, flags=re.IGNORECASE)
        out_name = f"{base_name}_converted.xlsx"

        try:
            out_df, meta = convert_tally_daily_summary(f, fallback_year=manual_year)
            xlsx_bytes = to_excel_bytes(out_df)
            converted_outputs[out_name] = xlsx_bytes

            with st.expander(f"{f.name}  ({meta['rows']} rows)", expanded=True):
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Opening Balance", f"{meta['opening']:,.0f}")
                c2.metric("Total Receiving", f"{meta['total_receiving']:,.0f}")
                c3.metric("Total Demand/Sales", f"{meta['total_demand']:,.0f}")
                c4.metric("Final Closing", f"{meta['final_closing']:,.0f}")

                if meta["max_diff"] == 0:
                    st.success("Balance check passed: Opening + Receiving - Demand/Sales = Closing for every row.")
                else:
                    st.warning(f"Balance check discrepancy detected (max diff: {meta['max_diff']:,.2f}).")

                st.dataframe(out_df.head(15), use_container_width=True, hide_index=True)

                st.download_button(
                    label=f"Download {out_name}",
                    data=xlsx_bytes,
                    file_name=out_name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_{f.name}",
                )

            log_event(
                "FILE_CONVERT",
                details=f"Converted {f.name} ({meta['rows']} rows)",
                page="Tally Format Converter",
                username=st.session_state.get("username", "unknown"),
            )
        except Exception as e:
            st.error(f"Could not convert `{f.name}`: {e}")

    if len(converted_outputs) > 1:
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, data in converted_outputs.items():
                zf.writestr(fname, data)
        zip_buf.seek(0)

        st.divider()
        st.download_button(
            label=f"Download All {len(converted_outputs)} Converted Files (.zip)",
            data=zip_buf.getvalue(),
            file_name="converted_simulation_files.zip",
            mime="application/zip",
        )
