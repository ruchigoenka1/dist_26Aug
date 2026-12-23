import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy.stats import norm

# ------------------------------------------------
# Page Config & Dark Theme Styling
# ------------------------------------------------
st.set_page_config(page_title="SKU Velocity & Risk Analyzer", layout="wide")


def style_plotly_fig(fig):
    fig.update_layout(
        plot_bgcolor='#0E1117',
        paper_bgcolor='#0E1117',
        font=dict(color='white'),
        title_font=dict(color='white'),
        margin=dict(l=20, r=20, t=60, b=60),
    )
    fig.update_xaxes(showline=True, linewidth=1, linecolor='gray', gridcolor='#2b2b2b')
    fig.update_yaxes(showline=True, linewidth=1, linecolor='gray', gridcolor='#2b2b2b', rangemode="tozero")
    return fig


# ------------------------------------------------
# Universal Smart Date Parser
# ------------------------------------------------
def parse_universal_dates(series, preference="Auto-Detect (Day-First Default)"):
    if pd.api.types.is_datetime64_any_dtype(series):
        return pd.to_datetime(series, errors="coerce").dt.normalize()

    s_clean = series.copy()
    num_vals = pd.to_numeric(s_clean, errors="coerce")
    is_excel_serial = num_vals.notna() & (num_vals >= 20000) & (num_vals <= 80000)

    result = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    if is_excel_serial.any():
        result[is_excel_serial] = pd.to_datetime(
            num_vals[is_excel_serial], unit="D", origin="1899-12-30", errors="coerce"
        )

    rem_mask = ~is_excel_serial & s_clean.notna()
    if not rem_mask.any():
        return result.dt.normalize()

    raw_str = s_clean[rem_mask].astype(str).str.strip()
    date_only_str = raw_str.str.replace(r"\s+\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$", "", regex=True)

    dayfirst_flag = True
    if preference == "Month-First (MM/DD/YYYY)":
        dayfirst_flag = False
    elif preference == "Day-First (DD/MM/YYYY)":
        dayfirst_flag = True
    else:
        extracted = date_only_str.str.extract(r"^(\d{1,4})[/\-\.](\d{1,2})[/\-\.](\d{1,4})$")
        valid_parts = extracted.dropna()
        if not valid_parts.empty:
            non_iso = valid_parts[valid_parts[0].str.len() <= 2]
            if not non_iso.empty:
                n0 = pd.to_numeric(non_iso[0], errors="coerce")
                n1 = pd.to_numeric(non_iso[1], errors="coerce")
                if (n0 > 12).any():
                    dayfirst_flag = True
                elif (n1 > 12).any():
                    dayfirst_flag = False

    if dayfirst_flag:
        candidate_formats = [
            "%d/%m/%y", "%d-%m-%y", "%d.%m.%y",
            "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y",
            "%Y-%m-%d", "%Y/%m/%d", "%d-%b-%y", "%d-%b-%Y",
            "%m/%d/%y", "%m/%d/%Y",
        ]
    else:
        candidate_formats = [
            "%m/%d/%y", "%m-%d-%y", "%m/%d/%Y", "%m-%d-%Y",
            "%Y-%m-%d", "%Y/%m/%d", "%b %d, %Y", "%d-%b-%y", "%d-%b-%Y",
            "%d/%m/%y", "%d/%m/%Y",
        ]

    parsed_rem = pd.Series(pd.NaT, index=raw_str.index, dtype="datetime64[ns]")
    for fmt in candidate_formats:
        still_na = parsed_rem.isna()
        if not still_na.any():
            break
        parsed_rem[still_na] = pd.to_datetime(date_only_str[still_na], format=fmt, errors="coerce")

    still_na = parsed_rem.isna()
    if still_na.any():
        parsed_rem[still_na] = pd.to_datetime(raw_str[still_na], dayfirst=dayfirst_flag, errors="coerce")

    result[rem_mask] = parsed_rem
    return result.dt.normalize()


def load_and_clean_daily_df(uploaded_file, date_pref="Auto-Detect (Day-First Default)", key_prefix="base"):
    """Reads CSV/Excel, lets user confirm Date/Demand/Optional columns, and returns continuous daily DF."""
    if uploaded_file.name.lower().endswith('.csv'):
        df_raw = pd.read_csv(uploaded_file)
    else:
        df_raw = pd.read_excel(uploaded_file)

    df_raw = df_raw.dropna(how='all').copy()
    cols = list(df_raw.columns)
    lower_cols = {c: str(c).strip().lower() for c in cols}

    default_date_idx = next((i for i, c in enumerate(cols) if "date" in lower_cols[c]), 0)
    demand_candidates = [c for c in cols if any(k in lower_cols[c] for k in ["demand", "sales", "outward", "issue"])]
    rec_candidates = [c for c in cols if "receiv" in lower_cols[c] or "inward" in lower_cols[c]]
    ob_candidates = [c for c in cols if "open" in lower_cols[c] and "bal" in lower_cols[c]]

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        date_col = st.selectbox("Date Column", options=cols, index=default_date_idx, key=f"{key_prefix}_date_col")
    with c2:
        d_idx = cols.index(demand_candidates[0]) if demand_candidates else min(1, len(cols) - 1)
        demand_col = st.selectbox("Demand / Sales Column", options=cols, index=d_idx, key=f"{key_prefix}_dem_col")
    with c3:
        rec_opts = ["None"] + cols
        r_idx = (cols.index(rec_candidates[0]) + 1) if rec_candidates else 0
        rec_col_sel = st.selectbox("Receiving Column (Optional)", options=rec_opts, index=r_idx, key=f"{key_prefix}_rec_col")
    with c4:
        ob_opts = ["None"] + cols
        o_idx = (cols.index(ob_candidates[0]) + 1) if ob_candidates else 0
        ob_col_sel = st.selectbox("Opening Balance (Optional)", options=ob_opts, index=o_idx, key=f"{key_prefix}_ob_col")

    df_clean = df_raw.dropna(subset=[date_col]).copy()
    df_clean[date_col] = parse_universal_dates(df_clean[date_col], preference=date_pref)
    df_clean = df_clean.dropna(subset=[date_col]).sort_values(by=date_col)

    if df_clean.empty:
        return None, None, None

    df_clean[demand_col] = pd.to_numeric(df_clean[demand_col], errors='coerce').fillna(0.0)
    agg_dict = {demand_col: 'sum'}

    has_rec = rec_col_sel != "None"
    has_ob = ob_col_sel != "None"
    if has_rec:
        df_clean[rec_col_sel] = pd.to_numeric(df_clean[rec_col_sel], errors='coerce').fillna(0.0)
        agg_dict[rec_col_sel] = 'sum'
    if has_ob:
        df_clean[ob_col_sel] = pd.to_numeric(df_clean[ob_col_sel], errors='coerce')
        agg_dict[ob_col_sel] = 'first'

    df_daily = df_clean.groupby(date_col, as_index=False).agg(agg_dict).set_index(date_col)
    full_range = pd.date_range(start=df_daily.index.min(), end=df_daily.index.max(), freq='D')
    df_daily = df_daily.reindex(full_range)
    df_daily.index.name = 'Date'

    out = pd.DataFrame(index=df_daily.index)
    out['Demand/Sales'] = df_daily[demand_col].fillna(0.0)
    if has_rec:
        out['Receiving'] = df_daily[rec_col_sel].fillna(0.0)
    if has_ob:
        out['Opening Balance'] = df_daily[ob_col_sel].ffill().fillna(0.0)

    # Calculate daily Closing Stock if both Opening Balance & Receiving exist
    if has_ob and has_rec:
        stock_vals = []
        curr_stock = float(out['Opening Balance'].iloc[0])
        for rec_qty, dem_qty in zip(out['Receiving'].values, out['Demand/Sales'].values):
            curr_stock = max(0.0, curr_stock + rec_qty - dem_qty)
            stock_vals.append(curr_stock)
        out['Stock Level'] = stock_vals
    elif has_ob:
        out['Stock Level'] = out['Opening Balance']

    out = out.reset_index()
    meta = {"has_receiving": has_rec, "has_opening": has_ob, "has_stock": ('Stock Level' in out.columns)}
    return df_raw, out, meta


def _block_bootstrap_paths(arr, max_horizon, scale_factor, block_size, n_sims, rng):
    """Generates n_sims full cumulative demand paths of length max_horizon (no midpoint dent or sawtooth)."""
    n = len(arr)
    eff_block = min(max(1, int(block_size)), n)
    if eff_block == 1:
        samples = rng.choice(arr, size=(n_sims, max_horizon), replace=True)
    else:
        n_blocks = int(np.ceil(max_horizon / eff_block))
        max_start = n - eff_block + 1
        starts = rng.integers(0, max_start, size=(n_sims, n_blocks))
        offsets = np.arange(eff_block)
        idx = (starts[:, :, None] + offsets[None, None, :]).reshape(n_sims, -1)[:, :max_horizon]
        samples = arr[idx]
    return np.cumsum(samples * scale_factor, axis=1)


def compute_empirical_range_lookup(
    demand_array,
    max_horizon,
    lower_pct=5.0,
    upper_pct=95.0,
    target_daily_avg=None,
    block_size=7,
    model_mode="Auto (Normal if CoV<=0.5, else Smooth Block Bootstrap)",
    anchor_window=30,
    n_sims=1000,
    seed=42,
):
    """
    Vectorized cumulative demand range lookup supporting 3 modes:
    1. Auto: Normal scaling if daily CoV <= 0.5 & zero-share < 20%; otherwise smooth cumulative Block Bootstrap paths.
    2. Anchor-Window Normal Scaling: Computes empirical mean & std dev of W-day rolling sums,
       then scales forward by (t / W) and sqrt(t / W). Ideal for stationary change-detection cones.
    3. Smooth Block Bootstrap: Always resamples contiguous blocks across the entire horizon.
    """
    arr = np.asarray(demand_array, dtype=float)
    n_hist = len(arr)
    hist_avg = float(np.mean(arr)) if n_hist > 0 else 0.0
    hist_std = float(np.std(arr, ddof=1)) if n_hist > 1 else 0.0
    cov = hist_std / hist_avg if hist_avg > 0 else 0.0
    zero_share = float(np.mean(arr == 0)) if n_hist > 0 else 0.0

    effective_avg = target_daily_avg if target_daily_avg is not None else hist_avg
    effective_std = effective_avg * cov
    scale_factor = (effective_avg / hist_avg) if hist_avg > 0 else 1.0

    lower_q = float(np.clip(lower_pct, 0.1, 99.8))
    upper_q = float(np.clip(upper_pct, lower_q + 0.1, 99.9))

    t_arr = np.arange(1, max_horizon + 1, dtype=float)
    use_anchor_normal = model_mode.startswith("Anchor-Window Normal")
    force_bootstrap = model_mode.startswith("Smooth Block Bootstrap")
    auto_normal = (cov <= 0.5) and (zero_share < 0.20)

    if use_anchor_normal and n_hist >= 2:
        w = min(max(1, int(anchor_window)), n_hist)
        roll_sums = pd.Series(arr).rolling(window=w).sum().dropna().values * scale_factor
        mu_w = float(np.mean(roll_sums))
        sigma_w = float(np.std(roll_sums, ddof=1)) if len(roll_sums) > 1 else 0.0
        cov_w = (sigma_w / mu_w) if mu_w > 0 else 0.0

        dist_name = f"Anchor-Window Normal Scaling ({w}d anchor)"
        reason = (
            f"Using {w}-day rolling window empirical Mean = {mu_w:,.2f} and Std Dev = {sigma_w:,.2f} "
            f"(CoV = {cov_w:.3f}), scaled forward by (t/{w}) and √(t/{w})."
        )
        z_low = norm.ppf(lower_q / 100.0)
        z_high = norm.ppf(upper_q / 100.0)
        mu_t = mu_w * (t_arr / w)
        sigma_t = sigma_w * np.sqrt(t_arr / w)
        p_low = np.maximum(0.0, mu_t + z_low * sigma_t)
        p_mid = np.maximum(0.0, mu_t)
        p_high = np.maximum(0.0, mu_t + z_high * sigma_t)
        label_method = f"Anchor Normal ({w}d)"
        use_normal_flag = True

    elif (not force_bootstrap) and auto_normal:
        dist_name = "Normal Distribution"
        reason = (
            f"CoV = {cov:.2f} (≤ 0.5) and zero-demand days = {zero_share * 100:.1f}% (< 20%). "
            f"Using Normal scaling: Mean = n·μ and Std Dev = σ·√n."
        )
        z_low = norm.ppf(lower_q / 100.0)
        z_high = norm.ppf(upper_q / 100.0)
        mu_t = effective_avg * t_arr
        sigma_t = effective_std * np.sqrt(t_arr)
        p_low = np.maximum(0.0, mu_t + z_low * sigma_t)
        p_mid = np.maximum(0.0, mu_t)
        p_high = np.maximum(0.0, mu_t + z_high * sigma_t)
        label_method = "Normal (n·μ, σ·√n)"
        use_normal_flag = True

    else:
        dist_name = f"Smooth Block Bootstrap ({block_size}d blocks)"
        reason = (
            f"CoV = {cov:.2f} and zero-demand days = {zero_share * 100:.1f}%. "
            f"Using {n_sims} vectorized cumulative {block_size}-day block-bootstrap paths across the entire horizon "
            f"(eliminates midpoint dent and day-to-day jitter)."
        )
        rng = np.random.default_rng(seed)
        paths = _block_bootstrap_paths(arr, max_horizon, scale_factor, block_size, n_sims, rng)
        p_low = np.maximum(0.0, np.percentile(paths, lower_q, axis=0))
        p_mid = np.maximum(0.0, np.percentile(paths, 50.0, axis=0))
        p_high = np.maximum(0.0, np.percentile(paths, upper_q, axis=0))
        label_method = f"Block Bootstrap ({block_size}d)"
        use_normal_flag = False

    exp_low = {0: 0.0, **{t: float(v) for t, v in enumerate(p_low, start=1)}}
    exp_mid = {0: 0.0, **{t: float(v) for t, v in enumerate(p_mid, start=1)}}
    exp_high = {0: 0.0, **{t: float(v) for t, v in enumerate(p_high, start=1)}}
    method_by_t = {0: "Origin", **{t: label_method for t in range(1, max_horizon + 1)}}

    stats_info = {
        "dist_name": dist_name,
        "reason": reason,
        "hist_avg": hist_avg,
        "hist_std": hist_std,
        "cov": cov,
        "zero_share": zero_share,
        "effective_avg": effective_avg,
        "effective_std": effective_std,
        "lower_q": lower_q,
        "upper_q": upper_q,
        "use_normal": use_normal_flag,
        "block_size": block_size,
        "method_by_t": method_by_t,
    }
    return exp_low, exp_mid, exp_high, stats_info


def create_zoned_fig(
    title,
    dates_list,
    actuals_list,
    e_min,
    e_mid,
    e_max,
    min_label,
    mid_label,
    max_label,
    alert_dates=None,
    alert_vals=None,
    stock_levels=None,
    stock_label="Stock Level (Units)",
):
    has_stock = stock_levels is not None and len(stock_levels) > 0
    fig = make_subplots(specs=[[{"secondary_y": has_stock}]])

    # 1. Min Threshold Line (Start of Red Zone)
    fig.add_trace(
        go.Scatter(
            x=dates_list, y=e_min, mode='lines',
            name=min_label, line=dict(color='rgba(255, 75, 75, 0.85)', width=1.5)
        ),
        secondary_y=False,
    )

    # 2. Mid Threshold Line (Fills down to Min in Red)
    fig.add_trace(
        go.Scatter(
            x=dates_list, y=e_mid, mode='lines',
            name=mid_label, fill='tonexty', fillcolor='rgba(255, 75, 75, 0.20)',
            line=dict(color='rgba(255, 200, 0, 0.85)', width=2, dash='dot')
        ),
        secondary_y=False,
    )

    # 3. Max Threshold Line (Fills down to Mid in Green)
    fig.add_trace(
        go.Scatter(
            x=dates_list, y=e_max, mode='lines',
            name=max_label, fill='tonexty', fillcolor='rgba(44, 160, 44, 0.20)',
            line=dict(color='rgba(44, 160, 44, 0.85)', width=1.5)
        ),
        secondary_y=False,
    )

    # 4. Actual Sales Line
    fig.add_trace(
        go.Scatter(
            x=dates_list, y=actuals_list, mode='lines',
            name='Actual Cumulative Sales', line=dict(color='#ffffff', width=3)
        ),
        secondary_y=False,
    )

    # 5. Optional Confirmed Breakout Markers
    if alert_dates is not None and len(alert_dates) > 0:
        fig.add_trace(
            go.Scatter(
                x=alert_dates, y=alert_vals, mode='markers',
                name='Confirmed Breakout',
                marker=dict(color='#ff4b4b', size=7, symbol='circle-open', line=dict(width=2, color='#ff4b4b'))
            ),
            secondary_y=False,
        )

    # 6. Optional Stock Level on Right Axis (Secondary Y)
    if has_stock:
        fig.add_trace(
            go.Scatter(
                x=dates_list, y=stock_levels, mode='lines',
                name=stock_label,
                line=dict(color='rgba(56, 189, 248, 0.90)', width=2, dash='solid'),
                fill='tozeroy',
                fillcolor='rgba(56, 189, 248, 0.08)',
            ),
            secondary_y=True,
        )

    fig.update_layout(
        title=title,
        xaxis_title="Date",
        hovermode='x unified',
        margin=dict(l=20, r=20, t=80, b=95),
        legend=dict(orientation="h", yanchor="top", y=-0.24, xanchor="center", x=0.5),
    )
    fig = style_plotly_fig(fig)
    fig.update_yaxes(title_text="Cumulative Units Sold", secondary_y=False, rangemode="tozero")
    if has_stock:
        fig.update_yaxes(
            title_text=stock_label,
            secondary_y=True,
            rangemode="tozero",
            showgrid=False,
            linecolor='rgba(56, 189, 248, 0.6)',
        )
    return fig


def build_velocity_snapshot_df(vel_batches, vel_snapshot_ts, min_expected_lookup):
    """Builds the batch-level Point-in-Time Velocity Snapshot DataFrame."""
    records = []
    for b in vel_batches:
        if b['remaining_qty'] > 0:
            age_receipt = (vel_snapshot_ts - b['receive_date']).days
            age_sale = (vel_snapshot_ts - b['first_sale_date']).days if not pd.isna(b['first_sale_date']) else None
            actual_sales = b["original_qty"] - b["remaining_qty"]

            if age_receipt > 0:
                min_sales_receipt = min_expected_lookup.get(age_receipt, 0)
                ratio_receipt = actual_sales / min_sales_receipt if min_sales_receipt > 0 else (float('inf') if actual_sales > 0 else 0)
            else:
                min_sales_receipt = 0
                ratio_receipt = 0

            if age_sale is not None and age_sale > 0:
                min_sales_first = min_expected_lookup.get(age_sale, 0)
                ratio_first = actual_sales / min_sales_first if min_sales_first > 0 else (float('inf') if actual_sales > 0 else 0)
            else:
                min_sales_first = 0
                ratio_first = None

            records.append({
                "Receipt Date": b['receive_date'].strftime('%Y-%m-%d'),
                "Days Since Receipt": age_receipt,
                "Days Since 1st Sale": age_sale,
                "Remaining Qty": int(b['remaining_qty']),
                "Actual Sales": int(actual_sales),
                "Min Expected (Since Receipt)": min_sales_receipt,
                "Velocity Ratio (Receipt)": ratio_receipt,
                "Min Expected (Since 1st Sale)": min_sales_first,
                "Velocity Ratio (1st Sale)": ratio_first,
            })
    return pd.DataFrame(records) if records else pd.DataFrame()


def style_velocity_snapshot(df_vel):
    def highlight_risk(val):
        if pd.isna(val) or val == float('inf'):
            return ''
        if isinstance(val, (int, float)):
            return 'background-color: rgba(255, 75, 75, 0.2)' if val < 1.0 else 'background-color: rgba(44, 160, 44, 0.2)'
        return ''

    return df_vel.style.map(highlight_risk, subset=["Velocity Ratio (Receipt)"]).format({
        "Days Since Receipt": "{:.0f}",
        "Days Since 1st Sale": lambda x: f"{x:.0f}" if pd.notnull(x) else "N/A",
        "Min Expected (Since Receipt)": "{:.0f}",
        "Velocity Ratio (Receipt)": "{:.2f}x",
        "Min Expected (Since 1st Sale)": "{:.0f}",
        "Velocity Ratio (1st Sale)": lambda x: f"{x:.2f}x" if pd.notnull(x) else "N/A",
    })


# =====================================================================
# PAGE HEADER
# =====================================================================
st.title("⚡ SKU Velocity & Probabilistic Risk Analyzer")
st.markdown(
    "Upload your baseline demand sheet, determine the **expected cumulative demand band** "
    "(using **Normal scaling**, **Anchor-Window Normal Scaling**, or **Smooth Block Bootstrapping**), "
    "detect **demand pattern changes** via control-chart breakouts, and run batch-level **Aging, Lifecycle & Probabilistic Velocity Risk** checks."
)

# =====================================================================
# SECTION 1: BASELINE SHEET & HYBRID DISTRIBUTION SETUP
# =====================================================================
st.subheader("1. Baseline Input Sheet & Demand Distribution")

# ------------------------------------------------
# Admin Authentication (Sidebar)
# ------------------------------------------------
if "is_admin" not in st.session_state:
    st.session_state["is_admin"] = False

st.sidebar.markdown("### 🔐 Admin Access")
if not st.session_state["is_admin"]:
    with st.sidebar.expander("Admin Login", expanded=False):
        admin_pw = st.text_input("Password", type="password", key="admin_pw_input")
        if st.button("Login", key="admin_login_btn"):
            expected_pw = st.secrets.get("ADMIN_PASSWORD", "admin123") if hasattr(st, "secrets") else "admin123"
            if admin_pw == expected_pw:
                st.session_state["is_admin"] = True
                st.rerun()
            else:
                st.error("Incorrect password.")
else:
    st.sidebar.success("✅ Logged in as Admin")
    if st.sidebar.button("Logout", key="admin_logout_btn"):
        st.session_state["is_admin"] = False
        st.rerun()

is_admin = st.session_state["is_admin"]
st.sidebar.divider()

date_pref = st.sidebar.selectbox(
    "Date Format Order",
    ["Auto-Detect (Day-First Default)", "Day-First (DD/MM/YYYY)", "Month-First (MM/DD/YYYY)"],
    key="global_date_pref",
)
model_mode = st.sidebar.selectbox(
    "Velocity Band Model",
    [
        "Auto (Normal if CoV<=0.5, else Smooth Block Bootstrap)",
        "Anchor-Window Normal Scaling",
        "Smooth Block Bootstrap",
    ],
    key="global_model_mode",
)
block_size = st.sidebar.number_input(
    "Bootstrap Block Size (Days)",
    min_value=1,
    max_value=30,
    value=7,
    step=1,
    help="Used when Block Bootstrap is active. 7 days preserves weekly seasonality.",
    key="global_block_size",
)
anchor_window = st.sidebar.number_input(
    "Anchor Window for Normal Scaling (Days)",
    min_value=7,
    max_value=180,
    value=30,
    step=1,
    help="Used when 'Anchor-Window Normal Scaling' is selected. Pick a window where CoV < 0.5 without excessive overlap.",
    key="global_anchor_window",
)

base_file = st.file_uploader("Upload Baseline Inventory / Demand Sheet (CSV or Excel)", type=["csv", "xlsx", "xls"], key="base_file")

if base_file is not None:
    try:
        default_sku_name = base_file.name.rsplit(".", 1)[0]
        df_base_raw, df_base, base_meta = load_and_clean_daily_df(base_file, date_pref=date_pref, key_prefix="base")
        if df_base is None or df_base.empty:
            st.error("No valid dates found in the uploaded baseline sheet.")
            st.stop()

        base_min_date = df_base['Date'].min().date()
        base_max_date = df_base['Date'].max().date()

        with st.expander(f"📋 Baseline Data Preview ({len(df_base_raw)} raw rows → {len(df_base)} continuous days)", expanded=False):
            p1, p2 = st.columns(2)
            with p1:
                st.dataframe(df_base_raw, use_container_width=True, height=250)
            with p2:
                st.dataframe(df_base, use_container_width=True, height=250)

        st.markdown("##### Baseline Assumption Mode & Control Band Limits")
        mode_col, low_col, high_col = st.columns([2, 1, 1])
        with mode_col:
            baseline_mode = st.radio(
                "How should expected daily demand be set?",
                ["Use Cut-Off Date from Baseline Sheet", "Enter Custom Average Daily Demand"],
                horizontal=True,
                key="baseline_mode",
            )
        with low_col:
            lower_pct = st.number_input(
                "Lower Limit (%)",
                min_value=0.1,
                max_value=99.0,
                value=2.5,
                step=0.5,
                help="Percentile for the lower bound (e.g., 2.5% for a 95% control band, or 5.0% for P5).",
                key="range_lower_pct",
            )
        with high_col:
            upper_pct = st.number_input(
                "Upper Limit (%)",
                min_value=1.0,
                max_value=99.9,
                value=97.5,
                step=0.5,
                help="Percentile for the upper bound (e.g., 97.5% for a 95% control band, or 95.0% for P95).",
                key="range_upper_pct",
            )

        if lower_pct >= upper_pct:
            st.error("Lower Limit (%) must be strictly less than Upper Limit (%).")
            st.stop()

        if baseline_mode == "Use Cut-Off Date from Baseline Sheet":
            cutoff_date = st.date_input(
                "Select Cut-Off Date (baseline uses data up to and including this date)",
                value=base_max_date,
                min_value=base_min_date,
                max_value=base_max_date,
                key="baseline_cutoff_date",
            )
            df_baseline_sample = df_base[df_base['Date'] <= pd.Timestamp(cutoff_date)].copy()
            custom_avg = None
        else:
            df_baseline_sample = df_base.copy()
            default_avg = max(0.1, float(df_base['Demand/Sales'].mean()))
            custom_avg = st.number_input(
                "Custom Average Daily Demand (Units / Day)",
                min_value=0.01,
                value=round(default_avg, 2),
                step=1.0,
                key="custom_avg_demand",
            )

        baseline_demand_arr = df_baseline_sample['Demand/Sales'].values
        default_horizon = len(df_base)

        range_low, range_mid, range_high, dist_stats = compute_empirical_range_lookup(
            demand_array=baseline_demand_arr,
            max_horizon=max(30, default_horizon + 30),
            lower_pct=lower_pct,
            upper_pct=upper_pct,
            target_daily_avg=custom_avg,
            block_size=int(block_size),
            model_mode=model_mode,
            anchor_window=int(anchor_window),
        )

        coverage_pct = dist_stats['upper_q'] - dist_stats['lower_q']
        if is_admin:
            st.info(
                f"**Model:** `{dist_stats['dist_name']}`  |  "
                f"**Control Band:** P{dist_stats['lower_q']:.1f} – P{dist_stats['upper_q']:.1f} ({coverage_pct:.1f}%)"
            )

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Effective Avg Daily Demand", f"{dist_stats['effective_avg']:,.2f}")
        k2.metric("Effective Std Dev", f"{dist_stats['effective_std']:,.2f}")
        k3.metric("CoV (Std / Avg)", f"{dist_stats['cov']:.2f}")
        k4.metric("Zero-Demand Days", f"{dist_stats['zero_share'] * 100:.1f}%")
        k5.metric("Sample Days Used", f"{len(df_baseline_sample)}")

        with st.expander("📅 View Day-by-Day Expected Cumulative Demand Range", expanded=False):
            max_t_show = min(len(df_base), 365)
            range_rows = [
                {
                    "Day (t)": t,
                    f"Lower Bound (P{dist_stats['lower_q']:.1f})": round(range_low[t], 1),
                    "Median / Avg (P50)": round(range_mid[t], 1),
                    f"Upper Bound (P{dist_stats['upper_q']:.1f})": round(range_high[t], 1),
                    "Method Used": dist_stats["method_by_t"][t],
                }
                for t in range(1, max_t_show + 1)
            ]
            st.dataframe(pd.DataFrame(range_rows), use_container_width=True, hide_index=True)

        st.divider()

        # =====================================================================
        # SECTION 1B: ROLLING WINDOW STATISTICS SUMMARY (ADMIN ONLY, COLLAPSIBLE)
        # =====================================================================
        if is_admin:
            with st.expander("📊 1B. Rolling Window Statistics Summary (Mean, Std Dev, CoV)", expanded=False):
                st.write(
                    "Inspect how **Mean**, **Standard Deviation**, and **CoV** evolve as the rolling window "
                    "size increases. Windows stop automatically once fewer than the minimum required rolling windows remain."
                )

                rw_c1, rw_c2 = st.columns(2)
                with rw_c1:
                    min_windows_floor = st.number_input(
                        "Minimum Rolling Windows Floor",
                        min_value=5,
                        max_value=500,
                        value=30,
                        step=5,
                        help="If a rolling window size cannot produce at least this many windows from the baseline sample, it is excluded.",
                        key="rw_min_windows_floor",
                    )
                with rw_c2:
                    rw_step_mode = st.radio(
                        "Window Sizes to Display:",
                        ["Standard Presets (1, 3, 7, 14, 21, 30, ...)", "Every Day (1, 2, 3, ...)"],
                        horizontal=True,
                        key="rw_step_mode",
                    )

                s_rw = pd.Series(baseline_demand_arr, dtype=float)
                n_sample = len(s_rw)
                max_valid_w = n_sample - int(min_windows_floor) + 1

                if max_valid_w < 1:
                    st.warning(
                        f"Baseline sample only has **{n_sample} days**, which is fewer than the minimum floor of "
                        f"**{int(min_windows_floor)} windows**. Lower the floor or extend your cut-off date."
                    )
                else:
                    if rw_step_mode.startswith("Standard Presets"):
                        presets = [1, 2, 3, 5, 7, 10, 14, 21, 28, 30, 45, 60, 90, 120, 150, 180, 270, 365]
                        candidate_windows = [w for w in presets if w <= max_valid_w]
                        if max_valid_w not in candidate_windows:
                            candidate_windows.append(max_valid_w)
                    else:
                        candidate_windows = list(range(1, max_valid_w + 1))

                    rw_rows = []
                    for w in candidate_windows:
                        roll_vals = s_rw.rolling(window=w).sum().dropna()
                        n_win = len(roll_vals)
                        if n_win < int(min_windows_floor):
                            break
                        w_mean = float(roll_vals.mean())
                        w_std = float(roll_vals.std(ddof=1)) if n_win > 1 else 0.0
                        w_cov = (w_std / w_mean) if w_mean > 0 else 0.0
                        rw_rows.append({
                            "Window (Days)": w,
                            "# Rolling Windows": n_win,
                            "Mean": round(w_mean, 2),
                            "Std Dev": round(w_std, 2),
                            "CoV": round(w_cov, 3),
                        })

                    st.caption(
                        f"Showing **{len(rw_rows)}** valid window size(s) up to **{max_valid_w} days** "
                        f"(out of {n_sample} baseline days) meeting the ≥ **{int(min_windows_floor)}** rolling windows floor."
                    )
                    df_rw = pd.DataFrame(rw_rows)
                    st.dataframe(df_rw, use_container_width=True, hide_index=True)

                    # CoV vs. Rolling Window Size Chart
                    fig_cov = go.Figure()
                    fig_cov.add_trace(go.Scatter(
                        x=df_rw["Window (Days)"],
                        y=df_rw["CoV"],
                        mode='lines+markers',
                        name="CoV",
                        line=dict(color='#3399ff', width=2.5),
                        marker=dict(size=7, color='#3399ff'),
                    ))
                    fig_cov.add_hline(
                        y=0.5,
                        line_dash="dash",
                        line_color="rgba(255, 200, 0, 0.85)",
                        annotation_text="Normal Cutoff (CoV = 0.5)",
                        annotation_position="top right",
                    )
                    fig_cov.update_layout(
                        title="CoV vs. Rolling Window Size",
                        xaxis_title="Rolling Window (Days)",
                        yaxis_title="CoV (Std Dev / Mean)",
                        height=340,
                    )
                    st.plotly_chart(style_plotly_fig(fig_cov), use_container_width=True)

                    # Specific Rolling Window Distribution Histogram
                    st.markdown("##### Distribution for a Specific Rolling Window")
                    d_col1, d_col2, d_col3 = st.columns([1.2, 1.3, 1.0])
                    with d_col1:
                        default_dist_w = 30 if max_valid_w >= 30 else min(7, max_valid_w)
                        dist_window = st.number_input(
                            "Select Rolling Window (Days)",
                            min_value=1,
                            max_value=int(max_valid_w),
                            value=int(default_dist_w),
                            step=1,
                            key="rw_dist_window",
                        )
                    with d_col2:
                        bin_mode = st.radio(
                            "Binning Method",
                            ["Number of Bins", "Bin Width"],
                            horizontal=True,
                            key="rw_bin_mode",
                        )

                    dist_vals = s_rw.rolling(window=int(dist_window)).sum().dropna().values
                    d_mean = float(np.mean(dist_vals))
                    d_std = float(np.std(dist_vals, ddof=1)) if len(dist_vals) > 1 else 0.0
                    d_min = float(np.min(dist_vals))
                    d_max = float(np.max(dist_vals))

                    with d_col3:
                        if bin_mode == "Number of Bins":
                            n_bins = st.number_input(
                                "Number of Bins",
                                min_value=5,
                                max_value=100,
                                value=20,
                                step=1,
                                key="rw_num_bins",
                            )
                            xbins_cfg = None
                            nbinsx_cfg = int(n_bins)
                        else:
                            default_bw = max(1.0, round((d_max - d_min) / 20.0, 1)) if d_max > d_min else 10.0
                            bin_width = st.number_input(
                                "Bin Width (Units)",
                                min_value=0.1,
                                value=float(default_bw),
                                step=1.0,
                                key="rw_bin_width",
                            )
                            xbins_cfg = dict(size=float(bin_width))
                            nbinsx_cfg = None

                    fig_dist = go.Figure()
                    fig_dist.add_trace(go.Histogram(
                        x=dist_vals,
                        nbinsx=nbinsx_cfg,
                        xbins=xbins_cfg,
                        name=f"{int(dist_window)}-Day Sum",
                        marker_color='rgba(0, 204, 150, 0.72)',
                        marker_line=dict(color='#00CC96', width=1),
                    ))
                    fig_dist.add_vline(
                        x=d_mean,
                        line_dash="dash",
                        line_color="#ffffff",
                        annotation_text=f"Mean: {d_mean:,.1f}",
                        annotation_position="top right",
                    )
                    fig_dist.update_layout(
                        title=f"Distribution of {int(dist_window)}-Day Rolling Demand ({len(dist_vals)} windows)",
                        xaxis_title=f"{int(dist_window)}-Day Cumulative Demand (Units)",
                        yaxis_title="Frequency (Number of Windows)",
                        bargap=0.05,
                        height=340,
                    )
                    st.plotly_chart(style_plotly_fig(fig_dist), use_container_width=True)

                    ds1, ds2, ds3, ds4 = st.columns(4)
                    ds1.metric("Mean", f"{d_mean:,.2f}")
                    ds2.metric("Std Dev", f"{d_std:,.2f}")
                    ds3.metric("CoV", f"{(d_std / d_mean) if d_mean > 0 else 0:.3f}")
                    ds4.metric("Min / Max", f"{d_min:,.0f} / {d_max:,.0f}")

            st.divider()

        # =====================================================================
        # SECTION 2: CUMULATIVE ACTUAL SALES VS EXPECTED VELOCITY BAND
        # =====================================================================
        st.subheader("2. Actual Cumulative Sales vs. Expected Velocity Band (Pattern Change Monitor)")
        st.write(
            "Compare actual cumulative sales from either the **first sheet** or a **new demand sheet** "
            "against the expected velocity band to spot sustained **demand pattern changes** "
            "(with **Stock Level** overlaid on the right axis to distinguish stockouts from low demand)."
        )

        eval_source = st.radio(
            "Select Demand Data for Comparison Plot:",
            ["Use First Sheet (Baseline Upload)", "Upload a New Demand Sheet"],
            horizontal=True,
            key="eval_source_radio",
        )

        if eval_source == "Use First Sheet (Baseline Upload)":
            df_eval = df_base.copy()
        else:
            eval_file = st.file_uploader(
                "Upload Comparison Demand Sheet (CSV or Excel)",
                type=["csv", "xlsx", "xls"],
                key="eval_file",
            )
            if eval_file is not None:
                _, df_eval, _ = load_and_clean_daily_df(eval_file, date_pref=date_pref, key_prefix="eval")
                if df_eval is None or df_eval.empty:
                    st.error("No valid dates found in the comparison sheet.")
                    df_eval = None
            else:
                df_eval = None

        if df_eval is not None and not df_eval.empty:
            eval_min_date = df_eval['Date'].min().date()
            eval_max_date = df_eval['Date'].max().date()

            start_col, end_col, consec_col = st.columns([1.2, 1.2, 1])
            with start_col:
                plot_start_date = st.date_input(
                    "Start Date (Auto-populated from sheet)",
                    value=eval_min_date,
                    min_value=eval_min_date,
                    max_value=eval_max_date,
                    key=f"plot_start_{eval_source}",
                )
            with end_col:
                plot_end_date = st.date_input(
                    "End Date",
                    value=eval_max_date,
                    min_value=plot_start_date,
                    max_value=eval_max_date,
                    key=f"plot_end_{eval_source}",
                )
            with consec_col:
                consec_days_alert = st.number_input(
                    "Breakout Confirmation (Days)",
                    min_value=1,
                    max_value=30,
                    value=5,
                    step=1,
                    help="Consecutive days outside the band required to flag a confirmed demand pattern change.",
                    key="consec_days_alert",
                )

            df_plot = df_eval[
                (df_eval['Date'] >= pd.Timestamp(plot_start_date)) &
                (df_eval['Date'] <= pd.Timestamp(plot_end_date))
            ].copy().reset_index(drop=True)

            if not df_plot.empty:
                horizon_len = len(df_plot)
                if horizon_len >= len(range_low):
                    range_low, range_mid, range_high, dist_stats = compute_empirical_range_lookup(
                        demand_array=baseline_demand_arr,
                        max_horizon=horizon_len + 10,
                        lower_pct=lower_pct,
                        upper_pct=upper_pct,
                        target_daily_avg=custom_avg,
                        block_size=int(block_size),
                        model_mode=model_mode,
                        anchor_window=int(anchor_window),
                    )

                df_plot['Actual Cumulative Sales'] = df_plot['Demand/Sales'].cumsum()
                t_idx = np.arange(1, horizon_len + 1)
                e_low_plot = np.array([range_low[t] for t in t_idx])
                e_mid_plot = np.array([range_mid[t] for t in t_idx])
                e_high_plot = np.array([range_high[t] for t in t_idx])

                actual_arr = df_plot['Actual Cumulative Sales'].values
                outside_mask = (actual_arr < e_low_plot) | (actual_arr > e_high_plot)
                streak = pd.Series(outside_mask.astype(int)).groupby(
                    (~pd.Series(outside_mask)).cumsum()
                ).cumsum().values
                confirmed_breakout = streak >= int(consec_days_alert)

                alert_dates = df_plot.loc[confirmed_breakout, 'Date']
                alert_vals = df_plot.loc[confirmed_breakout, 'Actual Cumulative Sales']

                if confirmed_breakout.any():
                    first_break_idx = int(np.argmax(confirmed_breakout))
                    first_break_date = df_plot.loc[first_break_idx, 'Date'].strftime('%Y-%m-%d')
                    direction = "ABOVE upper limit (surge)" if actual_arr[first_break_idx] > e_high_plot[first_break_idx] else "BELOW lower limit (slowdown)"
                    st.warning(
                        f"🚨 **Demand Pattern Change Flagged:** Actual cumulative sales stayed outside the band "
                        f"for **{int(consec_days_alert)}+ consecutive days** (first confirmed on **{first_break_date}**, {direction})."
                    )
                else:
                    st.success(
                        f"✅ **Within Expected Pattern:** No streak of **{int(consec_days_alert)}+ consecutive days** outside the control band."
                    )

                stock_series = df_plot['Stock Level'] if 'Stock Level' in df_plot.columns else None

                fig_cum = create_zoned_fig(
                    title=f"Cumulative Sales vs. Expected Velocity Band ({plot_start_date} to {plot_end_date})",
                    dates_list=df_plot['Date'],
                    actuals_list=df_plot['Actual Cumulative Sales'],
                    e_min=e_low_plot,
                    e_mid=e_mid_plot,
                    e_max=e_high_plot,
                    min_label=f"Lower Limit (P{dist_stats['lower_q']:.1f})",
                    mid_label="Avg / Median (P50)",
                    max_label=f"Upper Limit (P{dist_stats['upper_q']:.1f})",
                    alert_dates=alert_dates,
                    alert_vals=alert_vals,
                    stock_levels=stock_series,
                    stock_label="Stock Level (Units)",
                )
                st.plotly_chart(fig_cum, use_container_width=True)

                with st.expander("View Cumulative Comparison Data Table", expanded=False):
                    comp_dict = {
                        "Date": df_plot['Date'].dt.strftime('%Y-%m-%d'),
                        "Daily Sales": df_plot['Demand/Sales'].round(1),
                        "Actual Cumulative Sales": df_plot['Actual Cumulative Sales'].round(1),
                    }
                    if stock_series is not None:
                        comp_dict["Stock Level"] = stock_series.round(1)
                    comp_dict.update({
                        f"Lower Expected (P{dist_stats['lower_q']:.1f})": np.round(e_low_plot, 1),
                        "Avg Expected (P50)": np.round(e_mid_plot, 1),
                        f"Upper Expected (P{dist_stats['upper_q']:.1f})": np.round(e_high_plot, 1),
                        "Status": np.where(
                            actual_arr > e_high_plot, "Above Upper",
                            np.where(actual_arr < e_low_plot, "Below Lower", "In Band")
                        ),
                        "Consec. Days Out": streak,
                        "Method Used": [dist_stats["method_by_t"][t] for t in t_idx],
                    })
                    st.dataframe(pd.DataFrame(comp_dict), use_container_width=True, hide_index=True)

        st.divider()

        # =====================================================================
        # SECTION 3: BATCH-LEVEL AGING & LIFECYCLE + PROBABILISTIC VELOCITY RISK
        # =====================================================================
        if not (base_meta["has_receiving"] and base_meta["has_opening"]):
            st.subheader("📦 3. Batch-Level Aging & Lifecycle Analysis")
            st.info(
                "To run **Batch-Level Aging & Lifecycle Analysis**, **Probabilistic Velocity Risk**, "
                "and **Forecasted Demand Risk**, ensure your baseline sheet includes `Opening Balance` and `Receiving` columns."
            )
        else:
            df = df_base.copy()
            time_col = 'Date'
            demand_col = 'Demand/Sales'
            receiving_col = 'Receiving'
            open_bal_col = 'Opening Balance'

            min_date = df[time_col].min().date()
            max_date = df[time_col].max().date()

            # ---------------------------------------------------------
            # SECTION 3: BATCH-LEVEL AGING & LIFECYCLE ANALYSIS
            # ---------------------------------------------------------
            st.subheader("📦 3. Batch-Level Aging & Lifecycle Analysis")
            st.write(
                "Inspect individual inventory batches to track exactly how long they sit before the "
                "first sale, and how long they take to fully deplete."
            )

            batch_inspect_date = st.date_input(
                "Select Date for Batch Analysis",
                value=max_date,
                min_value=min_date,
                max_value=max_date,
                key="batch_inspector_date"
            )

            batch_inspect_ts = pd.Timestamp(batch_inspect_date)
            df_batch_sim = df[df[time_col] <= batch_inspect_ts]

            all_batches = []
            ob_init = df_batch_sim[open_bal_col].iloc[0]
            if not pd.isna(ob_init) and ob_init > 0:
                all_batches.append({
                    'receive_date': pd.Timestamp(df_batch_sim[time_col].iloc[0]),
                    'original_qty': float(ob_init),
                    'remaining_qty': float(ob_init),
                    'first_sale_date': pd.NaT,
                    'last_sale_date': pd.NaT,
                })

            active_batch_idx = 0
            for current_date_raw, demand, received in zip(
                df_batch_sim[time_col].values,
                df_batch_sim[demand_col].values,
                df_batch_sim[receiving_col].values,
            ):
                current_date = pd.Timestamp(current_date_raw)
                if received > 0:
                    all_batches.append({
                        'receive_date': current_date,
                        'original_qty': float(received),
                        'remaining_qty': float(received),
                        'first_sale_date': pd.NaT,
                        'last_sale_date': pd.NaT,
                    })

                while demand > 0 and active_batch_idx < len(all_batches):
                    b = all_batches[active_batch_idx]
                    if b['remaining_qty'] > 0:
                        if pd.isna(b['first_sale_date']):
                            b['first_sale_date'] = current_date

                        if b['remaining_qty'] <= demand:
                            demand -= b['remaining_qty']
                            b['remaining_qty'] = 0.0
                            b['last_sale_date'] = current_date
                            active_batch_idx += 1
                        else:
                            b['remaining_qty'] -= demand
                            demand = 0.0
                    else:
                        active_batch_idx += 1

            active_records = []
            depleted_records = []

            for b in all_batches:
                if b['remaining_qty'] > 0:
                    curr_age = (batch_inspect_ts - b['receive_date']).days
                    first_sale_str = b['first_sale_date'].strftime('%Y-%m-%d') if not pd.isna(b['first_sale_date']) else "Not Yet Sold"
                    pre_sale_age = (b['first_sale_date'] - b['receive_date']).days if not pd.isna(b['first_sale_date']) else None
                    age_from_first_sale = (batch_inspect_ts - b['first_sale_date']).days if not pd.isna(b['first_sale_date']) else None

                    active_records.append({
                        "Receipt Date": b['receive_date'].strftime('%Y-%m-%d'),
                        "Original Qty": int(b['original_qty']),
                        "Remaining Qty": int(b['remaining_qty']),
                        "Current Age (Days)": curr_age,
                        "First Sale Date": first_sale_str,
                        "Pre-Sale Age (Days)": pre_sale_age,
                        "Age from First Sale (Days)": age_from_first_sale,
                    })
                else:
                    first_sale_str = b['first_sale_date'].strftime('%Y-%m-%d') if not pd.isna(b['first_sale_date']) else "N/A"
                    last_sale_str = b['last_sale_date'].strftime('%Y-%m-%d') if not pd.isna(b['last_sale_date']) else "N/A"
                    pre_sale_age = (b['first_sale_date'] - b['receive_date']).days if not pd.isna(b['first_sale_date']) else None
                    age_at_depletion = (b['last_sale_date'] - b['receive_date']).days if not pd.isna(b['last_sale_date']) else None
                    time_to_sell = (
                        (b['last_sale_date'] - b['first_sale_date']).days
                        if not pd.isna(b['first_sale_date']) and not pd.isna(b['last_sale_date'])
                        else None
                    )

                    depleted_records.append({
                        "Receipt Date": b['receive_date'].strftime('%Y-%m-%d'),
                        "Original Qty": int(b['original_qty']),
                        "First Sale Date": first_sale_str,
                        "Depletion Date": last_sale_str,
                        "Pre-Sale Age (Days)": pre_sale_age,
                        "Age at Depletion (Days)": age_at_depletion,
                        "Time to Sell (Days)": time_to_sell,
                    })

            st.markdown("#### 🟢 Active Batches (Current Stock)")
            if active_records:
                df_active = pd.DataFrame(active_records)
                st.dataframe(
                    df_active.style.format({
                        "Pre-Sale Age (Days)": "{:.0f}",
                        "Age from First Sale (Days)": "{:.0f}",
                    }),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info(f"No active inventory batches remaining on {batch_inspect_date}.")

            st.markdown("#### ⚪ Depleted Batches (Historical Performance)")
            if depleted_records:
                df_depleted = pd.DataFrame(depleted_records)
                st.dataframe(
                    df_depleted.style.format({
                        "Pre-Sale Age (Days)": "{:.0f}",
                        "Age at Depletion (Days)": "{:.0f}",
                        "Time to Sell (Days)": "{:.0f}",
                    }),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info(f"No fully depleted batches as of {batch_inspect_date}.")

            st.divider()

            # =====================================================================
            # SECTION 4: PROBABILISTIC VELOCITY RISK (BATCH-LEVEL FIFO)
            # =====================================================================
            st.subheader("⚡ 4. Probabilistic Velocity Risk")
            st.write(
                "Compare actual batch depletion against a probabilistic minimum sales threshold to "
                "immediately flag stock moving slower than the worst-case statistical expectation."
            )

            vel_avg_demand = df[demand_col].mean()
            vel_std_demand = df[demand_col].std()
            if pd.isna(vel_std_demand):
                vel_std_demand = 0.0
            vel_cov = vel_std_demand / vel_avg_demand if vel_avg_demand > 0 else 0

            st.markdown("##### Configuration & Confidence Levels")
            vc1, vc2, vc3, vc4, vc5 = st.columns(5)
            with vc1:
                st.metric("Historical Avg Demand", f"{vel_avg_demand:.2f}")
            with vc2:
                st.metric("Historical Std Dev", f"{vel_std_demand:.2f}")
            with vc3:
                st.metric("CoV", f"{vel_cov:.2f}")
            with vc4:
                vel_conf_min = st.number_input(
                    "Min SL (Lower Bound %)",
                    min_value=1.0, max_value=99.9, value=95.0, step=0.1, key="vel_min"
                )
            with vc5:
                vel_conf_max = st.number_input(
                    "Max SL (Upper Bound %)",
                    min_value=1.0, max_value=99.9, value=75.0, step=0.1, key="vel_max"
                )

            max_possible_age = len(df) + 10
            hist_exp_min, hist_exp_mid, hist_exp_max, vel_stats = compute_empirical_range_lookup(
                demand_array=df[demand_col].values,
                max_horizon=max_possible_age,
                lower_pct=100.0 - vel_conf_min,
                upper_pct=100.0 - vel_conf_max,
                target_daily_avg=None,
                block_size=int(block_size),
                model_mode=model_mode,
                anchor_window=int(anchor_window),
            )
            st.caption(f"🤖 **Model:** `{vel_stats['dist_name']}`")
            hist_min_expected = hist_exp_min

            # PART A: Point-in-Time Velocity Snapshot
            st.markdown("#### Point-in-Time Velocity Snapshot (Historical Distribution)")
            vel_snapshot_date = st.date_input(
                "Select Date for Velocity Snapshot",
                value=max_date, min_value=min_date, max_value=max_date, key="vel_snap_date"
            )
            vel_snapshot_ts = pd.Timestamp(vel_snapshot_date)

            df_vel_sim = df[df[time_col] <= vel_snapshot_ts]
            vel_batches = []
            ob_vel_init = df_vel_sim[open_bal_col].iloc[0]
            if not pd.isna(ob_vel_init) and ob_vel_init > 0:
                vel_batches.append({
                    'receive_date': pd.Timestamp(df_vel_sim[time_col].iloc[0]),
                    'original_qty': float(ob_vel_init),
                    'remaining_qty': float(ob_vel_init),
                    'first_sale_date': pd.NaT,
                })

            active_vel_idx = 0
            for current_date_raw, demand, received in zip(
                df_vel_sim[time_col].values,
                df_vel_sim[demand_col].values,
                df_vel_sim[receiving_col].values,
            ):
                current_date = pd.Timestamp(current_date_raw)
                if received > 0:
                    vel_batches.append({
                        'receive_date': current_date,
                        'original_qty': float(received),
                        'remaining_qty': float(received),
                        'first_sale_date': pd.NaT,
                    })

                while demand > 0 and active_vel_idx < len(vel_batches):
                    b = vel_batches[active_vel_idx]
                    if b['remaining_qty'] > 0:
                        if pd.isna(b['first_sale_date']):
                            b['first_sale_date'] = current_date
                        if b['remaining_qty'] <= demand:
                            demand -= b['remaining_qty']
                            b['remaining_qty'] = 0.0
                            active_vel_idx += 1
                        else:
                            b['remaining_qty'] -= demand
                            demand = 0.0
                    else:
                        active_vel_idx += 1

            df_vel = build_velocity_snapshot_df(vel_batches, vel_snapshot_ts, hist_min_expected)
            if not df_vel.empty:
                st.dataframe(style_velocity_snapshot(df_vel), use_container_width=True, hide_index=True)
            else:
                st.info(f"No active batches available on {vel_snapshot_date} to calculate velocity.")

            # PART B: Individual Batch Velocity Trajectory
            st.divider()
            st.markdown("#### 📈 Batch Velocity Trajectory")
            all_sim_batches = []
            batch_counter = 1
            batch_trajectories = {}
            sim_active_idx = 0

            ob_traj_init = df[open_bal_col].iloc[0]
            if not pd.isna(ob_traj_init) and ob_traj_init > 0:
                init_ts = pd.Timestamp(df[time_col].iloc[0])
                b_id = f"Batch {batch_counter} - {init_ts.strftime('%Y-%m-%d')} (Opening Qty: {ob_traj_init:.0f})"
                all_sim_batches.append({
                    'id': b_id, 'receive_date': init_ts,
                    'original_qty': float(ob_traj_init), 'remaining_qty': float(ob_traj_init), 'first_sale_date': pd.NaT
                })
                batch_trajectories[b_id] = {"receipt_date": init_ts, "original_qty": float(ob_traj_init), "history": []}
                batch_counter += 1

            for current_date_raw, demand, received in zip(
                df[time_col].values,
                df[demand_col].values,
                df[receiving_col].values,
            ):
                current_date = pd.Timestamp(current_date_raw)
                if received > 0:
                    b_id = f"Batch {batch_counter} - {current_date.strftime('%Y-%m-%d')} (Receipt Qty: {received:.0f})"
                    all_sim_batches.append({
                        'id': b_id, 'receive_date': current_date,
                        'original_qty': float(received), 'remaining_qty': float(received), 'first_sale_date': pd.NaT
                    })
                    batch_trajectories[b_id] = {"receipt_date": current_date, "original_qty": float(received), "history": []}
                    batch_counter += 1

                while demand > 0 and sim_active_idx < len(all_sim_batches):
                    b = all_sim_batches[sim_active_idx]
                    if b['remaining_qty'] > 0:
                        if pd.isna(b['first_sale_date']):
                            b['first_sale_date'] = current_date
                        if b['remaining_qty'] <= demand:
                            demand -= b['remaining_qty']
                            b['remaining_qty'] = 0.0
                            sim_active_idx += 1
                        else:
                            b['remaining_qty'] -= demand
                            demand = 0.0
                    else:
                        sim_active_idx += 1

                for b in all_sim_batches:
                    hist = batch_trajectories[b['id']]['history']
                    if hist and hist[-1]['remaining_qty'] == 0:
                        continue
                    hist.append({
                        'date': current_date,
                        'remaining_qty': b['remaining_qty'],
                        'first_sale_date': b['first_sale_date'],
                    })

            if batch_trajectories:
                selected_batch_id = st.selectbox("Select a Batch to Inspect", list(batch_trajectories.keys()))
                traj = batch_trajectories[selected_batch_id]
                dates, actuals = [], []
                exp_rec_min, exp_rec_mid, exp_rec_max = [], [], []
                exp_fs_min, exp_fs_mid, exp_fs_max = [], [], []

                for h in traj['history']:
                    d = h['date']
                    rem = h['remaining_qty']
                    fs_date = h['first_sale_date']
                    age_receipt = (d - traj['receipt_date']).days
                    age_sale = (d - fs_date).days if not pd.isna(fs_date) else 0
                    act_sale = traj['original_qty'] - rem

                    dates.append(d)
                    actuals.append(act_sale)

                    exp_rec_min.append(hist_exp_min.get(age_receipt, 0) if age_receipt > 0 else 0)
                    exp_rec_mid.append(hist_exp_mid.get(age_receipt, 0) if age_receipt > 0 else 0)
                    exp_rec_max.append(hist_exp_max.get(age_receipt, 0) if age_receipt > 0 else 0)

                    exp_fs_min.append(hist_exp_min.get(age_sale, 0) if not pd.isna(fs_date) and age_sale > 0 else 0)
                    exp_fs_mid.append(hist_exp_mid.get(age_sale, 0) if not pd.isna(fs_date) and age_sale > 0 else 0)
                    exp_fs_max.append(hist_exp_max.get(age_sale, 0) if not pd.isna(fs_date) and age_sale > 0 else 0)

                tab_rec, tab_fs = st.tabs(["Trajectory (Since Receipt)", "Trajectory (Since 1st Sale)"])
                with tab_rec:
                    fig_rec = create_zoned_fig(
                        f"Since Receipt: {selected_batch_id}", dates, actuals,
                        exp_rec_min, exp_rec_mid, exp_rec_max,
                        f"Min SL ({vel_conf_min}%)", "Avg SL (50%)", f"Max SL ({vel_conf_max}%)"
                    )
                    st.plotly_chart(fig_rec, use_container_width=True)

                with tab_fs:
                    fig_fs = create_zoned_fig(
                        f"Since 1st Sale: {selected_batch_id}", dates, actuals,
                        exp_fs_min, exp_fs_mid, exp_fs_max,
                        f"Min SL ({vel_conf_min}%)", "Avg SL (50%)", f"Max SL ({vel_conf_max}%)"
                    )
                    st.plotly_chart(fig_fs, use_container_width=True)

                with st.expander("View Batch Trajectory Data Table", expanded=False):
                    df_traj = pd.DataFrame({
                        "Date": [d.strftime('%Y-%m-%d') for d in dates],
                        "Actual Cumulative Sales": [int(x) for x in actuals],
                        "Min Expected (Receipt)": [int(x) for x in exp_rec_min],
                        "Avg Expected (Receipt)": [int(x) for x in exp_rec_mid],
                        "Min Expected (1st Sale)": [int(x) for x in exp_fs_min],
                        "Avg Expected (1st Sale)": [int(x) for x in exp_fs_mid],
                    })
                    st.dataframe(df_traj, use_container_width=True, hide_index=True)

            # =====================================================================
            # SECTION 5: FORECASTED DEMAND — VELOCITY SNAPSHOT (SAME DISTRIBUTION)
            # =====================================================================
            st.divider()
            st.subheader("🔮 5. Forecasted Demand — Velocity Snapshot")
            st.write(
                "Enter the **SKU**, **Forecasted Demand**, and **Demand Time Frame (Days)** below. "
                "The **Point-in-Time Velocity Snapshot** table is recalculated using the new forecasted daily rate "
                "while preserving the **exact same historical demand distribution** (CoV, volatility model, and service levels)."
            )

            default_fc_30d = max(1.0, round(float(vel_avg_demand * 30.0), 1))
            fc_input_df = pd.DataFrame([
                {
                    "SKU": default_sku_name,
                    "Forecasted Demand": default_fc_30d,
                    "Demand Time Frame (Days)": 30,
                }
            ])

            edited_fc_df = st.data_editor(
                fc_input_df,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                column_config={
                    "SKU": st.column_config.TextColumn("SKU", required=True),
                    "Forecasted Demand": st.column_config.NumberColumn(
                        "Forecasted Demand (Units)",
                        min_value=0.01,
                        step=1.0,
                        format="%.1f",
                        required=True,
                    ),
                    "Demand Time Frame (Days)": st.column_config.NumberColumn(
                        "Demand Time Frame (Days)",
                        min_value=1,
                        step=1,
                        format="%d",
                        required=True,
                    ),
                },
                key="fc_input_editor",
            )

            if edited_fc_df is not None and not edited_fc_df.empty:
                for idx_fc, fc_row in edited_fc_df.iterrows():
                    sku_label = str(fc_row.get("SKU", "")).strip() or f"SKU {idx_fc + 1}"
                    fc_dem_val = pd.to_numeric(fc_row.get("Forecasted Demand", 0), errors="coerce")
                    fc_days_val = pd.to_numeric(fc_row.get("Demand Time Frame (Days)", 0), errors="coerce")

                    if pd.isna(fc_dem_val) or pd.isna(fc_days_val) or fc_dem_val <= 0 or fc_days_val <= 0:
                        st.warning(f"Skipping **{sku_label}**: enter valid positive values for Forecasted Demand and Time Frame.")
                        continue

                    fc_daily_avg = float(fc_dem_val) / float(fc_days_val)
                    fc_exp_min, fc_exp_mid, fc_exp_max, fc_stats = compute_empirical_range_lookup(
                        demand_array=df[demand_col].values,
                        max_horizon=max_possible_age,
                        lower_pct=100.0 - vel_conf_min,
                        upper_pct=100.0 - vel_conf_max,
                        target_daily_avg=fc_daily_avg,
                        block_size=int(block_size),
                        model_mode=model_mode,
                        anchor_window=int(anchor_window),
                    )

                    st.markdown(f"#### Point-in-Time Velocity Snapshot — **{sku_label}** (Forecasted)")
                    st.caption(
                        f"**Forecast Rate:** `{fc_daily_avg:,.2f}` units/day "
                        f"({fc_dem_val:,.1f} units over {int(fc_days_val)} days)  |  "
                        f"**Scaled Std Dev:** `{fc_stats['effective_std']:,.2f}`  |  "
                        f"**CoV:** `{fc_stats['cov']:.2f}`  |  "
                        f"**Model:** `{fc_stats['dist_name']}`"
                    )

                    df_vel_fc = build_velocity_snapshot_df(vel_batches, vel_snapshot_ts, fc_exp_min)
                    if not df_vel_fc.empty:
                        st.dataframe(style_velocity_snapshot(df_vel_fc), use_container_width=True, hide_index=True)
                    else:
                        st.info(f"No active batches available on {vel_snapshot_date} to calculate forecasted velocity.")

    except Exception as e:
        st.error(f"Error processing file: {e}")
