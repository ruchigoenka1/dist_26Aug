import io
import re
from datetime import datetime
import openpyxl
import pandas as pd
import plotly.express as px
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
    "Upload supplier packing lists (.xlsx or .xls) to detect duplicates, consolidate SKUs, track PO dates by supplier, and visualize purchase trends."
)


def normalize_date_str(val):
    """Normalizes Excel dates and text formats like 'NOV.20.2026' or 'July.4th.2026' to YYYY-MM-DD."""
    if val is None:
        return None
    if hasattr(val, "strftime"):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if not s:
        return None
    s_clean = re.sub(r"(\d+)(?:st|nd|rd|th)", r"\1", s, flags=re.IGNORECASE)
    s_clean = s_clean.replace(".", " ").replace("/", "-")
    try:
        dt = pd.to_datetime(s_clean)
        if pd.notnull(dt):
            return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    return s


def normalize_workbook_to_grids(uploaded_file):
    """Converts .xlsx and .xls files into a unified (sheet_name, grid, merged_ranges) structure without images."""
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
            if df.empty:
                continue
            grid = df.where(pd.notnull(df), None).values.tolist()
            sheets_data.append((sheet_name, grid, []))

    return sheets_data


def extract_metadata(grid, file_name):
    """Extracts Supplier Name, PO/Invoice/PI Number, and Purchase Date from header rows, shipping marks, or filename."""
    supplier_name = ""
    doc_ref = ""
    purchase_date = None

    company_pattern = re.compile(
        r"([A-Z0-9][A-Z0-9\s\.,&\-\(\)]{4,80}(?:CO\.,?\s*LTD\.?|LIMITED|LTD\.?|INC\.?|CORP\.?|LLC|GMBH|PVT\.?\s*LTD\.?|ENTERPRISES|INDUSTRIES|TRADING))",
        re.IGNORECASE,
    )

    ref_inline_pattern = re.compile(
        r"(?:^|\b)(?:PI\s*NO|INVOICE\s*NO|INV\s*NO|PO\s*NO|CONTRACT\s*NO)\.?\s*[:：\-]?\s*([A-Za-z0-9\-_/]{4,})"
        r"|(?:^|\b)NO\.\s*[:：\-]\s*([A-Za-z0-9\-_/]{4,})",
        re.IGNORECASE,
    )

    for r_idx in range(min(15, len(grid))):
        row = grid[r_idx]
        non_empty = [str(v).strip() for v in row if v is not None and str(v).strip() != ""]
        if not non_empty:
            continue

        # 1. Supplier Name from top 8 rows (excluding buyer/consignee blocks)
        if not supplier_name and r_idx < 8:
            for cell_str in non_empty:
                upper_check = cell_str.upper()
                if any(
                    k in upper_check
                    for k in [
                        "PACKING LIST", "INVOICE", "SOLD TO", "TO:", "TO：", "CONSIGNEE",
                        "GREENTEC", "ADD:", "ADDRESS", "TEL:", "FAX:", "TAX ID", "GSTIN", "IEC", "PAN:",
                    ]
                ):
                    continue
                m_comp = company_pattern.search(cell_str)
                if m_comp:
                    supplier_name = re.sub(r"\s+", " ", m_comp.group(1)).strip(" ,.-")
                    break

        # 2. Invoice / PI / PO Ref & Date across cells
        for c_idx, val in enumerate(row):
            if val is None:
                continue
            s = str(val).strip()
            s_upper = s.upper()

            if not doc_ref:
                m_ref = ref_inline_pattern.search(s)
                if m_ref:
                    cand = (m_ref.group(1) or m_ref.group(2)).strip()
                    if "#REF!" not in cand.upper():
                        doc_ref = cand
                elif re.fullmatch(r"(?:PI|INVOICE|INV|PO|CONTRACT)\s*NO\.?\s*[:：\-]?", s_upper):
                    for next_c in range(c_idx + 1, min(c_idx + 5, len(row))):
                        nxt = row[next_c]
                        if nxt is not None and str(nxt).strip():
                            cand = str(nxt).strip()
                            if "#REF!" not in cand.upper():
                                doc_ref = cand
                            break
                elif "PACKING LIST" in s_upper:
                    m_title_ref = re.search(r"([A-Z]{1,4}\d{3,}[\-\w]*)", s_upper)
                    if m_title_ref:
                        doc_ref = m_title_ref.group(1)

            if not purchase_date:
                if hasattr(val, "strftime"):
                    purchase_date = val.strftime("%Y-%m-%d")
                else:
                    m_date = re.search(
                        r"(?:LOADING\s*DATE|INVOICE\s*DATE|PO\s*DATE|DATE)\s*[:：\-]?\s*([A-Za-z0-9\-\./,\s]{6,22})",
                        s,
                        re.IGNORECASE,
                    )
                    if m_date and re.search(r"\d{4}", m_date.group(1)):
                        purchase_date = normalize_date_str(m_date.group(1))
                    elif re.fullmatch(r"(?:LOADING\s*DATE|INVOICE\s*DATE|PO\s*DATE|DATE)\s*[:：\-]?", s_upper):
                        for next_c in range(c_idx + 1, min(c_idx + 5, len(row))):
                            nxt = row[next_c]
                            if nxt is not None and str(nxt).strip():
                                purchase_date = normalize_date_str(nxt)
                                break

    # 3. Filename Fallbacks
    base_name = file_name.rsplit(".", 1)[0]
    if not doc_ref:
        fn_ref = re.search(r"([A-Z]{1,4}\d{3,}[\-\w]*|\d{3,})", base_name, re.IGNORECASE)
        if fn_ref:
            doc_ref = fn_ref.group(1)

    if not supplier_name:
        fn_sup = re.search(
            r"(?:PACKING\s*LIST|INVOICE|PL|CI)\s*[-–_]\s*([A-Za-z0-9\s&]+?)(?:\s+Loaded|\s+\d{4}|$)",
            base_name,
            re.IGNORECASE,
        )
        if fn_sup:
            cand_sup = fn_sup.group(1).strip(" -_")
            if not re.fullmatch(r"[A-Z0-9\-_]+", cand_sup) or not re.search(r"\d", cand_sup):
                supplier_name = cand_sup

    # 4. Shipping Mark (唛头) Fallback
    if not supplier_name:
        for r_idx in range(min(15, len(grid))):
            for val in grid[r_idx]:
                if val is not None and "MODEL:" in str(val).upper():
                    first_line = str(val).splitlines()[0].strip()
                    cleaned = re.sub(r"^[A-Z0-9\-_]+\s+", "", first_line).strip()
                    if cleaned:
                        supplier_name = cleaned
                        break
            if supplier_name:
                break

    if not purchase_date:
        fn_date = re.search(r"(\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2})", base_name)
        if fn_date:
            purchase_date = normalize_date_str(fn_date.group(1))

    return supplier_name or "Unknown", doc_ref, purchase_date or "Undated"


def parse_packing_list(uploaded_file):
    """Parses line items across all supported packing list formats."""
    file_name = uploaded_file.name
    sheets_data = normalize_workbook_to_grids(uploaded_file)
    records = []

    for sheet_name, grid, merged_ranges in sheets_data:
        supplier, doc_ref, p_date = extract_metadata(grid, file_name)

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
                if (
                    any(
                        k in cell_txt
                        for k in [
                            "description", "model name", "english model", "sku",
                            "item name", "product", "particulars", "specification",
                        ]
                    )
                    or cell_txt == "model"
                ):
                    desc_col = c_idx

                if (
                    re.search(r"(?:^|\b|\s|\()(?:total\s*)?(?:qty|quantity|pcs)(?:\b|\)|$)", cell_txt)
                    and "/ctn" not in cell_txt
                    and "per ctn" not in cell_txt
                    and "pkgs" not in cell_txt
                ):
                    qty_col = c_idx

            if desc_col is not None and qty_col is not None:
                header_idx = r_idx
                col_map = {"description": desc_col, "qty": qty_col}
                break

        if header_idx is None:
            continue

        # Handle two-row sub-headers (e.g., MODEL -> ENGLISH | 中文)
        start_data_row = header_idx + 1
        if start_data_row < len(grid):
            sub_row = [str(v).strip().lower() if v is not None else "" for v in grid[start_data_row]]
            if any(k in sub_row for k in ["english", "中文", "pcs", "cm"]):
                if "english" in sub_row:
                    col_map["description"] = sub_row.index("english")
                start_data_row += 1

        current_desc = None
        for r_idx in range(start_data_row, len(grid)):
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

            row_joined_upper = " ".join(str(v).upper() for v in row if v is not None)
            if any(t in row_joined_upper for t in ["GRAND TOTAL", "合计", "TOTAL：", "TOTAL:", "TTL:", "TTL："]) or re.search(
                r"(?:^|\s)TOTAL(?:\s|$)", row_joined_upper
            ):
                break

            is_merged_cont = any(
                (r1 <= r_idx <= r2) and (c1 <= col_map["description"] <= c2) and (r1 < r_idx)
                for (r1, c1, r2, c2) in merged_ranges
            )

            if desc_str:
                if desc_str.lower() in ["total", "grand total", "subtotal", "sub total", "ttl", "ttl:"]:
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


def render_chart(df, x_col, y_col, color_col, chart_type, title, x_label, y_label):
    """Renders either a grouped Bar Chart or a Line Chart with markers."""
    if chart_type == "Bar Graph":
        fig = px.bar(
            df,
            x=x_col,
            y=y_col,
            color=color_col,
            barmode="group",
            text_auto=True,
            title=title,
            labels={x_col: x_label, y_col: y_label, color_col: color_col.replace("_", " ")},
        )
    else:
        fig = px.line(
            df,
            x=x_col,
            y=y_col,
            color=color_col,
            markers=True,
            text=y_col,
            title=title,
            labels={x_col: x_label, y_col: y_label, color_col: color_col.replace("_", " ")},
        )
        fig.update_traces(textposition="top center")

    fig.update_layout(
        xaxis_type="category",
        hovermode="x unified",
        legend_title_text=color_col.replace("_", " "),
    )
    st.plotly_chart(fig, use_container_width=True)


def to_excel_bytes(df_consolidated, df_po_summary, df_line_items):
    """Exports Consolidated SKUs, PO Receipt Summary, and Line Items to an image-free Excel workbook."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_consolidated.to_excel(writer, index=False, sheet_name="Consolidated_Purchases")
        df_po_summary.to_excel(writer, index=False, sheet_name="PO_By_Supplier_Date")
        df_line_items.to_excel(writer, index=False, sheet_name="Extracted_Line_Items")
    return output.getvalue()


# --- Upload Section ---
uploaded_files = st.file_uploader(
    "Upload Shipment Packing Lists (.xlsx, .xls)",
    type=["xlsx", "xls"],
    accept_multiple_files=True,
)

aggregate_multi_carton = st.checkbox(
    "Combine split-carton rows within the same file into a single row per SKU",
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

        # Combine split-carton rows inside the same source file first (if checked)
        if aggregate_multi_carton:
            df_pre_dedup = (
                df_line_items.groupby(
                    ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Source_File"],
                    dropna=False,
                    as_index=False,
                )
                .agg(Quantity_Purchased=("Quantity", "sum"))
            )
        else:
            df_pre_dedup = df_line_items.rename(columns={"Quantity": "Quantity_Purchased"})[
                ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Quantity_Purchased", "Source_File"]
            ]

        # =========================================================
        # DUPLICATE DETECTION CHECK (Before Adding to Main Table)
        # =========================================================
        dup_subset_cols = ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Quantity_Purchased"]
        dup_mask = df_pre_dedup.duplicated(subset=dup_subset_cols, keep=False)
        df_duplicates = df_pre_dedup[dup_mask].sort_values(by=["Invoice_PI_No", "SKU_Name", "Source_File"])

        if not df_duplicates.empty:
            st.warning(
                f"Duplicate Alert: Found {len(df_duplicates)} matching rows across uploaded files "
                f"(same Date, Supplier, PO/Invoice No, SKU, and Quantity)."
            )
            with st.expander("Review Duplicate Records Before Consolidation", expanded=True):
                st.dataframe(df_duplicates, use_container_width=True, hide_index=True)
                dedup_action = st.radio(
                    "How should these duplicates be handled in the main table?",
                    options=[
                        "Remove exact duplicates (Recommended)",
                        "Keep all rows (Include duplicates)",
                    ],
                    index=0,
                    horizontal=True,
                )
            if dedup_action == "Remove exact duplicates (Recommended)":
                df_consolidated = df_pre_dedup.drop_duplicates(subset=dup_subset_cols, keep="first").reset_index(drop=True)
            else:
                df_consolidated = df_pre_dedup.reset_index(drop=True)
        else:
            st.success("Duplicate Check Passed: No duplicate PO + Date + SKU records detected.")
            df_consolidated = df_pre_dedup.reset_index(drop=True)

        # Top KPIs
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Files Processed", len(all_dfs))
        c2.metric("Suppliers", df_consolidated["Supplier_Name"].nunique())
        c3.metric("Unique SKUs", df_consolidated["SKU_Name"].nunique())
        c4.metric("Total Quantity", f"{int(df_consolidated['Quantity_Purchased'].sum()):,}")

        st.divider()

        # =========================================================
        # SECTION 1: Consolidated Purchase Table + Search Box
        # =========================================================
        st.subheader("1. Consolidated Purchase Data")
        search_query = st.text_input(
            "Search table (by SKU Name, Supplier, PO/Invoice No, Date, or File Name)",
            placeholder="Type keyword to filter...",
        ).strip()

        if search_query:
            mask = (
                df_consolidated["SKU_Name"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Supplier_Name"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Invoice_PI_No"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Purchase_Date"].astype(str).str.contains(search_query, case=False, na=False)
                | df_consolidated["Source_File"].astype(str).str.contains(search_query, case=False, na=False)
            )
            df_display = df_consolidated[mask]
            st.caption(f"Showing {len(df_display)} of {len(df_consolidated)} rows matching '{search_query}'")
        else:
            df_display = df_consolidated

        st.dataframe(df_display, use_container_width=True, hide_index=True)

        # PO Summary DataFrame (used in Section 2 and Excel export)
        df_po_summary = (
            df_consolidated.groupby(
                ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "Source_File"],
                dropna=False,
                as_index=False,
            )
            .agg(
                Unique_SKUs=("SKU_Name", "nunique"),
                Total_Quantity=("Quantity_Purchased", "sum"),
            )
            .sort_values(by=["Purchase_Date", "Supplier_Name"], ascending=[True, True])
        )

        # Download Buttons
        col_dl1, col_dl2 = st.columns(2)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")

        excel_data = to_excel_bytes(df_display, df_po_summary, df_line_items)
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

        st.divider()

        # =========================================================
        # SECTION 2: PO Receipt Schedule by Company & Date + Chart
        # =========================================================
        st.subheader("2. PO / Shipment Receipt Log by Company & Date")
        st.dataframe(df_po_summary, use_container_width=True, hide_index=True)

        sec2_chart_type = st.radio(
            "Select Chart Type (PO Receipts by Company & Date)",
            options=["Bar Graph", "Line Graph"],
            horizontal=True,
            key="sec2_chart_type",
        )
        df_po_chart = (
            df_po_summary.groupby(["Purchase_Date", "Supplier_Name"], as_index=False)
            .agg(Total_Quantity=("Total_Quantity", "sum"))
            .sort_values("Purchase_Date")
        )
        render_chart(
            df=df_po_chart,
            x_col="Purchase_Date",
            y_col="Total_Quantity",
            color_col="Supplier_Name",
            chart_type=sec2_chart_type,
            title="Total Shipment Quantity by Date & Supplier",
            x_label="PO / Loading Date",
            y_label="Total Quantity Purchased",
        )

        st.divider()

        # =========================================================
        # SECTION 3: Single-SKU Purchase Breakdown by Date + Chart
        # =========================================================
        st.subheader("3. Single-SKU Purchase History by Date")
        all_skus = sorted(df_consolidated["SKU_Name"].dropna().unique().tolist())

        col_s3_1, col_s3_2 = st.columns([2, 1])
        selected_single_sku = col_s3_1.selectbox(
            "Select a SKU to view purchase quantities across dates",
            options=all_skus,
            index=0,
        )
        sec3_chart_type = col_s3_2.radio(
            "Select Chart Type (Single SKU)",
            options=["Bar Graph", "Line Graph"],
            horizontal=True,
            key="sec3_chart_type",
        )

        if selected_single_sku:
            df_single_sku = (
                df_consolidated[df_consolidated["SKU_Name"] == selected_single_sku]
                .groupby(["Purchase_Date", "Supplier_Name", "Invoice_PI_No"], as_index=False)
                .agg(Quantity_Purchased=("Quantity_Purchased", "sum"))
                .sort_values("Purchase_Date")
            )

            m1, m2 = st.columns(2)
            m1.metric("Total Purchased (Selected SKU)", f"{int(df_single_sku['Quantity_Purchased'].sum()):,}")
            m2.metric("Number of Shipments", len(df_single_sku))

            st.dataframe(df_single_sku, use_container_width=True, hide_index=True)

            df_single_chart = (
                df_single_sku.groupby(["Purchase_Date", "Supplier_Name"], as_index=False)
                .agg(Quantity_Purchased=("Quantity_Purchased", "sum"))
                .sort_values("Purchase_Date")
            )
            render_chart(
                df=df_single_chart,
                x_col="Purchase_Date",
                y_col="Quantity_Purchased",
                color_col="Supplier_Name",
                chart_type=sec3_chart_type,
                title=f"Purchase History: {selected_single_sku}",
                x_label="Purchase / Loading Date",
                y_label="Quantity Purchased",
            )

        st.divider()

        # =========================================================
        # SECTION 4: Multi-SKU Purchase Comparison Graph
        # =========================================================
        st.subheader("4. Multi-SKU Purchase Comparison Chart")
        default_skus = all_skus[: min(3, len(all_skus))]

        col_s4_1, col_s4_2 = st.columns([2, 1])
        selected_multi_skus = col_s4_1.multiselect(
            "Select one or more SKUs to compare purchases over time",
            options=all_skus,
            default=default_skus,
        )
        sec4_chart_type = col_s4_2.radio(
            "Select Chart Type (Multi-SKU Comparison)",
            options=["Bar Graph", "Line Graph"],
            horizontal=True,
            key="sec4_chart_type",
        )

        if selected_multi_skus:
            df_chart = (
                df_consolidated[df_consolidated["SKU_Name"].isin(selected_multi_skus)]
                .groupby(["Purchase_Date", "SKU_Name"], as_index=False)
                .agg(Quantity_Purchased=("Quantity_Purchased", "sum"))
                .sort_values("Purchase_Date")
            )
            render_chart(
                df=df_chart,
                x_col="Purchase_Date",
                y_col="Quantity_Purchased",
                color_col="SKU_Name",
                chart_type=sec4_chart_type,
                title="Quantity Purchased by Date & SKU",
                x_label="Purchase / Loading Date",
                y_label="Quantity Purchased",
            )
        else:
            st.info("Select at least one SKU above to render the comparison graph.")

else:
    st.info("Upload one or more `.xlsx` or `.xls` packing lists above to begin.")
