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
st.caption(
    "Upload supplier packing lists (.xlsx or .xls) to extract SKU names, quantities, dates, and supplier names without images."
)


def normalize_workbook_to_grids(uploaded_file):
    """
    Converts both .xlsx (openpyxl) and .xls (xlrd) files into a unified list of
    (sheet_name, 2D_grid, merged_ranges) tuples without loading embedded images.
    """
    file_name = uploaded_file.name
    ext = file_name.lower().rsplit(".", 1)[-1]
    sheets_data = []

    if ext == "xlsx":
        wb = openpyxl.load_workbook(uploaded_file, data_only=True)
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            grid = [
                [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
                for r in range(1, ws.max_row + 1)
            ]
            merged_ranges = [
                (rng.min_row - 1, rng.min_col - 1, rng.max_row - 1, rng.max_col - 1)
                for rng in ws.merged_cells.ranges
            ]
            sheets_data.append((sheet_name, grid, merged_ranges))

    elif ext == "xls":
        xls = pd.ExcelFile(uploaded_file, engine="xlrd")
        for sheet_name in xls.sheet_names:
            df = pd.read_excel(xls, sheet_name=sheet_name, header=None)
            grid = df.where(pd.notnull(df), None).values.tolist()
            sheets_data.append((sheet_name, grid, []))

    return sheets_data


def extract_metadata(grid, file_name):
    """Extracts Supplier Name, Invoice/PI Number, and Purchase Date from header rows or filename."""
    supplier_name = ""
    doc_ref = ""
    purchase_date = None

    company_pattern = re.compile(
        r"([A-Z0-9][A-Z0-9\s\.,&\-\(\)]{4,80}(?:CO\.,?\s*LTD\.?|LIMITED|LTD\.?|INC\.?|CORP\.?|LLC|GMBH|PVT\.?\s*LTD\.?|ENTERPRISES|INDUSTRIES|TRADING))",
        re.IGNORECASE,
    )

    for r_idx in range(min(15, len(grid))):
        row = grid[r_idx]
        non_empty = [str(v).strip() for v in row if v is not None and str(v).strip() != ""]
        if not non_empty:
            continue

        # 1. Supplier Name from top 8 rows (letterhead)
        if not supplier_name and r_idx < 8:
            for cell_str in non_empty:
                upper_check = cell_str.upper()
                if any(
                    k in upper_check
                    for k in ["PACKING LIST", "INVOICE", "SOLD TO", "CONSIGNEE", "ADD:", "ADDRESS", "TEL:", "FAX:", "TAX ID"]
                ):
                    continue
                m_comp = company_pattern.search(cell_str)
                if m_comp:
                    supplier_name = re.sub(r"\s+", " ", m_comp.group(1)).strip(" ,.-")
                    break

        # 2. Invoice / PI Ref & Date across cells
        for c_idx, val in enumerate(row):
            if val is None:
                continue
            s = str(val).strip()
            s_upper = s.upper()

            # Document Reference (PI No / Invoice No)
            if not doc_ref:
                m_ref = re.search(
                    r"(?:PI\s*NO|INVOICE\s*NO|INV\s*NO|CONTRACT\s*NO)\.?\s*[:\-]?\s*([A-Za-z0-9\-_/]+)",
                    s,
                    re.IGNORECASE,
                )
                if m_ref and "#REF!" not in m_ref.group(1).upper():
                    doc_ref = m_ref.group(1).strip()
                elif re.fullmatch(r"(?:PI|INVOICE|INV|CONTRACT)\s*NO\.?\s*[:\-]?", s_upper):
                    for next_c in range(c_idx + 1, min(c_idx + 5, len(row))):
                        nxt = row[next_c]
                        if nxt is not None and str(nxt).strip():
                            cand = str(nxt).strip()
                            if "#REF!" not in cand.upper():
                                doc_ref = cand
                            break

            # Purchase / Loading Date
            if not purchase_date:
                if hasattr(val, "strftime"):
                    purchase_date = val.strftime("%Y-%m-%d")
                else:
                    m_date = re.search(
                        r"(?:LOADING\s*DATE|INVOICE\s*DATE|DATE)\s*[:\-]?\s*(\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2}|\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})",
                        s,
                        re.IGNORECASE,
                    )
                    if m_date:
                        raw_d = m_date.group(1).replace(".", "-").replace("/", "-")
                        try:
                            purchase_date = pd.to_datetime(raw_d).strftime("%Y-%m-%d")
                        except Exception:
                            purchase_date = raw_d
                    elif re.fullmatch(r"(?:LOADING\s*DATE|INVOICE\s*DATE|DATE)\s*[:\-]?", s_upper):
                        for next_c in range(c_idx + 1, min(c_idx + 5, len(row))):
                            nxt = row[next_c]
                            if nxt is not None:
                                if hasattr(nxt, "strftime"):
                                    purchase_date = nxt.strftime("%Y-%m-%d")
                                    break
                                nxt_s = str(nxt).strip()
                                if nxt_s:
                                    try:
                                        purchase_date = pd.to_datetime(nxt_s.replace(".", "-")).strftime("%Y-%m-%d")
                                    except Exception:
                                        purchase_date = nxt_s
                                    break

    # 3. Filename Fallbacks
    base_name = file_name.rsplit(".", 1)[0]
    if not doc_ref:
        fn_ref = re.match(r"^([A-Za-z0-9\-_]+)", base_name)
        if fn_ref:
            doc_ref = fn_ref.group(1)

    if not supplier_name:
        fn_sup = re.search(
            r"(?:PACKING\s*LIST|INVOICE|PL|CI)\s*[-–_]\s*([A-Za-z0-9\s&]+?)(?:\s+Loaded|\s+\d{4}|$)",
            base_name,
            re.IGNORECASE,
        )
        if fn_sup:
            supplier_name = fn_sup.group(1).strip(" -_")

    if not purchase_date:
        fn_date = re.search(r"(\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2})", base_name)
        if fn_date:
            try:
                purchase_date = pd.to_datetime(fn_date.group(1).replace(".", "-")).strftime("%Y-%m-%d")
            except Exception:
                purchase_date = fn_date.group(1)

    return supplier_name or "Unknown", doc_ref, purchase_date


def parse_packing_list(uploaded_file):
    """Parses line items across multiple packing list formats."""
    file_name = uploaded_file.name
    sheets_data = normalize_workbook_to_grids(uploaded_file)
    records = []

    for sheet_name, grid, merged_ranges in sheets_data:
        supplier, doc_ref, p_date = extract_metadata(grid, file_name)

        # Locate Header Row
        header_idx = None
        col_map = {}

        for r_idx in range(min(25, len(grid))):
            row = grid[r_idx]
            norm_cells = [
                re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""
                for v in row
            ]
            desc_col = None
            qty_col = None

            for c_idx, cell_txt in enumerate(norm_cells):
                if not cell_txt:
                    continue
                if any(
                    k in cell_txt
                    for k in ["description", "model name", "english model", "sku", "item name", "product", "particulars"]
                ):
                    desc_col = c_idx

                # Match 'qty', 'total qty', '总只数 qty', 'quantity', 'pcs' (exclude 'qty/ctn' or 'pcs/ctn')
                if (
                    re.search(r"(?:^|\b|\s)(?:total\s*)?(?:qty|quantity|pcs)(?:\b|$)", cell_txt)
                    and "/ctn" not in cell_txt
                    and "per ctn" not in cell_txt
                ):
                    qty_col = c_idx

            if desc_col is not None and qty_col is not None:
                header_idx = r_idx
                col_map = {"description": desc_col, "qty": qty_col}
                break

        if header_idx is None:
            continue

        current_desc = None
        for r_idx in range(header_idx + 1, len(grid)):
            row = grid[r_idx]
            desc_val = row[col_map["description"]] if col_map["description"] < len(row) else None
            qty_val = row[col_map["qty"]] if col_map["qty"] < len(row) else None

            desc_str = re.sub(r"\s+", " ", str(desc_val)).strip() if desc_val is not None else ""

            qty_num = None
            if qty_val is not None:
                try:
                    qty_num = float(str(qty_val).replace(",", "").strip())
                except ValueError:
                    qty_num = None

            # Stop at Grand Total / 合计 footer rows
            row_joined_upper = " ".join(str(v).upper() for v in row if v is not None)
            if any(t in row_joined_upper for t in ["GRAND TOTAL", "合计", "TOTAL：", "TOTAL:"]):
                break

            is_merged_cont = any(
                (r1 <= r_idx <= r2) and (c1 <= col_map["description"] <= c2) and (r1 < r_idx)
                for (r1, c1, r2, c2) in merged_ranges
            )

            if desc_str:
                if desc_str.lower() in ["total", "grand total", "subtotal", "sub total"]:
                    break
                current_desc = desc_str
            elif not is_merged_cont:
                current_desc = None
                continue

            if current_desc and qty_num is not None and qty_num > 0:
                records.append(
                    {
                        "Purchase_Date": p_date,
                        "Supplier_Name": supplier,
                        "Invoice_PI_No": doc_ref,
                        "SKU_Name": current_desc,
                        "Quantity": int(qty_num) if qty_num.is_integer() else qty_num,
                        "Source_File": file_name,
                    }
                )

    return pd.DataFrame(records)


def to_excel_bytes(df_consolidated, df_line_items):
    """Creates a clean, image-free Excel file with summary and line-level tabs."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_consolidated.to_excel(writer, index=False, sheet_name="Consolidated_Purchases")
        df_line_items.to_excel(writer, index=False, sheet_name="Extracted_Line_Items")
    return output.getvalue()


# --- UI Layout ---
uploaded_files = st.file_uploader(
    "Upload Shipment Packing Lists (.xlsx, .xls)",
    type=["xlsx", "xls"],
    accept_multiple_files=True,
)

aggregate_multi_carton = st.checkbox(
    "Combine split-carton rows into a single row per SKU & Shipment",
    value=True,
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
                df_line_items.groupby(
                    ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Source_File"],
                    dropna=False,
                    as_index=False,
                )
                .agg(Quantity_Purchased=("Quantity", "sum"))
            )
        else:
            df_consolidated = df_line_items.rename(columns={"Quantity": "Quantity_Purchased"})[
                ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Quantity_Purchased", "Source_File"]
            ]

        # Summary Metrics
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Files Processed", len(all_dfs))
        c2.metric("Suppliers", df_consolidated["Supplier_Name"].nunique())
        c3.metric("Unique SKUs", df_consolidated["SKU_Name"].nunique())
        c4.metric("Total Quantity", f"{int(df_consolidated['Quantity_Purchased'].sum()):,}")

        st.subheader("Consolidated Purchase Data")

        # Search Box above the table
        search_query = st.text_input(
            "Search table (by SKU Name, Supplier, Invoice/PI No, or File Name)",
            placeholder="Type to filter rows...",
        ).strip()

        if search_query:
            mask = (
                df_consolidated["SKU_Name"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Supplier_Name"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Invoice_PI_No"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Source_File"].astype(str).str.contains(search_query, case=False, na=False)
            )
            df_display = df_consolidated[mask]
            st.caption(f"Showing {len(df_display)} of {len(df_consolidated)} rows matching '{search_query}'")
        else:
            df_display = df_consolidated

        st.dataframe(df_display, use_container_width=True, hide_index=True)

        # Download Buttons
        col_dl1, col_dl2 = st.columns(2)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")

        excel_data = to_excel_bytes(df_display, df_line_items)
        col_dl1.download_button(
            label="Download Excel (.xlsx)",
            data=excel_data,
            file_name=f"Consolidated_Shipments_{timestamp}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
        )

        csv_data = df_display.to_csv(index=False).encode("utf-8")
        col_dl2.download_button(
            label="Download CSV (.csv)",
            data=csv_data,
            file_name=f"Consolidated_Shipments_{timestamp}.csv",
            mime="text/csv",
        )
else:
    st.info("Upload one or more `.xlsx` or `.xls` packing lists above to preview, search, and download the consolidated data.")
