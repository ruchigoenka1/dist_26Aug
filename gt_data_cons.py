import io
import re
from collections import Counter
from datetime import datetime
from itertools import combinations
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
    "Upload new supplier packing lists (.xlsx / .xls) and an optional Master List to validate, deduplicate, consolidate, and analyze SKU co-ordering patterns."
)

REQUIRED_MASTER_COLS = [
    "Purchase_Date",
    "Supplier_Name",
    "Invoice_PI_No",
    "SKU_Name",
    "Quantity_Purchased",
]

DEFAULT_CATEGORY_RULES = [
    ("Battery & Cordless Tools", ["battery", "charger", "cordless", "lithium", "24v", "scissors", "hedge trimmer"]),
    ("Chainsaw Bars & Chains", ["chain", "bar cover", "guide bar", "3/8", "325", "1/4lp", "chisel"]),
    ("Brush Cutter & Gear Heads", ["gear head", "gear case", "connector assy", "pole pipe", "trimmer head", "clutch drum", "backpack", "28mm", "26mm"]),
    ("Tiller & Earth Auger Parts", ["tiller", "earth auger", "auger", "weeder"]),
    ("Pumps, Sprayers & Hoses", ["water pump", "pump set", "sprayer", "hose"]),
    ("Starter & Recoil Assemblies", ["starter", "starting door", "recoil", "pulley"]),
    ("Carburetor & Fuel System", ["carburetor", "carburator", "fuel tank", "tank", "oil pipe", "oil seal", "air filter", "intake manifold"]),
    ("Ignition & Electrical", ["ignition coil", "spark plug"]),
    ("Engine Core, Gaskets & Mufflers", ["cylinder", "gasket", "muffler", "valve", "crankshaft", "engine cover", "fan cover", "clutch"]),
    ("Safety Gear & Tyres", ["goggles", "face shield", "tire", "tyre", "tube", "rod", "extension rod"]),
]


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


def load_and_validate_master(master_file):
    """
    Loads a previously exported Master List (.xlsx or .csv) and validates its schema.
    Returns (df_master, warning_message).
    """
    fname = master_file.name
    ext = fname.lower().rsplit(".", 1)[-1]

    try:
        if ext == "csv":
            df = pd.read_csv(master_file)
        elif ext == "xlsx":
            xls = pd.ExcelFile(master_file, engine="openpyxl")
            target_sheet = (
                "Consolidated_Purchases"
                if "Consolidated_Purchases" in xls.sheet_names
                else xls.sheet_names[0]
            )
            df = pd.read_excel(xls, sheet_name=target_sheet)
        else:
            return (
                pd.DataFrame(),
                f"Master List `{fname}` must be an `.xlsx` or `.csv` file previously exported from this app.",
            )
    except Exception as e:
        return pd.DataFrame(), f"Could not read Master List `{fname}`: {e}"

    if df.empty:
        return pd.DataFrame(), f"Master List `{fname}` is empty."

    df.columns = [str(c).strip() for c in df.columns]

    missing_cols = [col for col in REQUIRED_MASTER_COLS if col not in df.columns]
    if missing_cols:
        return (
            pd.DataFrame(),
            f"Invalid Master List format in `{fname}`: Missing required column(s): "
            f"**{', '.join(missing_cols)}**. Expected columns: `{', '.join(REQUIRED_MASTER_COLS)}`.",
        )

    df["Quantity_Purchased"] = pd.to_numeric(df["Quantity_Purchased"], errors="coerce")
    if df["Quantity_Purchased"].isna().all():
        return (
            pd.DataFrame(),
            f"Invalid Master List format in `{fname}`: `Quantity_Purchased` contains no valid numeric values.",
        )

    df = df.dropna(subset=["SKU_Name", "Quantity_Purchased"]).copy()
    df["Quantity_Purchased"] = df["Quantity_Purchased"].apply(
        lambda x: int(x) if float(x).is_integer() else float(x)
    )
    df["Purchase_Date"] = df["Purchase_Date"].fillna("Undated").astype(str).str.strip()
    df["Supplier_Name"] = df["Supplier_Name"].fillna("Unknown").astype(str).str.strip()
    df["Invoice_PI_No"] = df["Invoice_PI_No"].fillna("").astype(str).str.strip()
    df["SKU_Name"] = df["SKU_Name"].astype(str).str.strip()

    if "Source_File" not in df.columns:
        df["Source_File"] = f"Master ({fname})"
    else:
        df["Source_File"] = df["Source_File"].fillna(f"Master ({fname})").astype(str)

    return df[REQUIRED_MASTER_COLS + ["Source_File"]], None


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
        raw_bytes = uploaded_file.getvalue()
        try:
            xls = pd.ExcelFile(io.BytesIO(raw_bytes), engine="xlrd")
            for sheet_name in xls.sheet_names:
                df = pd.read_excel(xls, sheet_name=sheet_name, header=None)
                if df.empty:
                    continue
                grid = df.where(pd.notnull(df), None).values.tolist()
                sheets_data.append((sheet_name, grid, []))
        except ImportError:
            # Fallback if file is HTML/XML disguised with an .xls extension
            try:
                html_tables = pd.read_html(io.BytesIO(raw_bytes))
                for idx, df in enumerate(html_tables):
                    if df.empty:
                        continue
                    grid = df.where(pd.notnull(df), None).values.tolist()
                    sheets_data.append((f"Table_{idx + 1}", grid, []))
            except Exception:
                raise ImportError(
                    "Missing dependency `xlrd`. Run `pip install xlrd>=2.0.2` in your terminal and restart Streamlit."
                )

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


def compute_co_ordered_skus(df):
    """
    Computes pairwise co-occurrence statistics for SKUs ordered together in the same PO/shipment,
    including individual SKU shipment counts and % of common shipments out of total shipments.
    """
    df_work = df.copy()
    df_work["Order_Key"] = (
        df_work["Supplier_Name"].astype(str)
        + " | "
        + df_work["Invoice_PI_No"].astype(str)
        + " | "
        + df_work["Purchase_Date"].astype(str)
    )

    order_baskets = df_work.groupby("Order_Key")["SKU_Name"].apply(lambda s: sorted(set(s)))
    total_orders = len(order_baskets)

    if total_orders == 0:
        return pd.DataFrame(), 0

    sku_freq = Counter()
    pair_freq = Counter()

    for basket in order_baskets:
        for sku in basket:
            sku_freq[sku] += 1
        if len(basket) >= 2:
            for sku_a, sku_b in combinations(basket, 2):
                pair_freq[(sku_a, sku_b)] += 1

    rows = []
    for (sku_a, sku_b), count in pair_freq.items():
        freq_a = sku_freq[sku_a]
        freq_b = sku_freq[sku_b]
        union_ab = freq_a + freq_b - count

        common_pct_total = round((count / total_orders) * 100, 1)
        common_pct_pair_union = round((count / union_ab) * 100, 1) if union_ab > 0 else 0.0
        conf_a_to_b = round((count / freq_a) * 100, 1)
        conf_b_to_a = round((count / freq_b) * 100, 1)

        rows.append(
            {
                "SKU_A": sku_a,
                "SKU_B": sku_b,
                "Times_Ordered_Together": count,
                "SKU_A_Shipments": freq_a,
                "SKU_B_Shipments": freq_b,
                "Total_Shipments": total_orders,
                "Common_%_of_Total_Shipments": common_pct_total,
                "Common_%_of_A_or_B_Shipments": common_pct_pair_union,
                "If_SKU_A_Then_B_%": conf_a_to_b,
                "If_SKU_B_Then_A_%": conf_b_to_a,
            }
        )

    if not rows:
        return pd.DataFrame(), total_orders

    df_pairs = pd.DataFrame(rows).sort_values(
        by=["Times_Ordered_Together", "Common_%_of_Total_Shipments"], ascending=[False, False]
    )
    return df_pairs, total_orders


def classify_sku_category(sku_name, custom_rules=None):
    """Assigns a SKU to a functional product category using custom rules first, then built-in rules."""
    s_lower = str(sku_name).lower()
    if custom_rules:
        for cat_name, keywords in custom_rules:
            if any(kw in s_lower for kw in keywords):
                return cat_name
    for cat_name, keywords in DEFAULT_CATEGORY_RULES:
        if any(kw in s_lower for kw in keywords):
            return cat_name
    return "Other / General Spares"


def build_co_order_clusters(df_co_orders, min_shared_shipments=1, min_jaccard_pct=0.0):
    """
    Groups co-ordered SKUs into connected bundle clusters based on shared shipment thresholds.
    Returns a DataFrame summarizing each bundle cluster and its member SKUs.
    """
    filtered = df_co_orders[
        (df_co_orders["Times_Ordered_Together"] >= min_shared_shipments)
        & (df_co_orders["Common_%_of_A_or_B_Shipments"] >= min_jaccard_pct)
    ]
    if filtered.empty:
        return pd.DataFrame()

    adj = {}
    pair_weights = {}
    for _, row in filtered.iterrows():
        a, b = row["SKU_A"], row["SKU_B"]
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
        pair_weights[(a, b)] = row["Times_Ordered_Together"]

    visited = set()
    clusters = []
    for node in sorted(adj.keys()):
        if node in visited:
            continue
        comp = []
        queue = [node]
        visited.add(node)
        while queue:
            curr = queue.pop(0)
            comp.append(curr)
            for nxt in sorted(adj[curr]):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        clusters.append(sorted(comp))

    clusters.sort(key=lambda c: (-len(c), c[0]))

    cluster_rows = []
    for idx, members in enumerate(clusters, start=1):
        member_set = set(members)
        internal_counts = [
            w for (a, b), w in pair_weights.items() if a in member_set and b in member_set
        ]
        avg_shared = round(sum(internal_counts) / len(internal_counts), 1) if internal_counts else 0
        max_shared = max(internal_counts) if internal_counts else 0

        cluster_rows.append(
            {
                "Bundle_Group": f"Bundle #{idx}",
                "SKUs_in_Bundle": len(members),
                "Max_Shared_Shipments": max_shared,
                "Avg_Shared_Shipments": avg_shared,
                "Ordered_Together_SKUs": "  |  ".join(members),
            }
        )

    return pd.DataFrame(cluster_rows)


def style_co_order_rows(df, intensity_col="Times_Ordered_Together"):
    """Applies a row-wide background color gradient based on co-occurrence frequency."""
    if df.empty:
        return df

    min_val = df[intensity_col].min()
    max_val = df[intensity_col].max()

    def highlight_row(row):
        val = row[intensity_col]
        if max_val == min_val:
            ratio = 0.35 if val > 0 else 0.0
        else:
            ratio = (val - min_val) / (max_val - min_val)

        alpha = round(0.12 + (ratio * 0.53), 3)
        bg_color = f"rgba(30, 136, 229, {alpha})"
        return [f"background-color: {bg_color};"] * len(row)

    fmt_map = {
        col: "{:.1f}%"
        for col in [
            "Common_%_of_Total_Shipments",
            "Common_%_of_A_or_B_Shipments",
            "If_SKU_A_Then_B_%",
            "If_SKU_B_Then_A_%",
        ]
        if col in df.columns
    }
    return df.style.apply(highlight_row, axis=1).format(fmt_map)


def render_chart(df, x_col, y_col, color_col, chart_type, title, x_label, y_label):
    """Renders either a grouped Bar Chart or a Line Chart with markers."""
    if df.empty:
        st.info("No data available for the selected filters.")
        return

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


def to_excel_bytes(df_consolidated, df_po_summary, df_co_orders, df_cat_summary=None):
    """Exports Master Consolidated Purchases, PO Receipt Log, Co-Ordered SKUs, and Categories to an image-free Excel workbook."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_consolidated.to_excel(writer, index=False, sheet_name="Consolidated_Purchases")
        df_po_summary.to_excel(writer, index=False, sheet_name="PO_By_Supplier_Date")
        if not df_co_orders.empty:
            df_co_orders.to_excel(writer, index=False, sheet_name="Co_Ordered_SKUs")
        if df_cat_summary is not None and not df_cat_summary.empty:
            df_cat_summary.to_excel(writer, index=False, sheet_name="SKUs_By_Category")
    return output.getvalue()


# =========================================================
# UPLOAD SECTION: Stacked Rows (Step 1: Packing Lists, Step 2: Master List)
# =========================================================
uploaded_files = st.file_uploader(
    "Step 1: Upload New Shipment Packing Lists (.xlsx, .xls)",
    type=["xlsx", "xls"],
    accept_multiple_files=True,
)

master_file = st.file_uploader(
    "Step 2 (Optional): Upload Existing Master List (.xlsx or .csv)",
    type=["xlsx", "csv"],
    accept_multiple_files=False,
    help="Upload a previously downloaded Consolidated Shipments file to append new data onto it.",
)

aggregate_multi_carton = st.checkbox(
    "Combine split-carton rows within the same file into a single row per SKU",
    value=True,
)

df_master = pd.DataFrame()
if master_file is not None:
    df_master, master_warn = load_and_validate_master(master_file)
    if master_warn:
        st.warning(master_warn)
    else:
        st.success(
            f"Master List `{master_file.name}` validated and loaded ({len(df_master):,} rows, "
            f"{df_master['SKU_Name'].nunique():,} unique SKUs)."
        )

new_dfs = []
if uploaded_files:
    for f in uploaded_files:
        try:
            df_file = parse_packing_list(f)
            if df_file.empty:
                st.warning(f"No valid line items detected in `{f.name}`.")
            else:
                if aggregate_multi_carton:
                    df_grouped = (
                        df_file.groupby(
                            ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Source_File"],
                            dropna=False,
                            as_index=False,
                        )
                        .agg(Quantity_Purchased=("Quantity", "sum"))
                    )
                else:
                    df_grouped = df_file.rename(columns={"Quantity": "Quantity_Purchased"})[
                        REQUIRED_MASTER_COLS + ["Source_File"]
                    ]
                new_dfs.append(df_grouped)
        except Exception as e:
            st.warning(f"Error processing `{f.name}`: {e}")

combined_frames = []
if not df_master.empty:
    combined_frames.append(df_master)
if new_dfs:
    combined_frames.extend(new_dfs)

if combined_frames:
    df_pre_dedup = pd.concat(combined_frames, ignore_index=True)

    # =========================================================
    # DUPLICATE DETECTION CHECK (Before Adding to Main Table)
    # =========================================================
    dup_subset_cols = ["Purchase_Date", "Supplier_Name", "Invoice_PI_No", "SKU_Name", "Quantity_Purchased"]
    dup_mask = df_pre_dedup.duplicated(subset=dup_subset_cols, keep=False)
    df_duplicates = df_pre_dedup[dup_mask].sort_values(by=["Invoice_PI_No", "SKU_Name", "Source_File"])

    if not df_duplicates.empty:
        st.warning(
            f"Duplicate Alert: Found {len(df_duplicates)} matching rows across Master/Uploaded files "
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
    c1.metric("Total POs / Invoices", df_consolidated["Invoice_PI_No"].nunique())
    c2.metric("Suppliers", df_consolidated["Supplier_Name"].nunique())
    c3.metric("Unique SKUs", df_consolidated["SKU_Name"].nunique())
    c4.metric("Total Quantity", f"{int(df_consolidated['Quantity_Purchased'].sum()):,}")

    st.divider()

    # =========================================================
    # SECTION 1: Consolidated Master Purchase Table + Search Box
    # =========================================================
    st.subheader("1. Consolidated Purchase Master Table")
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

    # Build PO Summary, Co-Order DataFrame, and Category Summary for downstream sections & export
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
    df_co_orders, total_shipments_count = compute_co_ordered_skus(df_consolidated)

    df_default_cat = df_consolidated.copy()
    df_default_cat["Category"] = df_default_cat["SKU_Name"].apply(classify_sku_category)
    df_default_cat_summary = (
        df_default_cat.groupby(["Category", "SKU_Name"], as_index=False)
        .agg(
            Total_Qty_Purchased=("Quantity_Purchased", "sum"),
            Suppliers=("Supplier_Name", lambda s: ", ".join(sorted(set(s)))),
        )
    )

    # Download Buttons (Updated Master File)
    col_dl1, col_dl2 = st.columns(2)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")

    excel_data = to_excel_bytes(df_display, df_po_summary, df_co_orders, df_default_cat_summary)
    col_dl1.download_button(
        label="Download Updated Master Excel (.xlsx)",
        data=excel_data,
        file_name=f"Master_Consolidated_Shipments_{timestamp}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    csv_data = df_display.to_csv(index=False).encode("utf-8")
    col_dl2.download_button(
        label="Download Updated Master CSV (.csv)",
        data=csv_data,
        file_name=f"Master_Consolidated_Shipments_{timestamp}.csv",
        mime="text/csv",
    )

    st.divider()

    # =========================================================
    # SECTION 2: PO Receipt Schedule (Company & Time Period Filters + Chart)
    # =========================================================
    st.subheader("2. PO / Shipment Receipt Log by Company & Date")

    all_suppliers = sorted(df_po_summary["Supplier_Name"].dropna().unique().tolist())
    parsed_dates = pd.to_datetime(df_po_summary["Purchase_Date"], errors="coerce")
    valid_dates = parsed_dates.dropna()

    col_f1, col_f2, col_f3 = st.columns([2, 2, 1])
    selected_suppliers = col_f1.multiselect(
        "Filter by Company / Supplier",
        options=all_suppliers,
        default=all_suppliers,
    )

    if not valid_dates.empty:
        min_dt = valid_dates.min().date()
        max_dt = valid_dates.max().date()
        date_range = col_f2.date_input(
            "Select Time Period (Start Date – End Date)",
            value=(min_dt, max_dt),
            min_value=min_dt,
            max_value=max_dt,
        )
    else:
        date_range = None
        col_f2.info("No dated shipments available.")

    include_undated = col_f3.checkbox("Include 'Undated' POs", value=True)

    df_po_filtered = df_po_summary[df_po_summary["Supplier_Name"].isin(selected_suppliers)].copy()
    df_po_filtered["_dt"] = pd.to_datetime(df_po_filtered["Purchase_Date"], errors="coerce")

    if date_range and isinstance(date_range, tuple) and len(date_range) == 2:
        start_d, end_d = pd.to_datetime(date_range[0]), pd.to_datetime(date_range[1])
        in_range_mask = (df_po_filtered["_dt"] >= start_d) & (df_po_filtered["_dt"] <= end_d)
        if include_undated:
            df_po_filtered = df_po_filtered[in_range_mask | df_po_filtered["_dt"].isna()]
        else:
            df_po_filtered = df_po_filtered[in_range_mask]
    elif not include_undated:
        df_po_filtered = df_po_filtered[df_po_filtered["_dt"].notna()]

    df_po_filtered = df_po_filtered.drop(columns=["_dt"])
    st.dataframe(df_po_filtered, use_container_width=True, hide_index=True)

    sec2_chart_type = st.radio(
        "Select Chart Type (PO Receipts by Company & Date)",
        options=["Bar Graph", "Line Graph"],
        horizontal=True,
        key="sec2_chart_type",
    )
    df_po_chart = (
        df_po_filtered.groupby(["Purchase_Date", "Supplier_Name"], as_index=False)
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

    st.divider()

    # =========================================================
    # SECTION 5: Co-Ordered SKUs (Row-Shaded Table + Heatmap)
    # =========================================================
    st.subheader("5. SKUs Ordered Together (Co-Purchase Analysis & Heatmap)")
    st.caption(
        f"Analyzes individual SKU shipment counts and co-occurrence across {total_shipments_count} total shipment(s). "
        "Row shading intensity scales with how many times the pair was ordered together."
    )

    if not df_co_orders.empty:
        col_co1, col_co2 = st.columns([2, 1])
        co_sku_filter = col_co1.selectbox(
            "Filter table pairs by a specific SKU (or view all pairs)",
            options=["All SKUs"] + all_skus,
            index=0,
        )
        min_co_count = col_co2.number_input(
            "Minimum Times Ordered Together",
            min_value=1,
            max_value=max(1, int(df_co_orders["Times_Ordered_Together"].max())),
            value=1,
            step=1,
        )

        df_co_display = df_co_orders[df_co_orders["Times_Ordered_Together"] >= min_co_count].copy()
        if co_sku_filter != "All SKUs":
            df_co_display = df_co_display[
                (df_co_display["SKU_A"] == co_sku_filter) | (df_co_display["SKU_B"] == co_sku_filter)
            ]

        styled_co_df = style_co_order_rows(df_co_display, intensity_col="Times_Ordered_Together")
        st.dataframe(styled_co_df, use_container_width=True, hide_index=True)

        # --- Interactive Co-Occurrence Heatmap ---
        st.markdown("#### SKU Co-Purchase Heatmap")

        col_hm1, col_hm2, col_hm3 = st.columns([1.2, 2, 1.3])
        hm_mode = col_hm1.radio(
            "SKU Selection Mode",
            options=["Top N Frequent SKUs", "Custom SKU Selection"],
            horizontal=False,
        )

        df_orders_tmp = df_consolidated.copy()
        df_orders_tmp["Order_Key"] = (
            df_orders_tmp["Supplier_Name"].astype(str)
            + " | "
            + df_orders_tmp["Invoice_PI_No"].astype(str)
            + " | "
            + df_orders_tmp["Purchase_Date"].astype(str)
        )
        sku_order_counts = (
            df_orders_tmp.groupby("SKU_Name")["Order_Key"]
            .nunique()
            .sort_values(ascending=False)
        )
        ranked_skus = sku_order_counts.index.tolist()

        if hm_mode == "Top N Frequent SKUs":
            max_n = min(40, len(ranked_skus))
            default_n = min(15, max_n)
            top_n = col_hm2.slider(
                "Number of SKUs to display on Heatmap",
                min_value=min(2, max_n),
                max_value=max(2, max_n),
                value=max(2, default_n),
            )
            heatmap_skus = ranked_skus[:top_n]
        else:
            heatmap_skus = col_hm2.multiselect(
                "Select SKUs for Heatmap (2 to 30 recommended)",
                options=ranked_skus,
                default=ranked_skus[: min(10, len(ranked_skus))],
            )

        hm_metric = col_hm3.radio(
            "Heatmap Metric",
            options=["Shared Shipments (Count)", "Common % of Total Shipments"],
            horizontal=False,
        )

        if len(heatmap_skus) >= 2:
            matrix = pd.DataFrame(0.0, index=heatmap_skus, columns=heatmap_skus)
            hm_set = set(heatmap_skus)

            for _, row in df_co_orders.iterrows():
                a, b = row["SKU_A"], row["SKU_B"]
                if a in hm_set and b in hm_set:
                    val = (
                        row["Times_Ordered_Together"]
                        if hm_metric == "Shared Shipments (Count)"
                        else row["Common_%_of_Total_Shipments"]
                    )
                    matrix.loc[a, b] = val
                    matrix.loc[b, a] = val

            # Mask diagonal (self-pairs) so color scale highlights cross-SKU pairs
            for s in heatmap_skus:
                matrix.loc[s, s] = None

            short_labels = [
                (s[:32] + "...") if len(s) > 35 else s for s in heatmap_skus
            ]
            matrix_display = matrix.copy()
            matrix_display.index = short_labels
            matrix_display.columns = short_labels

            color_label = (
                "Shared Shipments"
                if hm_metric == "Shared Shipments (Count)"
                else "Common % of Total Shipments"
            )

            fig_hm = px.imshow(
                matrix_display,
                text_auto=".0f" if hm_metric == "Shared Shipments (Count)" else ".1f",
                aspect="auto",
                color_continuous_scale="Blues",
                labels=dict(x="SKU B", y="SKU A", color=color_label),
                title=f"SKU Co-Purchase Matrix ({color_label})",
            )
            fig_hm.update_xaxes(side="bottom", tickangle=-45)
            fig_hm.update_layout(
                height=max(480, len(heatmap_skus) * 32),
                margin=dict(l=20, r=20, t=50, b=20),
            )
            st.plotly_chart(fig_hm, use_container_width=True)
        else:
            st.info("Select at least 2 SKUs to render the co-occurrence heatmap.")
    else:
        st.info("Need at least one multi-SKU shipment to identify co-ordered item pairs.")

    st.divider()

    # =========================================================
    # SECTION 6: Categorize Co-Ordered Items (Category & Bundle Tables)
    # =========================================================
    st.subheader("6. Categorized Co-Ordered Items (Category & Bundle Tables)")
    st.caption(
        "Groups co-ordered items into functional product categories and connected order bundles so you can plan container/PO consolidation by category."
    )

    with st.expander("Customize Category Keyword Rules (Optional)", expanded=False):
        st.markdown(
            "Define custom categories using `Category Name: keyword1, keyword2` (one per line). "
            "Custom rules take priority over built-in categories."
        )
        custom_rules_text = st.text_area(
            "Custom Category Rules",
            value="",
            placeholder="Example:\nHedge Trimmers: hedge trimmer, blade\nChainsaw Spares: chain, bar cover, sprocket",
            height=110,
        )

    parsed_custom_rules = []
    if custom_rules_text.strip():
        for line in custom_rules_text.strip().splitlines():
            if ":" in line:
                cat_label, kw_str = line.split(":", 1)
                kws = [k.strip().lower() for k in kw_str.split(",") if k.strip()]
                if cat_label.strip() and kws:
                    parsed_custom_rules.append((cat_label.strip(), kws))

    df_cat_work = df_consolidated.copy()
    df_cat_work["Category"] = df_cat_work["SKU_Name"].apply(
        lambda x: classify_sku_category(x, parsed_custom_rules)
    )
    df_cat_work["Order_Key"] = (
        df_cat_work["Supplier_Name"].astype(str)
        + " | "
        + df_cat_work["Invoice_PI_No"].astype(str)
        + " | "
        + df_cat_work["Purchase_Date"].astype(str)
    )

    tab_cat_pairs, tab_cat_items, tab_bundles = st.tabs(
        [
            "A. Categories Ordered Together",
            "B. SKUs Grouped by Category",
            "C. Co-Ordered SKU Bundles (Clusters)",
        ]
    )

    # --- TAB A: Category-to-Category Co-Occurrence Table ---
    with tab_cat_pairs:
        cat_baskets = df_cat_work.groupby("Order_Key")["Category"].apply(lambda s: sorted(set(s)))
        cat_pair_counts = Counter()
        cat_single_counts = Counter()

        for basket in cat_baskets:
            for c in basket:
                cat_single_counts[c] += 1
            if len(basket) >= 2:
                for c_a, c_b in combinations(basket, 2):
                    cat_pair_counts[(c_a, c_b)] += 1

        if cat_pair_counts:
            cat_rows = []
            for (c_a, c_b), cnt in cat_pair_counts.items():
                cat_rows.append(
                    {
                        "Category_A": c_a,
                        "Category_B": c_b,
                        "Shipments_Ordered_Together": cnt,
                        "Category_A_Shipments": cat_single_counts[c_a],
                        "Category_B_Shipments": cat_single_counts[c_b],
                        "Total_Shipments": len(cat_baskets),
                        "Common_%_of_Total_Shipments": round((cnt / len(cat_baskets)) * 100, 1),
                    }
                )
            df_cat_pairs = pd.DataFrame(cat_rows).sort_values(
                by=["Shipments_Ordered_Together", "Common_%_of_Total_Shipments"], ascending=[False, False]
            )
            st.dataframe(
                style_co_order_rows(df_cat_pairs, intensity_col="Shipments_Ordered_Together"),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No multi-category shipments found in the current dataset.")

    # --- TAB B: SKU Breakdown Inside Each Category ---
    with tab_cat_items:
        selected_cat_view = st.selectbox(
            "Select Category to inspect its SKUs & co-order activity",
            options=["All Categories"] + sorted(df_cat_work["Category"].unique().tolist()),
        )
        df_cat_sku_summary = (
            df_cat_work.groupby(["Category", "SKU_Name"], as_index=False)
            .agg(
                Shipments_Ordered=("Order_Key", "nunique"),
                Total_Qty_Purchased=("Quantity_Purchased", "sum"),
                Suppliers=("Supplier_Name", lambda s: ", ".join(sorted(set(s)))),
            )
            .sort_values(by=["Category", "Shipments_Ordered", "Total_Qty_Purchased"], ascending=[True, False, False])
        )
        if selected_cat_view != "All Categories":
            df_cat_sku_summary = df_cat_sku_summary[df_cat_sku_summary["Category"] == selected_cat_view]

        st.dataframe(df_cat_sku_summary, use_container_width=True, hide_index=True)

    # --- TAB C: Connected Co-Order Bundle Clusters ---
    with tab_bundles:
        if not df_co_orders.empty:
            col_b1, col_b2 = st.columns(2)
            max_shared_val = max(1, int(df_co_orders["Times_Ordered_Together"].max()))
            b_min_shared = col_b1.number_input(
                "Minimum Shared Shipments to Group SKUs",
                min_value=1,
                max_value=max_shared_val,
                value=1,
                step=1,
                key="bundle_min_shared",
            )
            b_min_jaccard = col_b2.slider(
                "Minimum Pair Affinity (% of A or B Shipments)",
                min_value=0,
                max_value=100,
                value=0,
                step=5,
                key="bundle_min_jaccard",
            )

            df_bundles = build_co_order_clusters(
                df_co_orders,
                min_shared_shipments=b_min_shared,
                min_jaccard_pct=float(b_min_jaccard),
            )
            if not df_bundles.empty:
                st.dataframe(df_bundles, use_container_width=True, hide_index=True)

                selected_bundle = st.selectbox(
                    "Inspect individual SKUs inside a Bundle",
                    options=df_bundles["Bundle_Group"].tolist(),
                )
                bundle_row = df_bundles[df_bundles["Bundle_Group"] == selected_bundle].iloc[0]
                bundle_members = [m.strip() for m in bundle_row["Ordered_Together_SKUs"].split("|")]

                df_bundle_detail = (
                    df_cat_work[df_cat_work["SKU_Name"].isin(bundle_members)]
                    .groupby(["Category", "SKU_Name"], as_index=False)
                    .agg(
                        Shipments_Count=("Order_Key", "nunique"),
                        Total_Quantity=("Quantity_Purchased", "sum"),
                        Suppliers=("Supplier_Name", lambda s: ", ".join(sorted(set(s)))),
                    )
                    .sort_values(by=["Category", "Total_Quantity"], ascending=[True, False])
                )
                st.dataframe(df_bundle_detail, use_container_width=True, hide_index=True)
            else:
                st.info("No SKU bundles match the selected threshold. Lower the minimum shared shipments or affinity slider.")
        else:
            st.info("Need at least one multi-SKU shipment to generate co-ordered bundles.")

else:
    st.info("Upload new `.xlsx` or `.xls` packing lists and/or an existing Master List above to begin.")
