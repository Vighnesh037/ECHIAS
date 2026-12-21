"""Emergency access dashboard for the local synthetic testbed."""
import os
from concurrent.futures import ThreadPoolExecutor

import requests
import streamlit as st

from providers.config import HIP_SERVICES as HIPS
from ui.emergency import dashboard as emergency_dashboard

st.set_page_config(
    page_title="ECHIAS | Emergency Clinical Access",
    page_icon=":material/health_and_safety:",
    layout="wide",
)

API = os.getenv("ECHIAS_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

if st.query_params.get("view", "clinician") != "clinician":
    st.session_state.clear()
    st.error("This dashboard view is unavailable.")
    st.link_button("Open emergency access", "?view=clinician")
    st.stop()


st.markdown("""
<style>
[data-testid="stMainBlockContainer"] { padding-top: 4.3rem; max-width: 75rem; }
.hero {
    background: linear-gradient(105deg, #10243a, #17445b 64%, #086b66);
    display: flex;
    flex-wrap: wrap;
    gap: .4rem 1.2rem;
    align-items: center;
    color: white;
    padding: 1.1rem 1.4rem;
    border-radius: 14px;
    margin-bottom: .75rem;
}
.hero .eyebrow {
    color: #9ce7df;
    text-transform: uppercase;
    letter-spacing: .16em;
    font-size: .74rem;
    font-weight: 700;
    margin-bottom: .12rem;
}
.hero h1 {
    color: white !important;
    font-size: 2rem;
    padding: 0;
    margin: 0;
}
.hero p { color: #e1eef5; margin: 0; font-size: .93rem; }

[data-testid="stMetric"] {
    background: white;
    border: 1px solid #dbe5ee;
    border-radius: 10px;
    padding: .55rem .8rem;
}
[data-testid="stMetricLabel"] { color: #60748a !important; }
[data-testid="stMetricValue"], [data-testid="stMetricValue"] > div {
    color: #142c44 !important;
    font-size: 1.05rem !important;
    font-weight: 700;
    white-space: normal;
    overflow-wrap: anywhere;
}
[data-testid="stMain"] [role="tab"][aria-selected="true"] { color: inherit; font-weight: 700; }
[data-testid="stMain"] .react-aria-SelectionIndicator { background-color: #098478; }
@media (max-width: 720px) {
    [data-testid="stMainBlockContainer"] { padding: 4rem 1rem 2rem; }
    .hero { padding: .8rem 1rem; }
    .hero h1 { font-size: 1.6rem; }
    .hero p { display: none; }
}
[data-testid="stMain"] button:is([kind="primary"], [kind="primaryFormSubmit"]) {
    background: #08766d;
    color: white;
    border: 0;
    border-radius: 11px;
    font-weight: 700;
    padding: .68rem 1rem;
}
[data-testid="stMain"] button:is([kind="primary"], [kind="primaryFormSubmit"]):hover {
    background: #065e57;
    color: white;
}
[data-testid="stMain"] button[kind="secondary"] {
    border-radius: 10px;
}
div[data-testid="stExpander"] {
    border-radius: 12px;
}
.footer-note {
    color: #718399;
    font-size: .78rem;
    text-align: center;
    margin-top: 1.6rem;
}
</style>
""", unsafe_allow_html=True)


def get_json(url, timeout=3):
    try:
        response = requests.get(url, timeout=timeout)
    except requests.RequestException:
        return None, None
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def service_health(service):
    name, url = service
    status, body = get_json(f"{url.rstrip('/')}/health", timeout=1)
    if status != 200:
        return name, "OFFLINE", "Check service"
    if not isinstance(body, dict) or body.get("status") != "healthy":
        return name, "UNHEALTHY", "Check service"
    if name in HIPS and body.get("hip_id") != name:
        return name, "UNHEALTHY", "Check provider URL"
    simulation = body.get("simulation")
    if isinstance(simulation, dict) and simulation.get("outage_enabled") is True:
        return name, "OUTAGE", "Simulated outage"
    incomplete = body.get("loaded_patient_bundles") != body.get("expected_patient_bundles")
    if body.get("invalid_document_count") or incomplete:
        return name, "DEGRADED", "Incomplete records"
    return name, "ONLINE", "Connected"


st.markdown("""
<div class="hero">
  <h1>ECHIAS</h1>
  <div>
    <div class="eyebrow">Synthetic data · Local prototype</div>
    <p>Emergency Critical Health Information Access System</p>
  </div>
</div>
""", unsafe_allow_html=True)

_, api_info = get_json(API + "/")

services = [("ECHIAS API", API), *HIPS.items()]
with ThreadPoolExecutor(max_workers=8) as pool:
    health = list(pool.map(service_health, services))
online = sum(state == "ONLINE" for _, state, _ in health)
if online < len(health):
    st.warning("Check service status · " + ", ".join(
        f"{name} {state.lower()}" for name, state, _ in health if state != "ONLINE"
    ))
with st.expander(f"Service status · {online} of {len(health)} online"):
    for offset in range(0, len(health), 5):
        row = health[offset:offset + 5]
        for col, (name, state, detail) in zip(st.columns(len(row)), row):
            col.metric(name, state, help=detail)


emergency_dashboard(API, auth_mode=api_info.get("auth_mode", "demo") if isinstance(api_info, dict) else "demo")

st.markdown("""
<div class="footer-note">
ECHIAS local prototype · synthetic test data only ·
not for clinical decision-making or production use
</div>
""", unsafe_allow_html=True)
