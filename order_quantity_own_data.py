import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import math
import io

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
    """Collapsible Daily Demand Analysis section ported from demand_analysis."""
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


# ------------------------------------------------
# Page Header & File Upload
# ------------------------------------------------
st.title("Custom Data EOQ & Capacity Optimization")
st.write("Upload historical inventory ledger data, select your analysis period, and compute capacity-constrained EOQ & simulations.")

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

    # Date Column & Format Controls
    cols = list(df_raw.columns)
    default_date_idx = cols.index("Date") if "Date" in cols else 0

    c_col1, c_col2, c_col3 = st.columns([1.2, 1.3, 1.5])
    with c_col1:
        date_col = st.selectbox("Select Date Column", options=cols, index=default_date_idx)
    with c_col2:
        st.markdown("<br>", unsafe_allow_html=True)
        day_first = st.checkbox("Dates are in DD/MM/YYYY format", value=True)

    # Clean & Parse Dates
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

    # Group by date and reindex across full calendar date range, filling absent dates with 0
    daily_grouped = df_clean.groupby(date_col)["Demand/Sales"].sum()
    full_date_range = pd.date_range(start=daily_grouped.index.min(), end=daily_grouped.index.max(), freq="D")
    full_daily_demand = daily_grouped.reindex(full_date_range, fill_value=0)
    full_daily_demand.index.name = "Date"

    # Date Range Filter (Trim inactive pre-launch/post-cycle periods)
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

    # Filtered continuous daily demand series (absent dates = 0)
    actual_daily_demand = full_daily_demand.loc[start_ts:end_ts]
    df_raw_filtered = df_clean[(df_clean[date_col] >= start_ts) & (df_clean[date_col] <= end_ts)]

    st.caption(
        f"📅 **Full File Range:** {min_dt.strftime('%d-%b-%Y')} → {max_dt.strftime('%d-%b-%Y')} ({len(full_daily_demand)} days)  |  "
        f"**Active Filtered Period:** {start_dt.strftime('%d-%b-%Y')} → {end_dt.strftime('%d-%b-%Y')} ({len(actual_daily_demand)} days)"
    )

    # Data Preview: Filtered Raw Rows vs. Continuous Date-Filled Timeline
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
std_daily_demand = float(actual_daily_demand.std(ddof=1)) if calendar_days > 1 else 0.0
cov = (std_daily_demand / avg_daily_demand) if avg_daily_demand > 0 else 0.0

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
# Section 1: Daily Demand Analysis (Filtered & Zero-Filled)
# ------------------------------------------------
st.divider()
render_daily_demand_analysis(actual_daily_demand, key_prefix=f"eoq_{selected_sku}")

# ------------------------------------------------
# Section 2: Theoretical EOQ & Capacity Constraint Analysis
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

    # Cost Curve Plot
    max_plot_q = max(unconstrained_eoq * 2, (max_capacity * 1.25 if use_capacity_constraint else 0), 20)
    q_range = np.linspace(max(1, effective_eoq * 0.2), max_plot_q, 40)

    cost_rows = []
    for q in q_range:
        n_ord, a_inv, h_cost, o_cost, t_cost = calc_policy_costs(q)
        cost_rows.append([q, n_ord, a_inv, h_cost, o_cost, t_cost])

    df_costs = pd.DataFrame(cost_rows, columns=[
        "Order Quantity", "No of Orders", "Average Inventory",
        "Holding Cost ($)", "Ordering Cost ($)", "Total Inventory Cost ($)"
    ])

    fig_eoq = go.Figure()
    fig_eoq.add_trace(go.Scatter(x=df_costs["Order Quantity"], y=df_costs["Holding Cost ($)"], mode="lines", name="Holding Cost", line=dict(color="orange")))
    fig_eoq.add_trace(go.Scatter(x=df_costs["Order Quantity"], y=df_costs["Ordering Cost ($)"], mode="lines", name="Ordering Cost", line=dict(color="cyan")))
    fig_eoq.add_trace(go.Scatter(x=df_costs["Order Quantity"], y=df_costs["Total Inventory Cost ($)"], mode="lines", name="Total Cost", line=dict(color="lightgreen", width=3)))

    fig_eoq.add_vline(
        x=unconstrained_eoq, line_dash="dash", line_color="white",
        annotation_text=f"Theoretical EOQ: {unconstrained_eoq:,.0f}", annotation_position="top right"
    )

    if use_capacity_constraint:
        fig_eoq.add_vline(
            x=max_capacity, line_dash="dot", line_color="#FF4B4B",
            annotation_text=f"Max Capacity: {max_capacity:,.0f}", annotation_position="bottom right"
        )
        fig_eoq.add_vrect(
            x0=max_capacity, x1=max_plot_q,
            fillcolor="#FF4B4B", opacity=0.12, line_width=0,
            annotation_text="Infeasible (Exceeds Capacity)", annotation_position="top left"
        )

    fig_eoq.update_layout(
        title="Annual Inventory Costs vs. Order Quantity (with Capacity Constraint)",
        xaxis_title="Order Quantity (Units)",
        yaxis_title="Annual Cost ($)"
    )
    st.plotly_chart(style_plotly_fig(fig_eoq), use_container_width=True)

else:
    st.warning("Ensure Average Daily Demand in your selected date range, Per Unit Cost, Holding Cost %, and Fixed Ordering Cost are all greater than 0.")
    st.stop()

# ------------------------------------------------
# Section 3: Operational Simulation (Continuous Review with Capacity Cap)
# ------------------------------------------------
st.divider()
st.subheader("Capacity-Constrained Operational Simulation")
st.write("Simulate inventory performance using either your selected historical date range or a 365-day stochastic demand projection.")

sim_col1, sim_col2 = st.columns(2)
with sim_col1:
    sim_mode = st.radio(
        "Demand Source for Simulation",
        ["365-Day Stochastic Projection (from Selected Period Stats)", "Exact Selected Period Demand Sequence"]
    )
with sim_col2:
    default_sim_q = int(round(effective_eoq))
    sim_q = st.number_input(
        "Order Quantity to Simulate (Units)",
        min_value=1,
        max_value=int(max_capacity) if use_capacity_constraint else 10_000_000,
        value=min(default_sim_q, int(max_capacity)) if use_capacity_constraint else default_sim_q,
        step=25
    )

if st.button("Run Simulation", type="primary"):
    if sim_mode == "Exact Selected Period Demand Sequence":
        sim_demand = actual_daily_demand.to_numpy(dtype=int)
        sim_dates = actual_daily_demand.index.tolist()
        if "Opening Balance" in df_raw_filtered.columns and not df_raw_filtered.empty:
            raw_ob = int(pd.to_numeric(df_raw_filtered["Opening Balance"], errors="coerce").fillna(0).iloc[0])
            opening_inv = min(raw_ob, int(max_capacity)) if use_capacity_constraint else raw_ob
        else:
            opening_inv = int(min(rop + (sim_q / 2), max_capacity)) if use_capacity_constraint else int(rop + (sim_q / 2))
    else:
        sim_days = 365
        sim_dates = list(range(1, sim_days + 1))
        if cov == 0:
            sim_demand = np.full(sim_days, int(round(avg_daily_demand)))
        else:
            np.random.seed(42)
            var = std_daily_demand ** 2
            theta = var / avg_daily_demand
            k = avg_daily_demand / theta
            sim_demand = np.random.gamma(k, theta, sim_days).round().astype(int)
        opening_inv = int(min(rop + (sim_q / 2), max_capacity)) if use_capacity_constraint else int(rop + (sim_q / 2))

    inventory = opening_inv
    pipeline = []
    phys_balances = []
    lost_sales = 0
    stockout_days = 0
    capacity_overflow_units = 0
    total_demand_sim = 0
    total_orders_placed = 0

    for day_idx, demand_today in enumerate(sim_demand):
        total_demand_sim += demand_today

        # Receive arriving shipments
        arrived = sum(qty for arr_day, qty in pipeline if arr_day == day_idx)
        pipeline = [(arr_day, qty) for arr_day, qty in pipeline if arr_day > day_idx]
        inventory += arrived

        # Check physical storage overflow on receipt
        if use_capacity_constraint and inventory > max_capacity:
            capacity_overflow_units += (inventory - max_capacity)
            inventory = max_capacity

        # Fulfill daily demand
        if inventory >= demand_today:
            inventory -= demand_today
        else:
            lost_sales += (demand_today - inventory)
            stockout_days += 1
            inventory = 0

        phys_balances.append(inventory)

        # Continuous review reorder check
        inv_position = inventory + sum(qty for arr_day, qty in pipeline)
        if inv_position < rop:
            order_qty = sim_q
            if use_capacity_constraint:
                available_headroom = max(0, max_capacity - inv_position)
                order_qty = min(sim_q, available_headroom)

            if order_qty > 0:
                pipeline.append((day_idx + int(lead_time), order_qty))
                total_orders_placed += 1

    sim_horizon_days = len(sim_demand)
    annualization_factor = 365.0 / sim_horizon_days

    total_fulfilled = total_demand_sim - lost_sales
    fill_rate = (total_fulfilled / total_demand_sim * 100.0) if total_demand_sim > 0 else 100.0
    avg_inv_sim = float(np.mean(phys_balances))
    max_inv_sim = int(np.max(phys_balances))

    sim_holding_annual = avg_inv_sim * annual_holding_cost_per_unit
    sim_ordering_annual = (total_orders_placed * fixed_ordering_cost) * annualization_factor
    sim_total_annual = sim_holding_annual + sim_ordering_annual

    st.markdown(f"#### Simulation Results ({sim_horizon_days} Days | Order Qty: {sim_q:,.0f} units)")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Fill Rate", f"{fill_rate:.2f}%")
    m2.metric("Stockout Days", f"{stockout_days} days")
    m3.metric("Missed Sales", f"{lost_sales:,.0f} units")
    m4.metric("Peak Inventory Reached", f"{max_inv_sim:,.0f} units")

    m5, m6, m7, m8 = st.columns(4)
    m5.metric("Orders Placed (Horizon)", f"{total_orders_placed}")
    m6.metric("Annualized Holding Cost", f"${sim_holding_annual:,.0f}")
    m7.metric("Annualized Ordering Cost", f"${sim_ordering_annual:,.0f}")
    m8.metric("Annualized Total Cost", f"${sim_total_annual:,.0f}")

    if use_capacity_constraint and capacity_overflow_units > 0:
        st.warning(f"Note: {capacity_overflow_units:,.0f} units exceeded max capacity upon delivery (consider lowering ROP).")

    fig_sim = go.Figure()
    fig_sim.add_trace(go.Scatter(x=sim_dates, y=phys_balances, mode="lines", name="Simulated Inventory", line=dict(color="lightgreen")))
    fig_sim.add_hline(y=rop, line_dash="dash", line_color="cyan", annotation_text=f"ROP: {rop:,.0f}")
    if use_capacity_constraint:
        fig_sim.add_hline(y=max_capacity, line_dash="dot", line_color="#FF4B4B", annotation_text=f"Max Cap: {max_capacity:,.0f}")
    fig_sim.update_layout(title="Simulated Inventory Trajectory", xaxis_title="Day / Date", yaxis_title="On-Hand Units")
    st.plotly_chart(style_plotly_fig(fig_sim), use_container_width=True)
