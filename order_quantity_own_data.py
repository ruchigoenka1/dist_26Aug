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
    fig.update_xaxes(showline=True, linewidth=1, linecolor='gray', gridcolor='#2b2b2b')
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


def prepare_daily_series(df: pd.DataFrame) -> pd.DataFrame:
    """
    Normalizes uploaded ledger data into a continuous daily time series
    so zero-sale calendar days are properly accounted for in daily averages & COV.
    """
    df = df.copy()
    df.columns = [c.strip() for c in df.columns]
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values("Date")

    # Aggregate in case there are multiple transactions on the same date
    daily_agg = df.groupby("Date", as_index=False).agg({
        "Opening Balance": "first",
        "Demand/Sales": "sum",
        "Receiving": "sum",
        "Closing Balance": "last"
    })

    # Reindex across the full calendar date span
    full_idx = pd.date_range(daily_agg["Date"].min(), daily_agg["Date"].max(), freq="D")
    daily_full = daily_agg.set_index("Date").reindex(full_idx)
    daily_full.index.name = "Date"

    daily_full["Demand/Sales"] = daily_full["Demand/Sales"].fillna(0)
    daily_full["Receiving"] = daily_full["Receiving"].fillna(0)
    daily_full["Closing Balance"] = daily_full["Closing Balance"].ffill().fillna(0)
    daily_full["Opening Balance"] = daily_full["Opening Balance"].fillna(daily_full["Closing Balance"])

    return daily_full.reset_index()


# ------------------------------------------------
# Page Header & File Upload
# ------------------------------------------------
st.title("Custom Data EOQ & Capacity Optimization")
st.write("Upload historical inventory ledger data to compute demand statistics, constrained Economic Order Quantity (EOQ), and policy simulations.")

col_up, col_tmpl = st.columns([3, 1])
with col_up:
    uploaded_file = st.file_uploader(
        "Upload Inventory Data (.xlsx with SKU tabs or .csv)",
        type=["xlsx", "xls", "csv"]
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
# Parse Uploaded File & SKU Sheet Selection
# ------------------------------------------------
try:
    if uploaded_file.name.endswith(".csv"):
        raw_df = pd.read_csv(uploaded_file)
        selected_sku = uploaded_file.name.rsplit(".", 1)[0]
    else:
        excel_file = pd.ExcelFile(uploaded_file)
        sheet_names = excel_file.sheet_names
        selected_sku = st.sidebar.selectbox("Select SKU / Sheet", sheet_names)
        raw_df = pd.read_excel(excel_file, sheet_name=selected_sku)

    required_cols = {"Date", "Opening Balance", "Demand/Sales", "Receiving", "Closing Balance"}
    missing_cols = required_cols - set(c.strip() for c in raw_df.columns)
    if missing_cols:
        st.error(f"Uploaded sheet is missing required columns: {', '.join(missing_cols)}")
        st.stop()

    daily_df = prepare_daily_series(raw_df)

except Exception as e:
    st.error(f"Error reading uploaded file: {e}")
    st.stop()

# ------------------------------------------------
# Extract Historical Demand & Inventory Stats
# ------------------------------------------------
calendar_days = len(daily_df)
total_hist_demand = float(daily_df["Demand/Sales"].sum())
avg_daily_demand = float(daily_df["Demand/Sales"].mean())
std_daily_demand = float(daily_df["Demand/Sales"].std(ddof=1)) if calendar_days > 1 else 0.0
cov = (std_daily_demand / avg_daily_demand) if avg_daily_demand > 0 else 0.0
hist_max_inv = int(daily_df["Closing Balance"].max())
hist_avg_inv = float(daily_df["Closing Balance"].mean())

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
# Historical Data Summary Section
# ------------------------------------------------
st.divider()
st.subheader(f"Historical Data Overview — {selected_sku}")

h1, h2, h3, h4, h5 = st.columns(5)
h1.metric("Date Span", f"{calendar_days} days")
h2.metric("Avg Daily Demand", f"{avg_daily_demand:,.2f} units")
h3.metric("Annualized Demand", f"{avg_daily_demand * 365:,.0f} units")
h4.metric("Demand COV", f"{cov:.2f}")
h5.metric("Hist. Peak Inventory", f"{hist_max_inv:,.0f} units")

with st.expander("View Uploaded Ledger & Historical Inventory Trend"):
    fig_hist = go.Figure()
    fig_hist.add_trace(go.Scatter(
        x=daily_df["Date"], y=daily_df["Closing Balance"],
        mode="lines", name="Closing Balance", line=dict(color="cyan", width=2)
    ))
    fig_hist.add_trace(go.Bar(
        x=daily_df["Date"], y=daily_df["Demand/Sales"],
        name="Daily Demand", marker_color="orange", opacity=0.6
    ))
    if use_capacity_constraint:
        fig_hist.add_hline(
            y=max_capacity, line_dash="dash", line_color="#FF4B4B",
            annotation_text=f"Max Capacity: {max_capacity:,.0f}", annotation_position="top left"
        )
    fig_hist.update_layout(title=f"{selected_sku}: Historical Inventory & Demand", xaxis_title="Date", yaxis_title="Units")
    st.plotly_chart(style_plotly_fig(fig_hist), use_container_width=True)
    st.dataframe(raw_df, use_container_width=True, hide_index=True)

# ------------------------------------------------
# Theoretical EOQ & Capacity Constraint Analysis
# ------------------------------------------------
st.divider()
st.subheader("Constrained EOQ & Theoretical Cost Analysis")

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

    # Metrics for Unconstrained vs Constrained EOQ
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
        # Shade infeasible region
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
    st.warning("Ensure Average Daily Demand, Per Unit Cost, Holding Cost %, and Fixed Ordering Cost are all greater than 0.")
    st.stop()

# ------------------------------------------------
# Operational Simulation (Continuous Review with Capacity Cap)
# ------------------------------------------------
st.divider()
st.subheader("Capacity-Constrained Operational Simulation")
st.write("Simulate inventory performance using either your uploaded demand sequence or a 365-day stochastic demand projection.")

sim_col1, sim_col2 = st.columns(2)
with sim_col1:
    sim_mode = st.radio(
        "Demand Source for Simulation",
        ["365-Day Stochastic Projection (from Uploaded Stats)", "Exact Uploaded Historical Demand Sequence"]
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
    if sim_mode == "Exact Uploaded Historical Demand Sequence":
        sim_demand = daily_df["Demand/Sales"].to_numpy(dtype=int)
        sim_dates = daily_df["Date"].tolist()
        opening_inv = int(daily_df["Opening Balance"].iloc[0])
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
                # Cap order so inventory position never exceeds max_capacity
                available_headroom = max(0, max_capacity - inv_position)
                order_qty = min(sim_q, available_headroom)

            if order_qty > 0:
                pipeline.append((day_idx + int(lead_time), order_qty))
                total_orders_placed += 1

    # Annualize simulation costs if historical window != 365 days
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
