import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import math
import io

# ------------------------------------------------
# Admin Mode Detection
# Integrates with existing app session state (st.session_state["is_admin"])
# OR via URL query param (?admin=true) / optional sidebar admin unlock
# ------------------------------------------------
def check_is_admin() -> bool:
    if st.session_state.get("is_admin", False):
        return True
    if st.query_params.get("admin", "").lower() == "true":
        return True
    return False


# ------------------------------------------------
# Styling Helper (Matches existing app theme)
# ------------------------------------------------
def style_plotly_fig(fig):
    fig.update_layout(
        plot_bgcolor='#0E1117',
        paper_bgcolor='#0E1117',
        font=dict(color='white'),
        title_font=dict(color='white'),
        legend=dict(
            font=dict(color='white'),
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1
        ),
        margin=dict(l=20, r=20, t=40, b=20)
    )
    fig.update_xaxes(showline=True, linewidth=1, linecolor='gray', gridcolor='#2b2b2b', rangemode="tozero")
    fig.update_yaxes(showline=True, linewidth=1, linecolor='gray', gridcolor='#2b2b2b', rangemode="tozero")
    return fig


def generate_sample_template():
    """Creates a downloadable sample Excel file matching the expected schema."""
    output = io.BytesIO()
    sample_df = pd.DataFrame({
        "Date": pd.date_range("2026-04-01", periods=5, freq="3D"),
        "Opening Balance": [1000, 850, 700, 1450, 1200],
        "Demand/Sales": [150, 150, 0, 250, 180],
        "Receiving": [0, 0, 750, 0, 0],
        "Closing Balance": [850, 700, 1450, 1200, 1020]
    })
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        sample_df.to_excel(writer, sheet_name="SKU1", index=False)
    return output.getvalue()


def render_daily_demand_analysis(daily_demand: pd.Series, key_prefix: str = "eoq"):
    """Collapsible Daily Demand Analysis section."""
    if len(daily_demand) == 0:
        st.warning("No demand data available for the selected date range.")
        return

    with st.expander("📊 Daily Demand Analysis", expanded=True):
        d_total = daily_demand.sum()
        d_mean = daily_demand.mean()
        d_std = daily_demand.std()
        d_cov = d_std / d_mean if d_mean > 0 else 0.0
        d_min = daily_demand.min()
        d_max = daily_demand.max()
        d_zeros = int((daily_demand == 0).sum())

        m1, m2, m3, m4, m5, m6, m7 = st.columns(7)
        m1.metric("Total Demand", f"{d_total:,.0f}")
        m2.metric("Daily Avg Demand", f"{d_mean:,.2f}")
        m3.metric("Daily Std Dev", f"{d_std:,.2f}")
        m4.metric("Daily CoV", f"{d_cov:.3f}")
        m5.metric("Daily Min Demand", f"{d_min:,.0f}")
        m6.metric("Daily Max Demand", f"{d_max:,.0f}")
        m7.metric("Zero-Demand Days", f"{d_zeros} / {len(daily_demand)}")

        # Row 1: Daily Demand Graph
        st.markdown("**Daily Demand Over Time**")
        chart_style = st.radio(
            "Chart Style:",
            ["Bar Chart", "Line Chart"],
            horizontal=True,
            key=f"daily_chart_style_{key_prefix}"
        )

        x_vals = daily_demand.index
        fig_daily = go.Figure()
        if chart_style == "Bar Chart":
            fig_daily.add_trace(go.Bar(
                x=x_vals,
                y=daily_demand.values,
                name="Daily Demand",
                marker_color='rgba(173, 216, 230, 0.85)',
                marker_line=dict(color='#3399ff', width=1)
            ))
        else:
            fig_daily.add_trace(go.Scatter(
                x=x_vals,
                y=daily_demand.values,
                mode='lines+markers',
                name="Daily Demand",
                line=dict(color='#3399ff', width=2),
                marker=dict(size=4)
            ))

        fig_daily.add_hline(
            y=d_mean,
            line_dash="dash",
            line_color="orange",
            annotation_text=f"Avg: {d_mean:,.2f}",
            annotation_font_color="orange"
        )
        fig_daily.update_layout(
            title="Daily Demand Trend",
            xaxis_title="Date",
            yaxis_title="Demand Quantity",
            height=350
        )
        st.plotly_chart(style_plotly_fig(fig_daily), use_container_width=True)

        st.divider()

        # Row 2: Daily Demand Histogram
        st.markdown("**Daily Demand Histogram**")
        d_min_f = float(d_min)
        d_max_f = float(d_max)
        d_range = d_max_f - d_min_f

        if d_range == 0:
            st.info("Daily demand is constant across all days. No histogram distribution to display.")
        else:
            h_ctrl_col, h_chart_col = st.columns([1, 3])
            with h_ctrl_col:
                daily_bin_method = st.radio(
                    "Define Bins By:",
                    ["Number of Bins", "Bin Size"],
                    key=f"daily_bin_method_{key_prefix}"
                )

                fig_daily_hist = go.Figure()
                if daily_bin_method == "Number of Bins":
                    daily_num_bins = st.number_input(
                        "Number of Bins",
                        min_value=2,
                        max_value=200,
                        value=15,
                        step=1,
                        key=f"daily_num_bins_{key_prefix}"
                    )
                    fig_daily_hist.add_trace(go.Histogram(
                        x=daily_demand.values,
                        nbinsx=int(daily_num_bins),
                        marker_color='rgba(173, 216, 230, 0.8)',
                        marker_line=dict(color='#3399ff', width=2),
                        name="Frequency"
                    ))
                    d_counts, d_edges = np.histogram(daily_demand.values, bins=int(daily_num_bins))
                else:
                    default_bin_size = max(1.0, round(d_range / 15, 1)) if d_range >= 15 else 1.0
                    daily_bin_size = st.number_input(
                        "Bin Size (Units)",
                        min_value=0.1,
                        value=float(default_bin_size),
                        step=1.0,
                        key=f"daily_bin_size_{key_prefix}"
                    )
                    fig_daily_hist.add_trace(go.Histogram(
                        x=daily_demand.values,
                        xbins=dict(start=d_min_f, end=d_max_f + daily_bin_size, size=daily_bin_size),
                        marker_color='rgba(173, 216, 230, 0.8)',
                        marker_line=dict(color='#3399ff', width=2),
                        name="Frequency"
                    ))
                    d_bins_arr = np.arange(d_min_f, d_max_f + daily_bin_size + 1e-9, daily_bin_size)
                    if len(d_bins_arr) < 2:
                        d_bins_arr = np.array([d_min_f, d_max_f + daily_bin_size])
                    d_counts, d_edges = np.histogram(daily_demand.values, bins=d_bins_arr)

            with h_chart_col:
                fig_daily_hist.update_layout(
                    title="Daily Demand Frequency Distribution",
                    xaxis_title="Daily Demand Quantity",
                    yaxis_title="Frequency (Days)",
                    bargap=0.05
                )
                st.plotly_chart(style_plotly_fig(fig_daily_hist), use_container_width=True)

            daily_freq_df = pd.DataFrame({
                "Bin Start": np.round(d_edges[:-1], 2),
                "Bin End": np.round(d_edges[1:], 2),
                "Frequency (Days)": d_counts
            })
            tot_days = daily_freq_df["Frequency (Days)"].sum()
            if tot_days > 0:
                daily_freq_df["% of Days"] = np.round((daily_freq_df["Frequency (Days)"] / tot_days) * 100, 2)
                daily_freq_df["Cumulative %"] = np.round(daily_freq_df["% of Days"].cumsum(), 2)
            else:
                daily_freq_df["% of Days"] = 0.0
                daily_freq_df["Cumulative %"] = 0.0

            with st.expander("View Daily Demand Frequency Table", expanded=False):
                st.dataframe(daily_freq_df, use_container_width=True, hide_index=True)


def auto_select_demand_distribution(hist_demand_values: np.ndarray) -> str:
    """
    Automatically selects an appropriate non-normal demand generation method
    based on historical data characteristics (zero-day frequency, CoV, sample size).
    """
    n_obs = len(hist_demand_values)
    mean_d = float(np.mean(hist_demand_values))
    std_d = float(np.std(hist_demand_values, ddof=1)) if n_obs > 1 else 0.0
    cov_d = (std_d / mean_d) if mean_d > 0 else 0.0
    zero_ratio = float(np.mean(hist_demand_values == 0))

    if std_d == 0 or mean_d == 0:
        return "Constant"
    # Intermittent / lumpy demand or rich historical sample -> Empirical Bootstrapping
    if zero_ratio >= 0.15 or cov_d > 0.5 or n_obs >= 30:
        return "Empirical Bootstrapping"
    # Short continuous positive sample -> Right-skewed Gamma fit
    return "Gamma"


def run_vectorized_monte_carlo(
    hist_demand_values: np.ndarray,
    n_sims: int,
    n_days: int,
    order_qty: int,
    rop: int,
    lead_time: int,
    annual_holding_per_unit: float,
    fixed_ordering_cost: float,
    use_cap: bool,
    max_cap: int,
    forced_model: str = "Auto",
    seed: int = 42
):
    """
    Fully vectorized Monte Carlo simulation across `n_sims` paths x `n_days` days simultaneously.
    Automatically selects a non-normal distribution matching the historical demand pattern.
    """
    rng = np.random.default_rng(seed)

    mean_d = float(np.mean(hist_demand_values))
    std_d = float(np.std(hist_demand_values, ddof=1)) if len(hist_demand_values) > 1 else 0.0

    selected_model = auto_select_demand_distribution(hist_demand_values) if forced_model == "Auto" else forced_model

    # 1. Generate (n_sims, n_days) demand matrix without normal assumption
    if selected_model == "Constant":
        demand_mat = np.full((n_sims, n_days), round(mean_d), dtype=np.float64)
    elif selected_model == "Empirical Bootstrapping":
        demand_mat = rng.choice(hist_demand_values, size=(n_sims, n_days), replace=True).astype(np.float64)
    else:  # Gamma
        if std_d > 0 and mean_d > 0:
            var_d = std_d ** 2
            theta = var_d / mean_d
            k = mean_d / theta
            demand_mat = np.rint(rng.gamma(k, theta, size=(n_sims, n_days)))
        else:
            demand_mat = np.full((n_sims, n_days), round(mean_d), dtype=np.float64)

    # 2. Vectorized state initialization across all `n_sims` runs
    init_inv = float(min(rop + (order_qty / 2.0), max_cap)) if use_cap else float(rop + (order_qty / 2.0))
    inventory = np.full(n_sims, init_inv, dtype=np.float64)

    lt = max(0, int(lead_time))
    pipeline_buf = np.zeros((n_sims, lt + 1), dtype=np.float64)

    sum_inv = np.zeros(n_sims, dtype=np.float64)
    total_demand = np.zeros(n_sims, dtype=np.float64)
    lost_sales = np.zeros(n_sims, dtype=np.float64)
    stockout_days = np.zeros(n_sims, dtype=np.int32)
    orders_placed = np.zeros(n_sims, dtype=np.int32)

    # 3. Vectorized 365-day simulation loop
    for day in range(n_days):
        slot = day % (lt + 1)

        arrived = pipeline_buf[:, slot]
        inventory += arrived
        pipeline_buf[:, slot] = 0.0

        if use_cap:
            inventory = np.minimum(inventory, float(max_cap))

        d_today = demand_mat[:, day]
        total_demand += d_today

        shortfall = np.maximum(0.0, d_today - inventory)
        lost_sales += shortfall
        stockout_days += (shortfall > 0).astype(np.int32)
        inventory = np.maximum(0.0, inventory - d_today)

        sum_inv += inventory

        pipe_total = pipeline_buf.sum(axis=1)
        inv_pos = inventory + pipe_total
        need_order = inv_pos < rop

        if np.any(need_order):
            if use_cap:
                headroom = np.maximum(0.0, float(max_cap) - inv_pos)
                qty_to_order = np.where(need_order, np.minimum(float(order_qty), headroom), 0.0)
            else:
                qty_to_order = np.where(need_order, float(order_qty), 0.0)

            placed_mask = qty_to_order > 0
            orders_placed += placed_mask.astype(np.int32)

            if lt == 0:
                inventory += qty_to_order
                if use_cap:
                    inventory = np.minimum(inventory, float(max_cap))
            else:
                arr_slot = (day + lt) % (lt + 1)
                pipeline_buf[:, arr_slot] += qty_to_order

    # 4. Path-level costs and fill rates
    avg_inv_paths = sum_inv / float(n_days)
    holding_costs = avg_inv_paths * annual_holding_per_unit
    ordering_costs = orders_placed * fixed_ordering_cost
    total_costs = holding_costs + ordering_costs

    fill_rates = np.where(
        total_demand > 0,
        ((total_demand - lost_sales) / total_demand) * 100.0,
        100.0
    )

    return {
        "selected_model": selected_model,
        "total_costs": total_costs,
        "holding_costs": holding_costs,
        "ordering_costs": ordering_costs,
        "fill_rates": fill_rates,
        "stockout_days": stockout_days,
        "avg_inv": avg_inv_paths,
        "orders_placed": orders_placed,
        "sample_mean_sim": float(np.mean(demand_mat)),
        "sample_std_sim": float(np.std(demand_mat))
    }


# ------------------------------------------------
# Page Header & Admin Check
# ------------------------------------------------
is_admin = check_is_admin()

st.title("Custom Data EOQ & Capacity Optimization")
st.write("Upload historical inventory ledger data, select your analysis period, and evaluate capacity-constrained EOQ & inventory cost risk.")

col_up, col_tmpl = st.columns([3, 1])
with col_up:
    uploaded_file = st.file_uploader(
        "Upload Inventory Data (.xlsx with SKU tabs or .csv)",
        type=["xlsx", "xls", "csv"],
        key="eoq_custom_upload"
    )
with col_tmpl:
    st.markdown("<br>", unsafe_allow_html=True)
    st.download_button(
        label="Download Format Template",
        data=generate_sample_template(),
        file_name="inventory_template.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True
    )

if uploaded_file is None:
    st.info(
        "Please upload an Excel or CSV file containing the columns: "
        "`Date`, `Opening Balance`, `Demand/Sales`, `Receiving`, and `Closing Balance`."
    )
    st.stop()

# ------------------------------------------------
# Parse Uploaded File, SKU Sheet, & Date Controls
# ------------------------------------------------
try:
    if uploaded_file.name.endswith(".csv"):
        df_raw = pd.read_csv(uploaded_file)
        selected_sku = uploaded_file.name.rsplit(".", 1)[0]
    else:
        excel_file = pd.ExcelFile(uploaded_file)
        sheet_names = excel_file.sheet_names
        selected_sku = st.sidebar.selectbox("Select SKU / Sheet", sheet_names)
        df_raw = pd.read_excel(excel_file, sheet_name=selected_sku)

    df_raw.columns = [c.strip() for c in df_raw.columns]

    if "Demand/Sales" not in df_raw.columns:
        st.error("Error: The uploaded file must contain a 'Demand/Sales' column.")
        st.stop()

    cols = list(df_raw.columns)
    default_date_idx = cols.index("Date") if "Date" in cols else 0

    c_col1, c_col2, c_col3 = st.columns([1.2, 1.3, 1.5])
    with c_col1:
        date_col = st.selectbox("Select Date Column", options=cols, index=default_date_idx)
    with c_col2:
        st.markdown("<br>", unsafe_allow_html=True)
        day_first = st.checkbox("Dates are in DD/MM/YYYY format", value=True)

    df_clean = df_raw.copy()
    df_clean[date_col] = pd.to_datetime(df_clean[date_col], dayfirst=day_first, errors="coerce")

    invalid_dates = df_clean[date_col].isna().sum()
    if invalid_dates > 0:
        st.warning(f"Dropped {invalid_dates} row(s) with invalid or missing dates.")
    df_clean = df_clean.dropna(subset=[date_col]).sort_values(date_col)

    if df_clean.empty:
        st.error("No valid dates remained after parsing. Please check the date column format.")
        st.stop()

    df_clean[date_col] = df_clean[date_col].dt.normalize()
    df_clean["Demand/Sales"] = pd.to_numeric(df_clean["Demand/Sales"], errors="coerce").fillna(0)

    # Reindex across full calendar range, filling absent dates with 0
    daily_grouped = df_clean.groupby(date_col)["Demand/Sales"].sum()
    full_date_range = pd.date_range(start=daily_grouped.index.min(), end=daily_grouped.index.max(), freq="D")
    full_daily_demand = daily_grouped.reindex(full_date_range, fill_value=0)
    full_daily_demand.index.name = "Date"

    # Date Range Filter
    file_id = f"{uploaded_file.name}_{uploaded_file.size}_{selected_sku}"
    min_dt = full_daily_demand.index.min().date()
    max_dt = full_daily_demand.index.max().date()

    with c_col3:
        date_selection = st.date_input(
            "Analysis Period (Start & End Date)",
            value=(min_dt, max_dt),
            min_value=min_dt,
            max_value=max_dt,
            key=f"date_filter_{file_id}",
            help="Filter out inactive months so demand metrics, histograms, EOQ, and simulations run only on your selected period."
        )

    if isinstance(date_selection, tuple):
        if len(date_selection) < 2:
            st.info("Select an **End Date** in the calendar to update the analysis.")
            st.stop()
        start_dt, end_dt = date_selection[0], date_selection[1]
    else:
        start_dt = end_dt = date_selection

    if start_dt > end_dt:
        st.error("Start Date must be on or before End Date.")
        st.stop()

    start_ts = pd.Timestamp(start_dt)
    end_ts = pd.Timestamp(end_dt)

    actual_daily_demand = full_daily_demand.loc[start_ts:end_ts]
    df_raw_filtered = df_clean[(df_clean[date_col] >= start_ts) & (df_clean[date_col] <= end_ts)]

    st.caption(
        f"📅 **Full File Range:** {min_dt.strftime('%d-%b-%Y')} → {max_dt.strftime('%d-%b-%Y')} ({len(full_daily_demand)} days)  |  "
        f"**Active Filtered Period:** {start_dt.strftime('%d-%b-%Y')} → {end_dt.strftime('%d-%b-%Y')} ({len(actual_daily_demand)} days)"
    )

    df_filled_display = actual_daily_demand.reset_index()
    df_filled_display.columns = ["Date", "Daily Demand"]
    df_filled_display["Date"] = df_filled_display["Date"].dt.strftime("%Y-%m-%d")

    zero_days = int((actual_daily_demand == 0).sum())
    with st.expander(
        f"📋 Data Preview: Filtered Raw Rows vs. Continuous Daily Timeline ({len(df_raw_filtered)} rows → {len(df_filled_display)} days)",
        expanded=False
    ):
        t_col1, t_col2 = st.columns(2)
        with t_col1:
            st.markdown(f"**📄 Filtered Raw Data ({len(df_raw_filtered)} rows)**")
            st.dataframe(df_raw_filtered, use_container_width=True, height=300, hide_index=True)
        with t_col2:
            st.markdown(f"**📅 Date-Filled Daily Data ({len(df_filled_display)} days | {zero_days} zero-demand days)**")
            st.dataframe(df_filled_display, use_container_width=True, height=300, hide_index=True)

except Exception as e:
    st.error(f"Error processing uploaded file: {e}")
    st.stop()

# ------------------------------------------------
# Extract Filtered Demand & Inventory Stats
# ------------------------------------------------
calendar_days = len(actual_daily_demand)
avg_daily_demand = float(actual_daily_demand.mean())

if "Closing Balance" in df_raw_filtered.columns and not df_raw_filtered.empty:
    hist_max_inv = int(pd.to_numeric(df_raw_filtered["Closing Balance"], errors="coerce").fillna(0).max())
else:
    hist_max_inv = int(max(avg_daily_demand * 15, 100))

# ------------------------------------------------
# Sidebar Cost, Capacity & Policy Inputs
# ------------------------------------------------
st.sidebar.divider()
st.sidebar.header("Cost Parameters")
fixed_ordering_cost = st.sidebar.number_input("Fixed Ordering Cost ($ / order)", min_value=0.0, value=500.0, step=50.0)
unit_value = st.sidebar.number_input("Per Unit Cost ($)", min_value=0.01, value=100.0, step=10.0)
holding_cost_pct = st.sidebar.number_input("Annual Holding Cost (% of Unit Cost)", min_value=0.1, value=20.0, step=1.0)

st.sidebar.divider()
st.sidebar.header("Capacity & Policy Constraints")
use_capacity_constraint = st.sidebar.checkbox("Enable Maximum Capacity Constraint", value=True)
default_cap = max(int(hist_max_inv * 1.1), 100)
max_capacity = st.sidebar.number_input(
    "Maximum Storage Capacity (Units)",
    min_value=1,
    value=default_cap,
    step=100,
    disabled=not use_capacity_constraint,
    help="Hard upper limit on order size and on-hand inventory capacity."
)

rop = st.sidebar.number_input("Reorder Point (ROP) for Simulation", min_value=0, value=int(avg_daily_demand * 5), step=50)
lead_time = st.sidebar.number_input("Lead Time (Days)", min_value=0, value=3, step=1)

# ------------------------------------------------
# Section 1: Daily Demand Analysis
# ------------------------------------------------
st.divider()
render_daily_demand_analysis(actual_daily_demand, key_prefix=f"eoq_{selected_sku}")

# ------------------------------------------------
# Section 2: Theoretical EOQ, Graph & Cost Data Table
# ------------------------------------------------
st.divider()
st.subheader(f"Constrained EOQ & Theoretical Cost Analysis — {selected_sku}")

annual_demand = avg_daily_demand * 365
annual_holding_cost_per_unit = unit_value * (holding_cost_pct / 100.0)

if annual_holding_cost_per_unit > 0 and fixed_ordering_cost > 0 and annual_demand > 0:
    unconstrained_eoq = math.sqrt((2 * annual_demand * fixed_ordering_cost) / annual_holding_cost_per_unit)

    if use_capacity_constraint:
        effective_eoq = min(unconstrained_eoq, float(max_capacity))
        is_constrained = unconstrained_eoq > max_capacity
    else:
        effective_eoq = unconstrained_eoq
        is_constrained = False

    def calc_policy_costs(q_val):
        orders = annual_demand / q_val
        avg_inv = q_val / 2.0
        hold = avg_inv * annual_holding_cost_per_unit
        order = orders * fixed_ordering_cost
        return orders, avg_inv, hold, order, hold + order

    unc_orders, unc_avg_inv, unc_hold, unc_ord, unc_total = calc_policy_costs(unconstrained_eoq)
    eff_orders, eff_avg_inv, eff_hold, eff_ord, eff_total = calc_policy_costs(effective_eoq)
    capacity_penalty = eff_total - unc_total

    if is_constrained:
        st.warning(
            f"**Capacity Constraint Active:** Theoretical EOQ ({unconstrained_eoq:,.0f} units) exceeds "
            f"Maximum Capacity ({max_capacity:,.0f} units). Order quantity is capped at **{effective_eoq:,.0f} units**, "
            f"adding **${capacity_penalty:,.0f}/year** in extra ordering costs."
        )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Theoretical EOQ", f"{unconstrained_eoq:,.0f} units")
    c2.metric(
        "Constrained Order Qty",
        f"{effective_eoq:,.0f} units",
        delta=f"{effective_eoq - unconstrained_eoq:,.0f} units" if is_constrained else "Unconstrained",
        delta_color="inverse" if is_constrained else "off"
    )
    c3.metric("Orders / Year", f"{eff_orders:,.1f}")
    c4.metric("Constrained Avg Inventory", f"{eff_avg_inv:,.0f} units")

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Annual Holding Cost", f"${eff_hold:,.0f}")
    c6.metric("Annual Ordering Cost", f"${eff_ord:,.0f}")
    c7.metric("Total Annual Inv. Cost", f"${eff_total:,.0f}")
    c8.metric("Capacity Cost Penalty", f"${capacity_penalty:,.0f}")

    # Generate Cost Curve Data
    q_min = max(1, int(round(unconstrained_eoq * 0.2)))
    q_max = max(q_min + 10, int(round(max(unconstrained_eoq * 2, max_capacity * 1.15 if use_capacity_constraint else 0))))
    q_range = np.unique(np.linspace(q_min, q_max, 20).round().astype(int))

    cost_rows = []
    for q in q_range:
        n_ord, a_inv, h_cost, o_cost, t_cost = calc_policy_costs(float(q))
        cost_rows.append({
            "Order Quantity": int(q),
            "No of Orders": n_ord,
            "Average Inventory": a_inv,
            "Holding Cost ($)": h_cost,
            "Ordering Cost ($)": o_cost,
            "Total Inventory Cost ($)": t_cost,
            "Status": "Exceeds Capacity" if (use_capacity_constraint and q > max_capacity) else "Within Capacity"
        })

    df_costs = pd.DataFrame(cost_rows)

    fig_eoq = go.Figure()
    fig_eoq.add_trace(go.Scatter(x=df_costs["Order Quantity"], y=df_costs["Holding Cost ($)"], mode="lines", name="Holding Cost", line=dict(color="orange")))
    fig_eoq.add_trace(go.Scatter(x=df_costs["Order Quantity"], y=df_costs["Ordering Cost ($)"], mode="lines", name="Ordering Cost", line=dict(color="cyan")))
    fig_eoq.add_trace(go.Scatter(x=df_costs["Order Quantity"], y=df_costs["Total Inventory Cost ($)"], mode="lines", name="Total Cost", line=dict(color="lightgreen", width=3)))

    fig_eoq.add_vline(
        x=unconstrained_eoq, line_dash="dash", line_color="white",
        annotation_text=f"EOQ: {unconstrained_eoq:,.0f}", annotation_position="top right"
    )

    if use_capacity_constraint:
        fig_eoq.add_vline(
            x=max_capacity, line_dash="dot", line_color="#FF4B4B",
            annotation_text=f"Max Capacity: {max_capacity:,.0f}", annotation_position="bottom right"
        )
        fig_eoq.add_vrect(
            x0=max_capacity, x1=q_max,
            fillcolor="#FF4B4B", opacity=0.12, line_width=0,
            annotation_text="Exceeds Capacity", annotation_position="top left"
        )

    fig_eoq.update_layout(
        title="Inventory Costs vs. Order Quantity",
        xaxis_title="Order Quantity (Units)",
        yaxis_title="Annual Cost ($)"
    )
    st.plotly_chart(style_plotly_fig(fig_eoq), use_container_width=True)

    # Cost Data Table directly below EOQ graph
    st.markdown("#### Cost Data Table")
    display_cols = [
        "Order Quantity",
        "No of Orders",
        "Average Inventory",
        "Holding Cost ($)",
        "Ordering Cost ($)",
        "Total Inventory Cost ($)"
    ]
    if use_capacity_constraint:
        display_cols.append("Status")

    st.dataframe(
        df_costs[display_cols].style.format({
            "Order Quantity": "{:,d}",
            "No of Orders": "{:,.1f}",
            "Average Inventory": "{:,.1f}",
            "Holding Cost ($)": "${:,.0f}",
            "Ordering Cost ($)": "${:,.0f}",
            "Total Inventory Cost ($)": "${:,.0f}"
        }),
        use_container_width=True,
        hide_index=True
    )

else:
    st.warning("Ensure Average Daily Demand in your selected date range, Per Unit Cost, Holding Cost %, and Fixed Ordering Cost are all greater than 0.")
    st.stop()

# ------------------------------------------------
# Section 3: Real-World Demand Simulation (Simplified for Beginners, Full Controls for Admin)
# ------------------------------------------------
st.divider()
st.subheader("Real-World Inventory Cost & Service Simulation")
st.caption("Simulated demand pattern is automatically modeled from your historical data (accounting for daily demand variability and zero-sale days).")

# Beginner-facing inputs (Clean & intuitive)
sim_c1, sim_c2 = st.columns(2)
with sim_c1:
    default_sim_q = int(round(effective_eoq))
    sim_q = st.number_input(
        "Order Quantity to Simulate (Units)",
        min_value=1,
        max_value=int(max_capacity) if use_capacity_constraint else 10_000_000,
        value=min(default_sim_q, int(max_capacity)) if use_capacity_constraint else default_sim_q,
        step=25
    )
with sim_c2:
    confidence_pct = st.number_input(
        "Cost Confidence Level (%) — Probability cost stays within limit",
        min_value=50.0,
        max_value=99.9,
        value=90.0,
        step=1.0,
        help="For example, 90% means there is a 90% chance that your annual total inventory cost will stay within the calculated limit."
    )

# Default production simulation parameters (hidden from non-admin users)
n_simulations = 10000
forced_model = "Auto"
sim_seed = 42

# Admin-only advanced engine controls
if is_admin:
    with st.expander("🛠️ Admin Simulation Settings", expanded=False):
        adm_c1, adm_c2, adm_c3 = st.columns(3)
        with adm_c1:
            n_simulations = st.number_input(
                "Number of Simulations (365 days each)",
                min_value=1000,
                max_value=50000,
                value=10000,
                step=1000
            )
        with adm_c2:
            forced_model = st.selectbox(
                "Demand Distribution Model",
                ["Auto", "Empirical Bootstrapping", "Gamma", "Constant"]
            )
        with adm_c3:
            sim_seed = st.number_input("Random Seed", min_value=0, value=42, step=1)

if st.button("Simulate Inventory Performance", type="primary"):
    with st.spinner("Simulating 365-day demand scenarios..."):
        mc_res = run_vectorized_monte_carlo(
            hist_demand_values=actual_daily_demand.to_numpy(dtype=np.float64),
            n_sims=int(n_simulations),
            n_days=365,
            order_qty=int(sim_q),
            rop=int(rop),
            lead_time=int(lead_time),
            annual_holding_per_unit=annual_holding_cost_per_unit,
            fixed_ordering_cost=fixed_ordering_cost,
            use_cap=use_capacity_constraint,
            max_cap=int(max_capacity),
            forced_model=forced_model,
            seed=int(sim_seed)
        )

    total_costs = mc_res["total_costs"]
    holding_costs = mc_res["holding_costs"]
    ordering_costs = mc_res["ordering_costs"]
    fill_rates = mc_res["fill_rates"]
    stockout_days = mc_res["stockout_days"]

    cost_limit_conf = float(np.percentile(total_costs, confidence_pct))
    cost_mean = float(np.mean(total_costs))
    cost_median = float(np.median(total_costs))
    cost_min = float(np.min(total_costs))
    cost_max = float(np.max(total_costs))

    fr_mean = float(np.mean(fill_rates))
    fr_median = float(np.median(fill_rates))
    fr_conf_floor = float(np.percentile(fill_rates, 100.0 - confidence_pct))
    fr_min = float(np.min(fill_rates))
    avg_stockout_days = float(np.mean(stockout_days))

    st.success(
        f"**{confidence_pct:g}% Confidence Limit:** There is a **{confidence_pct:g}% chance** that your "
        f"annual Total Inventory Cost will stay within **${cost_limit_conf:,.0f}**."
    )

    if is_admin:
        st.info(
            f"**Admin Diagnostics:** Model Selected = `{mc_res['selected_model']}` | "
            f"Runs = `{int(n_simulations):,}` | "
            f"Simulated Daily Avg = `{mc_res['sample_mean_sim']:.2f}` | "
            f"Simulated Daily Std Dev = `{mc_res['sample_std_sim']:.2f}`"
        )

    # Row 1: Cost Risk Metrics
    st.markdown("#### Annual Inventory Cost Outlook")
    cm1, cm2, cm3, cm4, cm5 = st.columns(5)
    cm1.metric(
        f"{confidence_pct:g}% Chance Cost Limit",
        f"${cost_limit_conf:,.0f}",
        delta=f"+${cost_limit_conf - cost_mean:,.0f} vs Expected",
        delta_color="off"
    )
    cm2.metric("Expected (Average) Cost", f"${cost_mean:,.0f}")
    cm3.metric("Typical (Median) Cost", f"${cost_median:,.0f}")
    cm4.metric("Lowest Simulated Cost", f"${cost_min:,.0f}")
    cm5.metric("Highest Simulated Cost", f"${cost_max:,.0f}")

    # Row 2: Service & Fill Rate Metrics
    st.markdown("#### Customer Service & Fill Rate Outlook")
    fm1, fm2, fm3, fm4, fm5 = st.columns(5)
    fm1.metric("Expected Fill Rate", f"{fr_mean:.2f}%")
    fm2.metric("Typical (Median) Fill Rate", f"{fr_median:.2f}%")
    fm3.metric(f"{confidence_pct:g}% Confidence Min Fill Rate", f"{fr_conf_floor:.2f}%")
    fm4.metric("Worst-Case Fill Rate", f"{fr_min:.2f}%")
    fm5.metric("Avg Stockout Days / Yr", f"{avg_stockout_days:.1f} days")

    # Charts
    chart_c1, chart_c2 = st.columns(2)

    with chart_c1:
        fig_cost_dist = go.Figure()
        fig_cost_dist.add_trace(go.Histogram(
            x=total_costs,
            nbinsx=40,
            marker_color='rgba(173, 216, 230, 0.8)',
            marker_line=dict(color='#3399ff', width=1.5),
            name="Annual Cost"
        ))
        fig_cost_dist.add_vline(
            x=cost_limit_conf,
            line_dash="dash",
            line_color="#FF4B4B",
            annotation_text=f"{confidence_pct:g}% Limit: ${cost_limit_conf:,.0f}",
            annotation_position="top right"
        )
        fig_cost_dist.add_vline(
            x=cost_mean,
            line_dash="dot",
            line_color="orange",
            annotation_text=f"Avg: ${cost_mean:,.0f}",
            annotation_position="top left"
        )
        fig_cost_dist.update_layout(
            title="Annual Total Inventory Cost Range",
            xaxis_title="Annual Total Inventory Cost ($)",
            yaxis_title="Scenario Frequency"
        )
        st.plotly_chart(style_plotly_fig(fig_cost_dist), use_container_width=True)

    with chart_c2:
        fig_fr_dist = go.Figure()
        fig_fr_dist.add_trace(go.Histogram(
            x=fill_rates,
            nbinsx=35,
            marker_color='rgba(144, 238, 144, 0.75)',
            marker_line=dict(color='lightgreen', width=1.5),
            name="Fill Rate"
        ))
        fig_fr_dist.add_vline(
            x=fr_mean,
            line_dash="dash",
            line_color="cyan",
            annotation_text=f"Avg Fill Rate: {fr_mean:.2f}%",
            annotation_position="top left"
        )
        fig_fr_dist.update_layout(
            title="Annual Fill Rate Range",
            xaxis_title="Fill Rate (%)",
            yaxis_title="Scenario Frequency"
        )
        st.plotly_chart(style_plotly_fig(fig_fr_dist), use_container_width=True)

    # Admin-only detailed percentile table
    if is_admin:
        with st.expander("🛠️ Admin: Full Monte Carlo Percentile Table"):
            pct_levels = [10, 25, 50, 75, 90, 95, 99]
            if confidence_pct not in pct_levels:
                pct_levels = sorted(pct_levels + [confidence_pct])

            summary_rows = []
            for p in pct_levels:
                summary_rows.append({
                    "Percentile": f"{p:g}th",
                    "Total Inventory Cost ($)": np.percentile(total_costs, p),
                    "Holding Cost ($)": np.percentile(holding_costs, p),
                    "Ordering Cost ($)": np.percentile(ordering_costs, p),
                    "Average Inventory (Units)": np.percentile(mc_res["avg_inv"], p),
                    "Orders Placed / Yr": np.percentile(mc_res["orders_placed"], p),
                    "Fill Rate (%)": np.percentile(fill_rates, 100.0 - p),
                    "Stockout Days / Yr": np.percentile(stockout_days, p)
                })

            df_mc_summary = pd.DataFrame(summary_rows)
            st.dataframe(
                df_mc_summary.style.format({
                    "Total Inventory Cost ($)": "${:,.0f}",
                    "Holding Cost ($)": "${:,.0f}",
                    "Ordering Cost ($)": "${:,.0f}",
                    "Average Inventory (Units)": "{:,.1f}",
                    "Orders Placed / Yr": "{:,.1f}",
                    "Fill Rate (%)": "{:.2f}%",
                    "Stockout Days / Yr": "{:.1f}"
                }),
                use_container_width=True,
                hide_index=True
            )
