import streamlit as st
import streamlit_authenticator as stauth

st.set_page_config(layout="wide")

# =========================================================================
# SECURE AUTHENTICATION MODULE (v0.3.0+)
# =========================================================================
config = {
    'credentials': {
        'usernames': {
            'admin': {
                'email': 'ashutosh.goenka123@gmail.com',
                'name': 'System Admin',
                'password': '$2b$12$93MC4ONIi0.6QXjnL9uGveabXcSb1jCkauE4UiR68KeA5/0HRTyCK'
            }
        }
    },
    'cookie': {
        'expiry_days': 1, # Set to 1 day so the user only logs in once a day
        'key': 'random_secret_signature_key_here', 
        'name': 'inventory_app_cookie'
    }
}

authenticator = stauth.Authenticate(
    config['credentials'],
    config['cookie']['name'],
    config['cookie']['key'],
    config['cookie']['expiry_days']
)

try:
    authenticator.login()
except Exception as e:
    st.error(e)

# Stop execution if not properly authenticated
if st.session_state.get("authentication_status") is False:
    st.error("Username/password is incorrect")
    st.stop()
elif st.session_state.get("authentication_status") is None:
    st.warning("Please enter your username and password to access the app")
    st.stop()

# =========================================================================
# APP NAVIGATION (Runs only if authentication_status is True)
# =========================================================================

# Display a welcome message and a logout button in the sidebar
with st.sidebar:
    st.write(f"Welcome, **{st.session_state.get('name')}**")
    authenticator.logout("Logout", "sidebar")
    st.divider()

# Setup native Multi-Page navigation
sim_page = st.Page("sim_page.py", title="Inventory Simulator", icon="⚙️")
plot_page = st.Page("plot_page.py", title="Closing Balance Plotter", icon="📈")
compare_page = st.Page("compare_page.py", title="Historical Comparison", icon="⚖️")
compare_seasonal_page= st.Page("compare_page_seasonal.py", title="Historical Comparison - Seasonal Data", icon="⚖️")
demand_page = st.Page("demand_analysis.py", title="Demand Analysis", icon="📊")
order_quantity_page = st.Page("order_quantity.py", title="Order Quantity", icon="📦")
age_analysis_page = st.Page("ageing_analysis.py", title="Ageing Analysis", icon="📈")
demand_forecasting_page = st.Page("demand_forecasting.py", title="Demand Forecasting", icon="📈")


# --- New Policy Simulators ---
continuous_page = st.Page("continuous_review.py", title="Continuous Review", icon="♾️")
periodic_page = st.Page("periodic_review.py", title="Periodic Review", icon="📅")
lead_time_scenario = st.Page("stochastic_eoq_scenarios.py", title="Lead Time Analysis", icon="📅")
policy_compare_page = st.Page("policy_compare.py", title="Compare Policy", icon="📅")
cash_conv_page = st.Page("cash_conv.py", title="Cash Conversion Cycle", icon="📅")
scen_comp_page = st.Page("scenario_comp.py", title="Compare Scenario", icon="📅")
dual_proc_page = st.Page("dual_proc.py", title="Dual procurement", icon="📅")
grentec_page = st.Page("greentec_data_converter.py", title="Green Tech Data Convertor", icon="📅")
gt_data_consolidation = st.Page("gt_data_cons.py", title="Green Tech Data Consolidator", icon="📅")

order_quantity_own_data= st.Page("order_quantity_own_data.py", title="Order Quntity - Own Data", icon="📅")
velocity_page = st.Page("velocity.py", title="Velocity", icon="📅")

sku_policy_mapper = st.Page("sku_policy_mapper.py", title="SKU Policy Mapping", icon="📅")


# pla convertor
pla_data_convertor_page = st.Page("pla_data_convertor.py", title="PLA Data Convertor", icon="📅")


multiple_sku_map_pr_page = st.Page("multiple_sku_plan_pr.py", title="Periodic Review - Multiple SKU", icon="📅")
multiple_sku_cr_page = st.Page("multi_skus_cr.py", title="Continous Review - Multiple SKU", icon="📅")


pg = st.navigation([pla_data_convertor_page, sku_policy_mapper,multiple_sku_map_pr_page,multiple_sku_cr_page, sim_page, plot_page, compare_page, compare_seasonal_page, demand_page, order_quantity_page, continuous_page, periodic_page, demand_forecasting_page, age_analysis_page, velocity_page, lead_time_scenario, policy_compare_page,cash_conv_page, scen_comp_page, dual_proc_page, grentec_page, gt_data_consolidation, order_quantity_own_data  ])
pg.run()
