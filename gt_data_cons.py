import io
import re
from datetime import datetime
import openpyxl
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Shipment Purchase Consolidator", layout="wide")

# Custom top-left spacing for clean screen sharing / Zoom visibility
st.markdown(
    """
    <style>
        .block-container { padding-top: 2rem; padding-left: 2.5rem; padding-right: 2.5rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Shipment Packing List Consolidator")
st.caption("Upload one or more supplier packing lists (.xlsx) to extract SKU names, quantities, and shipment dates without embedded images.")


def extract_metadata(ws):
    """Extracts PI No and Loading Date from the top metadata rows."""
    pi_no = ""
    loading_date = None

    for r in range(1, min(15, ws.max_row + 1)):
        row_vals = [
            str(ws.cell(r, c).value).strip()
            for c in range(1, ws.max_column + 1)
            if ws.cell(r, c).value is not None
        ]
        row_text = " | ".join(row_vals)

        if not pi_no:
            pi_match = re.search(r"PI\s*No\s*[:\-]?\s*([A-Za-z0-9\-_/]+)", row_text, re.IGNORECASE)
            if pi_match:
                pi_no = pi_match.group(1).strip()

        if not loading_date:
            date_match = re.search(
                r"(?:Loading\s*Date|Date)\s*[:\-]?\s*(\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2}|\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})",
                row_text,
                re.IGNORECASE,
            )
            if date_match:
                raw_date = date_match.group(1).strip().replace(".", "-").replace("/", "-")
                try:
                    loading_date = pd.to_datetime(raw_date).strftime("%Y-%m-%d")
                except Exception:
                    loading_date = raw_date

    return pi_no, loading_date


def parse_packing_list(uploaded_file):
    """Parses all sheets in an uploaded Excel packing list, ignoring images and handling merged SKU rows."""
    wb = openpyxl.load_workbook(uploaded_file, data_only=True)
    extracted_rows = []
    file_name = uploaded_file.name

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        pi_no, loading_date = extract_metadata(ws)

        # Fallback: extract date from filename if missing inside sheet
        if not loading_date:
            fn_date = re.search(r"(\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2})", file_name)
            if fn_date:
                loading_date = fn_date.group(1).replace(".", "-").replace("/", "-")

        # Locate header row and target columns
        header_row_idx = None
        col_map = {}

        for r in range(1, min(20, ws.max_row + 1)):
            row_lower = [
                str(ws.cell(r, c).value).strip().lower() if ws.cell(r, c).value is not None else ""
                for c in range(1, ws.max_column + 1)
            ]
            has_desc = any(k in row_lower for k in ["description", "sku", "item", "product", "particulars"])
            has_qty = any(k in row_lower for k in ["qty", "quantity", "pcs"])

            if has_desc and has_qty:
                header_row_idx = r
                for idx, val in enumerate(row_lower, start=1):
                    if val in ["no", "sr", "sr.", "s.no", "item no", "#"]:
                        col_map["no"] = idx
                    elif any(k in val for k in ["description", "sku", "item", "product", "particulars"]):
                        col_map["description"] = idx
                    elif val in ["qty", "quantity", "pcs"]:
                        col_map["qty"] = idx
                break

        if not header_row_idx or "description" not in col_map or "qty" not in col_map:
            continue

        merged_ranges = list(ws.merged_cells.ranges)
        current_desc = None
        current_no = None

        for r in range(header_row_idx + 1, ws.max_row + 1):
            desc_cell = ws.cell(r, col_map["description"])
            desc_val = desc_cell.value
            qty_val = ws.cell(r, col_map["qty"]).value
            no_val = ws.cell(r, col_map["no"]).value if "no" in col_map else None

            desc_str = str(desc_val).strip() if desc_val is not None else ""
            no_str = str(no_val).strip() if no_val is not None else ""

            # Parse numeric quantity
            qty_num = None
            if qty_val is not None:
                try:
                    qty_num = float(str(qty_val).replace(",", "").strip())
                except ValueError:
                    qty_num = None

            # Check if description cell is vertically merged from an item row above
            is_merged_continuation = any(
                desc_cell.coordinate in rng and rng.min_row < r for rng in merged_ranges
            )

            if desc_str:
                if desc_str.lower() in ["total", "grand total", "sub total", "subtotal"]:
                    break
                current_desc = desc_str
                current_no = no_str
            elif not is_merged_continuation:
                # Reached footer / Grand Total row where Description is blank and not merged
                current_desc = None
                continue

            if current_desc and qty_num is not None and qty_num > 0:
                extracted_rows.append(
                    {
                        "Source_File": file_name,
                        "PI_No": pi_no,
                        "Purchase_Date": loading_date,
                        "Line_No": current_no,
                        "SKU_Name": current_desc,
                        "Quantity": int(qty_num) if qty_num.is_integer() else qty_num,
                    }
                )

    return pd.DataFrame(extracted_rows)


def to_excel_bytes(df_consolidated, df_line_items):
    """Generates an image-free Excel workbook with Consolidated SKU summary and Line-Level detail."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_consolidated.to_excel(writer, index=False, sheet_name="Consolidated_Purchases")
        df_line_items.to_excel(writer, index=False, sheet_name="Extracted_Line_Items")
    return output.getvalue()


# --- UI Controls ---
uploaded_files = st.file_uploader(
    "Upload Shipment Packing Lists (.xlsx)",
    type=["xlsx"],
    accept_multiple_files=True,
)

aggregate_multi_carton = st.checkbox(
    "Sum split-carton rows into a single row per SKU & Shipment",
    value=True,
    help="Combines multi-carton rows (e.g., 960 + 40 pcs of the same SKU in one PI) into one consolidated line.",
)

if uploaded_files:
    all_dfs = []
    errors = []

    for f in uploaded_files:
        try:
            df_file = parse_packing_list(f)
            if df_file.empty:
                errors.append(f"No valid line items detected in `{f.name}`.")
            else:
                all_dfs.append(df_file)
        except Exception as e:
            errors.append(f"Error processing `{f.name}`: {e}")

    for err in errors:
        st.warning(err)

    if all_dfs:
        df_line_items = pd.concat(all_dfs, ignore_index=True)

        if aggregate_multi_carton:
            df_consolidated = (
                df_line_items.groupby(["Purchase_Date", "PI_No", "SKU_Name", "Source_File"], dropna=False, as_index=False)
                .agg(Quantity_Purchased=("Quantity", "sum"))
            )
        else:
            df_consolidated = df_line_items.rename(columns={"Quantity": "Quantity_Purchased"})[
                ["Purchase_Date", "PI_No", "SKU_Name", "Quantity_Purchased", "Source_File"]
            ]

        # Summary KPIs
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Files Processed", len(all_dfs))
        c2.metric("Unique SKUs", df_consolidated["SKU_Name"].nunique())
        c3.metric("Total Quantity", f"{int(df_consolidated['Quantity_Purchased'].sum()):,}")
        c4.metric("Consolidated Rows", len(df_consolidated))

        st.subheader("Consolidated Purchase Data")
        st.dataframe(df_consolidated, use_container_width=True, hide_index=True)

        # Download Buttons (Excel & CSV)
        col_dl1, col_dl2 = st.columns(2)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")

        excel_data = to_excel_bytes(df_consolidated, df_line_items)
        col_dl1.download_button(
            label="Download Consolidated Excel (.xlsx)",
            data=excel_data,
            file_name=f"Consolidated_Shipments_{timestamp}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
        )

        csv_data = df_consolidated.to_csv(index=False).encode("utf-8")
        col_dl2.download_button(
            label="Download Consolidated CSV (.csv)",
            data=csv_data,
            file_name=f"Consolidated_Shipments_{timestamp}.csv",
            mime="text/csv",
        )
else:
    st.info("Upload one or more `.xlsx` packing lists above to preview and download the consolidated purchase table.")
