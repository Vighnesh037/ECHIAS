
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import escape

import requests
import streamlit as st

from ui.emergency import dashboard as emergency_dashboard
from ui.accountability import accountability_portal
from providers.config import HIP_SERVICES as HIPS

st.set_page_config(
    page_title="ECHIAS | Emergency Clinical Access",
    page_icon=":material/health_and_safety:",
    layout="wide",
    initial_sidebar_state="auto",
)

API = os.getenv("ECHIAS_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


view = st.query_params.get("view", "clinician")
if st.session_state.get("_echias_view") != view:
    st.session_state.clear()
    st.session_state["_echias_view"] = view
if view in ("patient", "reviewer"):
    accountability_portal(API, view)
    st.stop()
if view != "clinician":
    st.error("Unknown dashboard view.")
    st.stop()


st.markdown("""
<style>
[data-testid="stMainBlockContainer"] { padding-top: 4.3rem; max-width: 90rem; }
[data-testid="stSidebar"] {
    background: #10243a;
    border-right: 1px solid #233e58;
}
[data-testid="stSidebar"] :is(label, [data-testid="stCaptionContainer"], [data-testid="stSlider"]) p {
    color: #d7e8f1;
}
[data-testid="stSidebar"] [data-testid="stSliderThumbValue"] p { color: #9ce7df; }
[data-testid="stSidebar"] button[kind="secondary"] {
    background: #1c344c;
    border: 1px solid #52728d;
    color: #f4fbff;
}
[data-testid="stSidebar"] button[kind="secondary"]:disabled { color: #b4c8d8; }
[data-testid="stSidebar"] [data-testid="stLinkButton"] a {
    justify-content: flex-start;
    border: 1px solid #38536c;
    background-color: #1c344c;
    color: #f4fbff;
    padding: .65rem .8rem;
}
[data-testid="stSidebar"] [data-testid="stLinkButton"] a:hover { background: #26526a; }
[data-testid="stSidebar"] h1,
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3 { color: white !important; }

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

.section-label {
    color: #476177;
    text-transform: uppercase;
    letter-spacing: .11em;
    font-weight: 700;
    font-size: .76rem;
    margin: .6rem 0 .8rem;
}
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
.patient-banner {
    background: white;
    border: 1px solid #dbe5ee;
    border-radius: 16px;
    padding: 1.1rem 1.3rem;
    margin: .7rem 0 1rem;
}
.patient-name {
    color: #142c44;
    font-size: 1.55rem;
    font-weight: 800;
}
.patient-sub { color: #60748a; margin-top: .25rem; font-size: .92rem; }
.hip-card {
    background: white;
    border: 1px solid #dbe5ee;
    border-radius: 16px;
    padding: 1.15rem;
    box-shadow: 0 7px 22px rgba(25,54,78,.05);
    min-height: 205px;
}
.hip-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: .8rem;
}
.hip-title {
    font-weight: 800;
    color: #16344d;
    font-size: 1.1rem;
}
.pill {
    display: inline-block;
    padding: .24rem .6rem;
    border-radius: 999px;
    font-size: .72rem;
    font-weight: 800;
}
.pill-good { background: #d8f5ec; color: #08765e; }
.pill-warn { background: #fff0cf; color: #875700; }
.pill-bad { background: #ffe0e0; color: #a52929; }
.detail-label { color: #60748a; font-size: .77rem; margin-top: .55rem; }
.detail-value {
    color: #17324b;
    font-size: .94rem;
    font-weight: 700;
    overflow-wrap: anywhere;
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
        try:
            body = response.json()
        except ValueError:
            body = {"detail": "Non-JSON response"}
        return response.status_code, body
    except requests.RequestException as exc:
        return None, {"detail": str(exc)}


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


def post(url, timeout=4, *, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else None
    try:
        response = requests.post(url, timeout=timeout, headers=headers)
        try:
            body = response.json()
        except ValueError:
            body = {"detail": response.text[:300]}
        return response.status_code, body
    except requests.RequestException as exc:
        return None, {"detail": str(exc)}


def set_simulation(hip_url, outage=None, latency=None, *, token=None):
    results = []
    if outage is not None:
        results.append(
            post(f"{hip_url}/simulation/outage/{str(outage).lower()}", token=token)
        )
    if latency is not None:
        results.append(
            post(f"{hip_url}/simulation/latency/{int(latency)}", token=token)
        )
    return results


def summarize_bundle(bundle):
    """Extract patient details and resource counts from a FHIR Bundle."""
    entries = bundle.get("entry", []) if isinstance(bundle, dict) else []
    counts = {}

    for entry in entries:
        resource = entry.get("resource", {}) if isinstance(entry, dict) else {}
        resource_type = resource.get("resourceType", "Other")
        counts[resource_type] = counts.get(resource_type, 0) + 1

    patient = next(
        (
            entry.get("resource", {})
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(entry.get("resource"), dict)
            and entry["resource"].get("resourceType") == "Patient"
        ),
        {},
    )

    # FIX: preserve the exact display name stored in the JSON.
    name = "Synthetic patient"
    names = patient.get("name", [])

    if isinstance(names, list) and names and isinstance(names[0], dict):
        name_entry = names[0]
        display = name_entry.get("text", "")

        if isinstance(display, str):
            display = display.strip()
        else:
            display = ""

        # Fallback if the text field is missing.
        if not display:
            given_value = name_entry.get("given", [])
            if isinstance(given_value, list):
                given = " ".join(
                    str(part) for part in given_value if part
                )
            else:
                given = str(given_value) if given_value else ""

            family = name_entry.get("family", "")
            display = f"{given} {family}".strip()

        if display:
            name = display

    return {
        "name": name,
        "patient_id": patient.get("id", "Not supplied"),
        "gender": patient.get("gender", "Not supplied"),
        "birth_date": patient.get("birthDate", "Not supplied"),
        "entry_count": len(entries),
        "counts": counts,
    }


def status_class(status):
    if status in ("success", "complete", "online"):
        return "pill-good"
    if status in ("partial", "timeout", "unavailable", "provider_error"):
        return "pill-warn"
    return "pill-bad"


st.markdown("""
<div class="hero">
  <h1>ECHIAS</h1>
  <div>
    <div class="eyebrow">Synthetic data · Local prototype</div>
    <p>Emergency Clinical History Interoperability &amp; Access System</p>
  </div>
</div>
""", unsafe_allow_html=True)

_, api_info = get_json(API + "/")
raw_demo_active = isinstance(api_info, dict) and api_info.get("raw_demo_enabled") is True
simulation_auth_required = isinstance(api_info, dict) and api_info.get("simulation_auth_required") is True

with st.sidebar:
    st.link_button("Patient portal", "?view=patient", icon=":material/person:", width="stretch")
    st.link_button("Institutional review", "?view=reviewer", icon=":material/fact_check:", width="stretch")
    st.markdown("## Demo controls")
    st.caption("Synthetic patient records only")

    if raw_demo_active:
        patient_key = st.selectbox(
            "Patient lookup key",
            ["P1", "P2", "P3", "P4", "P5", "UNKNOWN"],
        )
        if st.session_state.get("last_result", {}).get("patient_key") != patient_key:
            st.session_state.pop("last_result", None)
        retrieve = st.button(
            "Retrieve raw demo Bundles",
            type="primary",
            use_container_width=True,
        )

        st.divider()
    st.markdown("### Hospital simulation")
    test_admin = st.text_input("Test-admin token", type="password").strip() if simulation_auth_required else None

    selected_hip = st.selectbox("Select provider", list(HIPS))
    outage_choice = st.selectbox(
        "Provider state",
        ["Keep current state", "Simulate outage", "Restore provider"],
    )
    latency = st.select_slider(
        "Artificial delay",
        options=[0, 250, 500, 1000, 2000, 4000, 6000],
        value=0,
        format_func=lambda value: f"{value} ms",
    )

    apply_sim = st.button("Apply simulation", use_container_width=True,
                          disabled=simulation_auth_required and not test_admin)

    if apply_sim:
        url = HIPS[selected_hip]

        if outage_choice == "Simulate outage":
            results = set_simulation(url, outage=True, latency=latency, token=test_admin)
        elif outage_choice == "Restore provider":
            results = set_simulation(url, outage=False, latency=latency, token=test_admin)
        else:
            results = set_simulation(url, latency=latency, token=test_admin)

        if results and all(status == 200 for status, _ in results):
            st.success(f"{selected_hip} simulator updated.")
        elif any(status == 401 for status, _ in results):
            st.error("A valid test-admin token is required for this simulator.")
        else:
            st.error("Could not update provider. Check that it is running.")

    st.divider()
    st.caption("Keep the ECHIAS API and the HIP services running.")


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

if raw_demo_active and retrieve:
    started = time.perf_counter()

    with st.spinner(f"Retrieving records for {patient_key}..."):
        http_status, result = get_json(
            f"{API}/federated/patients/{patient_key}/records",
            timeout=15,
        )

    elapsed = time.perf_counter() - started

    st.session_state["last_result"] = {
        "patient_key": patient_key,
        "http_status": http_status,
        "body": result,
        "elapsed": elapsed,
        "timestamp": datetime.now().strftime("%H:%M:%S"),
    }


result_box = st.session_state.get("last_result") if raw_demo_active else None

if result_box:
    body = result_box["body"]
    source_body = body.get("detail", body) if isinstance(body, dict) else {}
    if not isinstance(source_body, dict):
        source_body = {}
    sources = source_body.get("sources", [])
    status_label = source_body.get("status")

    patient_display_name = None

    for source in sources:
        records = source.get("records")

        if source.get("status") == "success" and isinstance(records, dict):
            summary = summarize_bundle(records)

            if summary["name"] != "Synthetic patient":
                patient_display_name = summary["name"]
                break

    heading_name = (
        patient_display_name
        or result_box["patient_key"]
    )

    st.markdown(
        f"""
        <div class="patient-banner">
          <div class="section-label" style="margin-top:0">
            Lookup result
          </div>
          <div class="patient-name">{escape(heading_name)}</div>
          <div class="patient-sub">
            Lookup key: {result_box['patient_key']}
            · Completed at {result_box['timestamp']}
            · {result_box['elapsed']:.2f}s
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if status_label == "complete":
        st.success(f"Retrieved records from all {len(sources)} linked providers.")
    elif status_label == "partial":
        st.warning(
            f"Retrieved records from {body['successful_sources']} of {body['total_sources']} linked providers."
        )
    elif result_box["http_status"] == 404 and status_label == "unknown_patient":
        st.info("No care context was found for this lookup key. No provider record requests were sent.")
    elif result_box["http_status"] == 503 and sources:
        st.error(
            f"Retrieved records from 0 of {len(sources)} linked providers. "
            "The patient’s clinical history remains unknown."
        )
    else:
        st.error("Record lookup failed. See the raw integration response for details.")

    hip_cols = st.columns(min(2, len(sources)), gap="large") if sources else []
    for index, source in enumerate(sources):
        col = hip_cols[index % len(hip_cols)]
        hip_id = source["hip_id"]
        source_status = source.get("status", "no_response")
        records = source.get("records")

        summary = (
            summarize_bundle(records)
            if isinstance(records, dict)
            else None
        )
        label = source_status.replace("_", " ").upper()

        with col:
            st.markdown(
                f"""
                <div class="hip-card">
                  <div class="hip-top">
                    <div class="hip-title">{escape(hip_id)} — Records</div>
                    <span class="pill {status_class(source_status)}">
                      {escape(label)}
                    </span>
                  </div>
                  <div class="detail-label">Source file</div>
                  <div class="detail-value">
                    {escape(str(source.get('source_file') or 'Not verified'))}
                  </div>
                  <div class="detail-label">Provenance status</div>
                  <div class="detail-value">
                    {escape(str(source.get('metadata_status', 'Not available')))}
                  </div>
                  <div class="detail-label">FHIR resources returned</div>
                  <div class="detail-value">
                    {summary['entry_count'] if summary else 'No records returned'}
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if summary:
                st.markdown("#### Patient details")
                st.write(f"**Name:** {summary['name']}")
                st.write(f"**Patient ID:** {summary['patient_id']}")
                st.write(f"**Date of birth:** {summary['birth_date']}")
                st.write(f"**Gender:** {summary['gender']}")

                if summary["counts"]:
                    resource_summary = " · ".join(
                        f"{kind}: {count}"
                        for kind, count in sorted(summary["counts"].items())
                    )
                    st.caption(f"Resource types: {resource_summary}")

                with st.expander(f"Inspect {hip_id} Bundle JSON"):
                    st.json(records)

            elif source.get("error"):
                st.warning(source["error"])
            else:
                st.caption("No Bundle was returned from this provider.")

    with st.expander("Raw integration response (technical view)"):
        st.json(body)


st.markdown("""
<div class="footer-note">
ECHIAS local prototype · synthetic test data only ·
not for clinical decision-making or production use
</div>
""", unsafe_allow_html=True)
