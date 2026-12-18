import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go

# ------------------------------------------------
# Page Config & Dark Theme Styling
# ------------------------------------------------
st.set_page_config(page_title="SKU Velocity Analyzer", layout="wide")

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

# ------------------------------------------------
# Demand Pattern Classification (Syntetos-Boylan)
# ------------------------------------------------
def classify_demand_pattern(adi, cv2):
    if adi < 1.32 and cv2 < 0.49:
        return "Smooth", "Steady, predictable daily movement."
    elif adi >= 1.32 and cv2 < 0.49:
        return "Intermittent", "Gaps between orders, but consistent order sizes."
    elif adi < 1.32 and cv2 >= 0.49:
        return "Erratic", "Frequent orders, but highly variable quantities."
    else:
        return "Lumpy", "Long gaps between orders AND erratic order sizes."

# ------------------------------------------------
# Main UI
# ------------------------------------------------
st.title("⚡ SKU Velocity & Demand Cadence Analyzer")
st.write("Upload your historical SKU data to measure movement velocity, order cadence, momentum, and inventory turnover.")

uploaded_file = st.file_uploader("Upload Historical Data (CSV or Excel)", type=["csv", "xlsx", "xls"])

if uploaded_file is not None:
    try:
        if uploaded_file.name.endswith('.csv'):
            df_raw = pd.read_csv(uploaded_file)
        else:
            df_raw = pd.read_excel(uploaded_file)

        df_raw = df_raw.dropna(how='all').copy()
        cols = list(df_raw.columns)
        lower_cols = {c: str(c).strip().lower() for c in cols}

        # Smart column defaults matching existing app format
        default_date_idx = next((i for i, c in enumerate(cols) if "date" in lower_cols[c]), 0)
        demand_candidates = [c for c in cols if any(k in lower_cols[c] for k in ["demand", "sales", "outward", "issue"])]
        closing_candidates = [c for c in cols if "closing" in lower_cols[c] and "pipeline" not in lower_cols[c]]

        st.sidebar.header("Data & Velocity Settings")
        date_col = st.sidebar.selectbox("Date Column", options=cols, index=default_date_idx)
        date_pref = st.sidebar.selectbox(
            "Date Format Order",
            ["Auto-Detect (Day-First Default)", "Day-First (DD/MM/YYYY)", "Month-First (MM/DD/YYYY)"]
        )

        if demand_candidates:
            demand_col = st.sidebar.selectbox("Demand / Sales Column", options=cols, index=cols.index(demand_candidates[0]))
        else:
            demand_col = st.sidebar.selectbox("Demand / Sales Column", options=cols, index=min(1, len(cols) - 1))

        closing_options = ["None"] + cols
        default_closing_idx = (cols.index(closing_candidates[0]) + 1) if closing_candidates else 0
        closing_col_sel = st.sidebar.selectbox("Closing Balance Column (Optional)", options=closing_options, index=default_closing_idx)
        has_closing = closing_col_sel != "None"

        momentum_window = st.sidebar.number_input("Momentum Comparison Window (Days)", min_value=7, max_value=180, value=30, step=7)

        # Clean & Reindex to Continuous Daily Timeline
        df_clean = df_raw.dropna(subset=[date_col]).copy()
        df_clean[date_col] = parse_universal_dates(df_clean[date_col], preference=date_pref)
        df_clean = df_clean.dropna(subset=[date_col]).sort_values(by=date_col)

        if df_clean.empty:
            st.error("No valid dates found in the selected Date column.")
            st.stop()

        df_clean[demand_col] = pd.to_numeric(df_clean[demand_col], errors='coerce').fillna(0)
        agg_rules = {demand_col: 'sum'}
        if has_closing:
            df_clean[closing_col_sel] = pd.to_numeric(df_clean[closing_col_sel], errors='coerce')
            agg_rules[closing_col_sel] = 'last'

        df_daily = df_clean.groupby(date_col, as_index=False).agg(agg_rules).set_index(date_col)
        full_range = pd.date_range(start=df_daily.index.min(), end=df_daily.index.max(), freq='D')
        df_daily = df_daily.reindex(full_range)
        df_daily.index.name = 'Date'

        df_daily['Demand'] = df_daily[demand_col].fillna(0)
        if has_closing:
            df_daily['Closing Balance'] = df_daily[closing_col_sel].ffill().fillna(0)

        st.sidebar.caption(
            f"Detected Range: **{df_daily.index.min().strftime('%d-%b-%Y')}** → "
            f"**{df_daily.index.max().strftime('%d-%b-%Y')}** ({len(df_daily)} days)"
        )

        # ------------------------------------------------
        # Core Velocity Calculations
        # ------------------------------------------------
        total_days = len(df_daily)
        total_demand = df_daily['Demand'].sum()
        avg_daily_velocity = total_demand / total_days if total_days > 0 else 0

        non_zero_demand = df_daily.loc[df_daily['Demand'] > 0, 'Demand']
        active_days = len(non_zero_demand)
        active_day_velocity = non_zero_demand.mean() if active_days > 0 else 0
        active_day_std = non_zero_demand.std() if active_days > 1 else 0

        adi = total_days / active_days if active_days > 0 else np.inf
        cv2 = (active_day_std / active_day_velocity) ** 2 if active_day_velocity > 0 else 0
        pattern_label, pattern_desc = classify_demand_pattern(adi, cv2)

        # Recent vs Prior Momentum
        mw = int(momentum_window)
        if total_days >= mw * 2:
            recent_vel = df_daily['Demand'].iloc[-mw:].mean()
            prior_vel = df_daily['Demand'].iloc[-mw * 2 : -mw].mean()
            mom_pct = ((recent_vel - prior_vel) / prior_vel * 100) if prior_vel > 0 else 0.0
        else:
            recent_vel = df_daily['Demand'].iloc[-mw:].mean() if total_days >= mw else avg_daily_velocity
            prior_vel = np.nan
            mom_pct = np.nan

        # ------------------------------------------------
        # 1. Executive Velocity Scorecard
        # ------------------------------------------------
        with st.expander("📊 1. Executive Velocity Scorecard", expanded=True):
            k1, k2, k3, k4, k5, k6 = st.columns(6)
            k1.metric("Avg Daily Velocity", f"{avg_daily_velocity:,.2f} / day")
            k2.metric("Active-Day Order Size", f"{active_day_velocity:,.2f}")
            k3.metric("Active Days", f"{active_days} / {total_days} ({active_days/total_days*100:.1f}%)")
            k4.metric("ADI (Avg Gap)", f"{adi:.2f} days" if np.isfinite(adi) else "N/A")
            k5.metric("CV² (Size Var.)", f"{cv2:.2f}")
            k6.metric("Demand Pattern", pattern_label, help=pattern_desc)

            st.caption(f"**Pattern Insight ({pattern_label}):** {pattern_desc}")

        # ------------------------------------------------
        # 2. Velocity Trend & Momentum
        # ------------------------------------------------
        with st.expander("📈 2. Velocity Trend & Momentum", expanded=True):
            m_col1, m_col2, m_col3 = st.columns(3)
            m_col1.metric(f"Recent {mw}-Day Velocity", f"{recent_vel:,.2f} / day")
            if pd.notna(prior_vel):
                m_col2.metric(f"Prior {mw}-Day Velocity", f"{prior_vel:,.2f} / day")
                m_col3.metric(f"Velocity Momentum ({mw}d)", f"{mom_pct:+.1f}%", delta=f"{recent_vel - prior_vel:+.2f} units/day")
            else:
                m_col2.metric(f"Prior {mw}-Day Velocity", "N/A")
                m_col3.metric(f"Velocity Momentum ({mw}d)", "Need 2x window days")

            ma_col1, ma_col2, ma_col3 = st.columns(3)
            show_7 = ma_col1.checkbox("7-Day Rolling Avg", value=True)
            show_14 = ma_col2.checkbox("14-Day Rolling Avg", value=False)
            show_30 = ma_col3.checkbox("30-Day Rolling Avg", value=True)

            fig_vel = go.Figure()
            fig_vel.add_trace(go.Bar(
                x=df_daily.index, y=df_daily['Demand'],
                name="Daily Demand", marker_color="rgba(173, 216, 230, 0.35)"
            ))
            if show_7:
                fig_vel.add_trace(go.Scatter(
                    x=df_daily.index, y=df_daily['Demand'].rolling(7).mean(),
                    mode='lines', name="7-Day Velocity", line=dict(color='#00CC96', width=2)
                ))
            if show_14:
                fig_vel.add_trace(go.Scatter(
                    x=df_daily.index, y=df_daily['Demand'].rolling(14).mean(),
                    mode='lines', name="14-Day Velocity", line=dict(color='#FFA15A', width=2)
                ))
            if show_30:
                fig_vel.add_trace(go.Scatter(
                    x=df_daily.index, y=df_daily['Demand'].rolling(30).mean(),
                    mode='lines', name="30-Day Velocity", line=dict(color='#3399ff', width=2.5)
                ))

            fig_vel.update_layout(title="Daily Demand & Rolling Velocity", xaxis_title="Date", yaxis_title="Units / Day", height=380)
            st.plotly_chart(style_plotly_fig(fig_vel), use_container_width=True)

        # ------------------------------------------------
        # 3. Inter-Demand Gap Analysis (Order Cadence)
        # ------------------------------------------------
        with st.expander("⏱️ 3. Inter-Demand Gap Analysis (Order Cadence)", expanded=True):
            demand_dates = df_daily.index[df_daily['Demand'] > 0]
            if len(demand_dates) >= 2:
                gaps = pd.Series(demand_dates).diff().dt.days.dropna()
                g1, g2, g3, g4, g5 = st.columns(5)
                g1.metric("Min Gap", f"{int(gaps.min())} days")
                g2.metric("Median Gap", f"{gaps.median():.1f} days")
                g3.metric("Mean Gap", f"{gaps.mean():.2f} days")
                g4.metric("90th Pct Gap", f"{np.percentile(gaps, 90):.1f} days")
                g5.metric("Max Gap", f"{int(gaps.max())} days")

                fig_gap = go.Figure()
                fig_gap.add_trace(go.Histogram(
                    x=gaps, marker_color='rgba(255, 161, 90, 0.8)',
                    marker_line=dict(color='#FFA15A', width=1.5), name="Gap (Days)"
                ))
                fig_gap.update_layout(
                    title="Distribution of Days Between Consecutive Demand Events",
                    xaxis_title="Days Between Orders", yaxis_title="Count of Gaps", bargap=0.05, height=320
                )
                st.plotly_chart(style_plotly_fig(fig_gap), use_container_width=True)
            else:
                st.info("Need at least 2 non-zero demand days to compute inter-demand gaps.")

        # ------------------------------------------------
        # 4. Inventory Turnover & Days of Supply (Optional)
        # ------------------------------------------------
        if has_closing:
            with st.expander("📦 4. Inventory Turnover & Days of Supply", expanded=True):
                avg_stock = df_daily['Closing Balance'].mean()
                stockout_days = int((df_daily['Closing Balance'] <= 0).sum())
                days_of_supply = (avg_stock / avg_daily_velocity) if avg_daily_velocity > 0 else np.inf
                annualized_demand = avg_daily_velocity * 365
                annual_turns = (annualized_demand / avg_stock) if avg_stock > 0 else np.inf

                in_stock_vel = df_daily.loc[df_daily['Closing Balance'] > 0, 'Demand'].mean() if (df_daily['Closing Balance'] > 0).any() else 0

                t1, t2, t3, t4, t5 = st.columns(5)
                t1.metric("Avg Closing Stock", f"{avg_stock:,.1f}")
                t2.metric("Days of Supply (DOS)", f"{days_of_supply:,.1f} days" if np.isfinite(days_of_supply) else "N/A")
                t3.metric("Annualized Turns", f"{annual_turns:,.2f}x" if np.isfinite(annual_turns) else "N/A")
                t4.metric("In-Stock Velocity", f"{in_stock_vel:,.2f} / day")
                t5.metric("Zero-Stock Days", f"{stockout_days} / {total_days}")

        # ------------------------------------------------
        # 5. Seasonality Profile (Day of Week & Month)
        # ------------------------------------------------
        with st.expander("📅 5. Day-of-Week & Monthly Velocity Profile", expanded=False):
            s_col1, s_col2 = st.columns(2)
            with s_col1:
                dow_order = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
                dow_vel = df_daily.groupby(df_daily.index.day_name())['Demand'].mean().reindex(dow_order).fillna(0)
                fig_dow = go.Figure(go.Bar(x=dow_vel.index, y=dow_vel.values, marker_color='#3399ff'))
                fig_dow.update_layout(title="Avg Velocity by Day of Week", xaxis_title="Day", yaxis_title="Avg Units", height=320)
                st.plotly_chart(style_plotly_fig(fig_dow), use_container_width=True)

            with s_col2:
                monthly_vel = df_daily.resample('MS')['Demand'].mean()
                fig_mon = go.Figure(go.Bar(x=monthly_vel.index.strftime('%b %Y'), y=monthly_vel.values, marker_color='#00CC96'))
                fig_mon.update_layout(title="Avg Daily Velocity by Month", xaxis_title="Month", yaxis_title="Avg Units / Day", height=320)
                st.plotly_chart(style_plotly_fig(fig_mon), use_container_width=True)

    except Exception as e:
        st.error(f"Error processing file: {e}")
