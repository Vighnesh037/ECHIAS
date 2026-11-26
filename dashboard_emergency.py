"""Dashboard controls for requesting and reviewing synthetic emergency access."""
from datetime import date
from uuid import UUID

import requests
import streamlit as st

CATEGORIES = {
    "allergies": "Allergies",
    "active_medications": "Active medications",
    "critical_conditions": "Critical conditions",
    "recent_findings": "Recent findings",
}


def call(api, method, path, credential, *, payload=None, emergency_token=None):
    headers = {"Authorization": f"Bearer {credential.strip()}"}
    if emergency_token:
        headers["X-ECHIAS-EOT"] = emergency_token
    try:
        response = requests.request(method, api + path, headers=headers, json=payload, timeout=16)
        body = response.json()
    except (requests.RequestException, ValueError, UnicodeError):
        return False, "Could not read a response from the ECHIAS API."
    if response.ok:
        return True, body
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict) and "sources" in detail:
        return True, detail
    return False, detail if isinstance(detail, str) else "The API rejected the request. Check the case details and credentials."


def show_evidence(result):
    st.write(f"{result['successful_sources']} of {result['total_sources']} linked providers returned records.")
    if result["status"] != "complete":
        st.warning("Some linked evidence is unavailable.")
    for source in result["sources"]:
        st.subheader(source["hip_id"])
        st.caption(source["status"].replace("_", " ").capitalize())
        if source.get("document_id"):
            st.caption(f"Source document {source['document_id']}")
        for category, items in source["evidence"].items():
            st.markdown(f"**{CATEGORIES[category]}**")
            if not items:
                st.caption("No evidence returned for this category.")
            for item in items:
                codes = ", ".join(code.get("display") or code["code"] for code in item["code"])
                if "observed_at" in item:
                    codes += f" · {item['value']} {item['unit']} · {item['observed_at']}"
                st.text(codes)
                statuses = [code.get("display") or code["code"]
                            for field in ("clinical_status", "verification_status", "routes")
                            for code in item.get(field, [])]
                if item.get("criticality"):
                    statuses.append(item["criticality"])
                if statuses:
                    st.text(" · ".join(statuses))


def show_case(case):
    st.code(case["case_id"], language=None)
    st.write(f"Patient {case['patient_key']} · {case['status'].replace('_', ' ')}")
    st.write(case["reason"])
    st.caption(", ".join(CATEGORIES[category] for category in case["categories"]))


def dashboard(api):
    st.header("Emergency access")
    requester, approver = st.tabs(["Request and retrieve", "Review and approve"])
    with requester:
        clinician = st.text_input("Clinician token", type="password", key="emergency_clinician")
        with st.form("new_emergency_case"):
            identifier = st.text_input("Synthetic patient identifier", placeholder="00-0000-0000-0005")
            birth_date = st.date_input("Birth date", value=None, min_value=date(1900, 1, 1))
            reason = st.text_area("Emergency reason", max_chars=500)
            categories = st.multiselect("Requested categories", list(CATEGORIES), default=["allergies"],
                                        format_func=CATEGORIES.__getitem__)
            if st.form_submit_button("Open case"):
                if not (clinician and identifier and birth_date and reason.strip() and categories):
                    st.error("Enter a clinician token and complete all case fields.")
                else:
                    ok, result = call(api, "POST", "/emergency-cases", clinician, payload={
                        "identifier": identifier, "birth_date": birth_date.isoformat(),
                        "reason": reason, "categories": categories,
                    })
                    if ok:
                        st.session_state["new_case_id"] = result["case_id"]
                        st.success("Case opened and awaiting independent approval.")
                    else:
                        st.error(result)
        if case_id := st.session_state.get("new_case_id"):
            st.caption("Most recently opened case ID")
            st.code(case_id, language=None)

    with approver:
        approval_token = st.text_input("Approver token", type="password", key="emergency_approver")
        review_case(api, approval_token, "approver")

    with requester:
        review_case(api, clinician, "requester")


def review_case(api, credential, role):
    key = f"emergency_{role}"
    case_ref = st.text_input("Case ID", key=key + "_case_id")
    try:
        case_id = str(UUID(case_ref.strip()))
    except ValueError:
        if case_ref.strip():
            st.error("Enter a valid case ID.")
        return
    if not credential.strip():
        return

    base = f"/cases/{case_id}"
    ok, case = call(api, "GET", base, credential)
    if not ok:
        st.error(case)
        return
    show_case(case)
    if role == "approver" and case["status"] == "pending_approval":
        with st.form(key + "_approval"):
            decision = st.selectbox("Decision", ("approved", "denied"), format_func=str.capitalize)
            reason = st.text_area("Decision reason", max_chars=500)
            if st.form_submit_button("Submit decision"):
                ok, result = call(api, "POST", base + "/approval", credential,
                                  payload={"decision": decision, "reason": reason})
                if ok:
                    st.rerun()
                st.error(result)
    if role == "requester" and case["status"] == "approved":
        if st.button("Retrieve approved evidence", key=key + "_retrieve"):
            with st.spinner("Retrieving evidence from linked providers..."):
                ok, token = call(api, "POST", base + "/eot", credential)
                if ok:
                    ok, result = call(api, "GET", base + "/critical", credential, emergency_token=token["token"])
                    if ok:
                        show_evidence(result)
                    else:
                        st.error(result)
                else:
                    st.error(token)
    if case["status"] in ("pending_approval", "approved"):
        with st.expander("Revoke case access"):
            with st.form(key + "_revoke"):
                reason = st.text_area("Revocation reason", max_chars=500)
                if st.form_submit_button("Revoke access"):
                    ok, result = call(api, "POST", base + "/revoke", credential, payload={"reason": reason})
                    if ok:
                        st.rerun()
                    st.error(result)
    if st.button("Show audit history", key=key + "_audit"):
        ok, history = call(api, "GET", base + "/audit-history", credential)
        if ok:
            if not history["chain_valid"]:
                st.error("Audit chain verification failed.")
            st.dataframe([{"Time": item["timestamp"], "Actor": item["actor_id"], "Event": item["event"]}
                          for item in history["events"]], hide_index=True)
        else:
            st.error(history)
