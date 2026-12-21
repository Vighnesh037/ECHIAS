"""Dashboard controls for requesting and reviewing synthetic emergency access."""
import json
from datetime import date, datetime, timezone
from hashlib import sha256
from time import monotonic
from uuid import UUID, uuid4

import requests
import streamlit as st

from fallback_policy import FALLBACK_CATEGORIES, FALLBACK_SECONDS, URGENCY_CRITERIA

CATEGORIES = {
    "allergies": "Allergies",
    "active_medications": "Active medications",
    "critical_conditions": "Critical conditions",
    "recent_findings": "Recent findings",
}
REVIEW_DECISIONS = {
    "justified": "Justified",
    "needs_follow_up": "Needs follow-up",
}
CATEGORY_STATES = {
    "pending": "Waiting for linked providers.",
    "returned": "Evidence returned.",
    "no_evidence": "Responding providers returned no evidence in this category. Clinical status is unknown.",
    "unavailable": "Provider evidence is unavailable. Clinical status is unknown.",
    "invalid": "Evidence failed validation. Clinical status is unknown.",
    "stale": "Only older evidence is available. Current clinical status is unknown.",
}


def call(api, method, path, credential, *, payload=None):
    headers = {"Authorization": f"Bearer {credential.strip()}"}
    if method == "POST" and path == "/emergency-cases":
        # A lost response leaves the form and nonce intact for a safe retry.
        nonce = st.session_state.setdefault("opening_nonce", uuid4().hex)
        draft = json.dumps(payload, sort_keys=True)
        headers["Idempotency-Key"] = sha256((nonce + draft).encode()).hexdigest()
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


def show_provenance(items):
    for item in items:
        source = " · ".join(str(item[field]) for field in ("hip_id", "document_id", "resource_id") if item.get(field))
        details = []
        if item.get("document_version") is not None:
            details.append(f"document version {item['document_version']}")
        if item.get("resource_version") is not None:
            details.append(f"resource version {item['resource_version']}")
        if item.get("recorded_at"):
            details.append(item["recorded_at"])
        if source:
            st.caption(" · ".join([source, *details]))


def show_clinical_summary(summary):
    st.subheader("Clinical evidence summary")
    for alert in summary.get("alerts", []):
        st.warning(alert["label"])
        show_provenance(alert.get("provenance", []))
    for category, section in summary.get("categories", {}).items():
        st.write(f"**{CATEGORIES[category]}**")
        st.caption(CATEGORY_STATES[section["status"]])
        for group in section.get("groups", []):
            if group["status"] == "disagreement":
                st.warning(group["label"])
                st.caption("Review the cited records before drawing a clinical conclusion.")
            elif group["status"] == "duplicate":
                st.text(f"{group['label']} · repeated evidence")
            else:
                st.text(group["label"])
            show_provenance(group.get("provenance", []))


def show_evidence(result):
    st.write(f"{result['successful_sources']} of {result['total_sources']} linked providers returned records.")
    if result["status"] == "in_progress":
        st.info(f"{result['completed_sources']} of {result['total_sources']} provider responses received. Retrieval is still in progress.")
    elif result["status"] != "complete":
        st.warning("Some linked evidence is unavailable.")
    if result.get("first_evidence_ms") is not None:
        st.caption(f"First evidence arrived after {result['first_evidence_ms']} ms.")
    if summary := result.get("clinical_summary"):
        show_clinical_summary(summary)
    for source in result["sources"]:
        st.subheader(source["hip_id"])
        st.caption(source["status"].replace("_", " ").capitalize())
        if source.get("document_id"):
            document = f"Source document {source['document_id']}"
            if source.get("document_version") is not None:
                document += f" · version {source['document_version']}"
            if source.get("document_timestamp"):
                document += f" · {source['document_timestamp']}"
            st.caption(document)
        for category, items in source["evidence"].items():
            st.markdown(f"**{CATEGORIES[category]}**")
            state = source.get("category_states", {}).get(category, {})
            if state.get("quarantined"):
                st.caption(f"Entries withheld after validation · {state['quarantined']}")
            if not items and source["status"] == "success" and state.get("state") != "quarantined":
                st.caption("This source returned no evidence in this category. Clinical status is unknown.")
            for item in items:
                codes = ", ".join(code.get("display") or code["code"] for code in item["code"])
                details = []
                if "observed_at" in item:
                    details.extend((f"{item['value']} {item['unit']}", item["observed_at"]))
                elif item.get("recorded_at"):
                    details.append(item["recorded_at"])
                st.text(" · ".join([codes, *details]))
                statuses = [
                    code.get("display") or code["code"]
                    for field in ("clinical_status", "verification_status", "routes")
                    for code in item.get(field, [])
                ]
                if item.get("criticality"):
                    statuses.append(item["criticality"])
                if item.get("recency") == "stale":
                    statuses.append("Older evidence")
                elif item.get("recency") == "unknown":
                    statuses.append("Recency unknown")
                if statuses:
                    st.text(" · ".join(statuses))
                for dose in item.get("doses", []):
                    basis = " · extracted from synthetic dosage text" if dose["basis"] == "synthetic_text" else ""
                    st.text(f"Recorded dose {dose['value']:g} {dose['unit']}{basis}")
                if item.get("dosage_route_conflict"):
                    st.warning("Dosage text and coded route disagree.")


def render_retrieval_stream(api, case_path, credential, emergency_token):
    placeholder = st.empty()
    placeholder.info("Retrieving evidence from linked providers…")
    headers = {
        "Authorization": f"Bearer {credential.strip()}",
        "X-ECHIAS-EOT": emergency_token,
        "Accept": "application/x-ndjson",
    }
    try:
        with requests.get(api + case_path + "/critical/stream", headers=headers, stream=True, timeout=(3, 16)) as response:
            if not response.ok:
                body = response.json()
                detail = body.get("detail") if isinstance(body, dict) else None
                placeholder.error(detail if isinstance(detail, str) else "The API rejected the retrieval request.")
                return
            for line in response.iter_lines(chunk_size=None):
                if not line.strip():
                    continue
                message = json.loads(line)
                event, data = message["event"], message["data"]
                if event == "error":
                    detail = data.get("detail") if isinstance(data, dict) else None
                    placeholder.error(detail if isinstance(detail, str) else "Emergency retrieval could not continue.")
                    return
                if event not in ("progress", "complete"):
                    raise ValueError("Unexpected retrieval event")
                with placeholder.container():
                    show_evidence(data)
                if event == "complete":
                    return
    except (requests.RequestException, ValueError, TypeError, KeyError):
        placeholder.error("The retrieval connection ended with an error. Request evidence again to retry.")
        return
    placeholder.error("The retrieval connection ended before completion. Request evidence again to retry.")


def show_case(case):
    inactive = case.get("access_inactive_reason")
    status = case["status"].replace("_", " ").capitalize()
    if inactive and case["status"] == "approved":
        status = "Access ended"
    st.subheader(f"Patient {case['patient_key']} · {status}")
    st.caption(f"Requested by {case['requester_id']} · {case['facility_id']}")
    st.text(case["reason"])
    if inactive == "parent_inactive":
        st.warning("The original case no longer authorizes this expanded request.")
    elif inactive == "approval_expired":
        st.warning("Approval expired. Open a new case if access is still needed.")
    elif case["status"] == "approved":
        deadline = datetime.fromtimestamp(case["approved_until"], timezone.utc)
        st.caption(f"Approved until {deadline:%d %b %Y %H:%M:%S UTC}")
    if case["status"] == "closed":
        closure = case["closure"]
        st.text(f"Closed by {closure['actor_id']} · {closure['reason']}")
    elif case["status"] in ("denied", "revoked") and (decision := case.get("revocation") or case.get("approval")):
        st.text(f"{status} by {decision['actor_id']} · {decision['reason']}")
    categories = ", ".join(CATEGORIES[category] for category in case["categories"])
    if fallback := case.get("fallback"):
        requested = ", ".join(CATEGORIES[category] for category in case["requested_categories"])
        st.caption(f"Originally requested · {requested}")
        st.caption(f"Emergency fallback scope · {categories}")
        deadline = datetime.fromtimestamp(fallback["expires_at"], timezone.utc)
        st.caption(f"Fallback access deadline · {deadline:%Y-%m-%d %H:%M:%S UTC}")
        st.write(fallback["criterion"].replace("_", " ").capitalize())
        st.text(f"Reason for fallback · {fallback['reason']}")
        st.text(f"Recorded approver outage · {fallback['unavailability_reason']}")
        if fallback["review_status"] == "pending":
            st.warning("High-priority independent review is pending.")
        elif review := fallback.get("review"):
            st.write(f"Reviewed by {review['actor_id']} · {REVIEW_DECISIONS[review['decision']]}")
            st.text(review["reason"])
    else:
        st.caption(categories)
    if parent_case_id := case.get("parent_case_id"):
        st.caption(f"Expanded scope request for case {parent_case_id}")
        if additional := case.get("additional_categories"):
            st.caption("Additional categories · " + ", ".join(CATEGORIES[category] for category in additional))


def submit_change(api, base, credential, case, action, **fields):
    payload = {"expected_version": case.get("case_version", 0), **fields}
    return call(api, "POST", base + "/" + action, credential, payload=payload)


def request_fallback(api, base, credential, case, case_key):
    available = [category for category in case["categories"] if category in FALLBACK_CATEGORIES]
    if case.get("parent_case_id") or len(case["categories"]) < 2 or not available:
        return
    with st.expander("Time-critical fallback"):
        st.caption("Fallback requires a recorded facility approver outage. It grants one requested category "
                   f"for up to {FALLBACK_SECONDS} seconds and alerts an independent reviewer.")
        with st.form(case_key + "_fallback", enter_to_submit=False):
            criterion = st.selectbox("Time-critical criterion", URGENCY_CRITERIA, index=None,
                                     format_func=lambda value: value.replace("_", " ").capitalize())
            category = st.selectbox("Fallback category", available, index=None, format_func=CATEGORIES.__getitem__)
            reason = st.text_area("Why would waiting for approval cause harm?", max_chars=500)
            if not st.form_submit_button("Activate emergency fallback"):
                return
        if not criterion or not category or len(reason.strip()) < 8:
            st.error("Select a criterion and category, and enter at least 8 characters of justification.")
            return
        ok, result = submit_change(api, base, credential, case, "fallback",
                                   criterion=criterion, category=category, reason=reason.strip())
        if ok:
            st.rerun()
        st.error(result)


def open_pending_request():
    if selected := st.session_state.get("pending_request"):
        st.session_state["emergency_approver_case_id"] = selected
        st.session_state["pending_request"] = None


def open_recent_case():
    if selected := st.session_state.get("recent_case"):
        st.session_state["emergency_requester_case_id"] = selected
        st.session_state["recent_case"] = None


def show_recent_cases(api, credential):
    if not credential:
        return
    ok, result = call(api, "GET", "/my-cases", credential)
    if not ok:
        st.error(result)
        return
    options = {}
    for item in result["cases"]:
        opened = datetime.fromisoformat(item["created_at"]).astimezone(timezone.utc)
        status = item["status"].replace("_", " ").capitalize()
        options[item["case_id"]] = f"{opened:%d %b %H:%M UTC} · {status} · {item['case_id'][:8]}"
    if options:
        st.selectbox("My recent cases", list(options), format_func=options.__getitem__, index=None,
                     placeholder="Select a case to open", key="recent_case", on_change=open_recent_case)


def show_review_queue(api, credential):
    if not credential.strip():
        return
    st.button("Refresh review queue")
    ok, pending = call(api, "GET", "/pending-approvals", credential)
    if not ok:
        st.error(pending)
    elif requests_to_review := pending["requests"]:
        options = {}
        for item in requests_to_review:
            opened = datetime.fromisoformat(item["created_at"]).astimezone(timezone.utc)
            options[item["case_id"]] = (
                f"{opened:%d %b %H:%M UTC} · {item['requester_id']} · {item['case_id'][:8]}"
            )
        st.selectbox("Pending request", list(options), format_func=options.__getitem__, index=None,
                     placeholder=f"Select a request ({len(options)} pending)", key="pending_request",
                     on_change=open_pending_request)
    else:
        st.caption("No requests are awaiting approval at your facility.")

    ok, result = call(api, "GET", "/fallback-reviews", credential)
    if not ok:
        st.error(result)
        return
    reviews = result["reviews"]
    if not reviews:
        st.caption("No fallback reviews are pending at your facility.")
        return
    st.warning(f"High-priority fallback reviews pending · {len(reviews)}")
    options = {item["case_id"]: f"{item['case_id']} · {item['activated_at']}" for item in reviews}
    case_id = st.selectbox("Pending fallback case", list(options), format_func=options.__getitem__)
    if st.button("Open for review"):
        st.session_state["emergency_approver_case_id"] = case_id


def review_fallback(api, base, credential, case, case_key):
    count = case["fallback"]["requester_fallbacks_24h"]
    st.caption(f"Fallback activations by {case['requester_id']} in the 24 hours ending with this case · {count}")
    with st.form(case_key + "_review_fallback", enter_to_submit=False):
        st.caption("Recording the review closes any remaining fallback access.")
        decision = st.selectbox("Fallback review outcome", list(REVIEW_DECISIONS), index=None,
                                format_func=REVIEW_DECISIONS.__getitem__)
        reason = st.text_area("Review findings", max_chars=500)
        if not st.form_submit_button("Complete independent review"):
            return
    if not decision or len(reason.strip()) < 8:
        st.error("Select a review outcome and enter at least 8 characters of findings.")
        return
    ok, result = submit_change(api, base, credential, case, "fallback-review",
                               decision=decision, reason=reason.strip())
    if ok:
        st.rerun()
    st.error(result)


def request_additional_categories(api, base, credential, case, case_key):
    available = [category for category in CATEGORIES if category not in case["categories"]]
    if not available:
        return
    with st.expander("Request additional categories"):
        with st.form(case_key + "_scope", enter_to_submit=False):
            categories = st.multiselect("Additional categories", available, format_func=CATEGORIES.__getitem__)
            reason = st.text_area("Reason for additional access", max_chars=500)
            if not st.form_submit_button("Request scope approval"):
                return
        if not categories or len(reason.strip()) < 8:
            st.error("Select an additional category and enter at least 8 characters of justification.")
            return
        ok, result = submit_change(api, base, credential, case, "scope", categories=categories, reason=reason)
        if ok:
            st.success("Scope request submitted. Use the new case ID for independent review.")
            st.code(result["case_id"], language=None)
        else:
            st.error(result)



FINGERPRINT_SCENARIOS = {
    "enrolled": "Enrolled synthetic patient",
    "unknown": "Unenrolled sample",
    "ambiguous": "Ambiguous sample",
    "low_quality": "Low-quality capture",
    "tamper": "Suspected tampering",
    "missing": "Missing capture",
}
FINGERPRINT_MESSAGES = {
    "candidate_found": "One candidate found. Use independent evidence to corroborate the identity.",
    "match_ambiguous": "Multiple candidates were close. Use identifier and birth date to check the identity.",
    "no_match": "The synthetic sample did not support a match.",
    "capture_failed": "No usable sample was captured. Continue with identifier and birth date.",
    "spoof_or_tamper_suspected": "The capture was flagged for suspected tampering.",
    "no_reference": "The selected patient has no reference in this synthetic gallery.",
    "demographic_mismatch": "The birth date did not corroborate the selected candidate.",
}


def reset_fingerprint_panel():
    st.session_state.pop("fingerprint_search", None)


def clear_role(role):
    st.session_state[f"emergency_{role}_case_id"] = ""
    if role == "requester":
        reset_fingerprint_panel()
        st.session_state.pop("new_case_id", None)
        st.session_state.pop("recent_case", None)
        st.session_state.pop("opening_nonce", None)
    else:
        st.session_state.pop("pending_request", None)
    generation = f"{role}_session"
    st.session_state[generation] = st.session_state.get(generation, 0) + 1


def sign_out(role, key):
    st.session_state[key] = ""
    clear_role(role)


def role_credential(role, label, key):
    field, action = st.columns([5, 1], vertical_alignment="bottom")
    credential = field.text_input(label, type="password", key=key,
                                  on_change=clear_role if st.session_state.get(key) else None, args=(role,))
    if credential:
        action.button("Sign out", key=f"sign_out_{role}", on_click=sign_out, args=(role, key))
    return credential.strip()


def select_opened_case(case_id):
    st.session_state.pop("opening_nonce", None)
    st.session_state["new_case_id"] = case_id
    st.session_state["emergency_requester_case_id"] = case_id


def fingerprint_panel(api, credential):
    with st.expander("Synthetic fingerprint research"):
        st.caption("Generate a synthetic sample to look for patient candidates. Record access requires the emergency case workflow.")
        if not credential.strip():
            st.info("Enter your clinician credential to use fingerprint research.")
            return

        session = st.session_state.get("requester_session", 0)
        scenario = st.selectbox("Sample scenario", list(FINGERPRINT_SCENARIOS), key=f"sample_scenario_{session}",
                                format_func=FINGERPRINT_SCENARIOS.__getitem__, on_change=reset_fingerprint_panel)
        if scenario == "enrolled":
            patient_key = st.text_input("Synthetic sample patient key", placeholder="P5", max_chars=5,
                                        key=f"sample_patient_{session}", on_change=reset_fingerprint_panel)
        path = "/identity/fingerprint"
        if st.button("Capture and search"):
            reset_fingerprint_panel()
            payload = {"scenario": scenario}
            if scenario == "enrolled":
                if not patient_key.strip():
                    st.error("Enter a synthetic patient key.")
                    return
                payload["patient_key"] = patient_key.strip().upper()
            ok, capture = call(api, "POST", path + "/captures", credential, payload=payload)
            if not ok:
                st.error(capture)
                return
            expires = monotonic() + capture["expires_in"]
            ok, result = call(api, "POST", path + "/candidates", credential, payload={"capture_id": capture["capture_id"]})
            if not ok:
                st.error(result)
                return
            st.session_state["fingerprint_search"] = {
                "capture_id": capture["capture_id"], "expires": expires,
                "result": result, "verification": None,
            }

        search = st.session_state.get("fingerprint_search")
        if not search:
            return
        if search["expires"] <= monotonic():
            reset_fingerprint_panel()
            st.info("The sample expired. Capture a new sample to continue.")
            return

        result = search["result"]
        status = result["status"]
        message = FINGERPRINT_MESSAGES.get(status, "The search did not return a usable candidate.")
        if status == "candidate_found":
            st.info(message)
        else:
            st.warning(message)
        candidates = [item["patient_key"] for item in result["candidates"]]
        if candidates:
            st.text("Candidate keys: " + ", ".join(candidates))
        if status != "candidate_found" or len(candidates) != 1:
            return

        st.caption("A matching birth date is required to open an emergency case.")
        birth_date = st.date_input(
            "Birth date for corroboration (optional)", value=None, min_value=date(1900, 1, 1),
            key=f"fingerprint_dob_{search['capture_id']}",
        )
        if birth_date != search.get("birth_date"):
            search["birth_date"] = birth_date
            search["verification"] = None
        if st.button("Verify candidate", key=f"fingerprint_verify_{search['capture_id']}"):
            payload = {"capture_id": search["capture_id"], "patient_key": candidates[0]}
            if birth_date is not None:
                payload["birth_date"] = birth_date.isoformat()
                payload["purpose"] = "emergency_care"
            ok, verification = call(api, "POST", path + "/verify", credential, payload=payload)
            if ok:
                search["verification"] = verification
            else:
                search["verification"] = None
                st.error(verification)
        if verification := search["verification"]:
            if verification["status"] == "candidate_supported":
                if verification["birth_date_corroborated"]:
                    st.success("The synthetic sample and birth date support this candidate.")
                    if verification.get("case_handoff"):
                        with st.form(f"fingerprint_case_{search['capture_id']}"):
                            st.write(f"Verified patient: {candidates[0]}")
                            reason = st.text_area("Emergency reason for this candidate", max_chars=500)
                            categories = st.multiselect("Requested evidence for this candidate", list(CATEGORIES),
                                                        default=["allergies"], format_func=CATEGORIES.__getitem__)
                            if st.form_submit_button("Open case for verified candidate"):
                                if len(reason.strip()) < 8 or not categories:
                                    st.error("Choose evidence categories and enter at least 8 characters of justification.")
                                else:
                                    ok, case = call(api, "POST", "/emergency-cases/from-fingerprint", credential,
                                                    payload={"case_handoff": verification["case_handoff"],
                                                             "reason": reason.strip(), "categories": categories})
                                    if ok:
                                        select_opened_case(case["case_id"])
                                        reset_fingerprint_panel()
                                        st.rerun()
                                    else:
                                        st.error(case)
                else:
                    st.info("The synthetic sample supports this candidate. Birth date corroboration is still needed.")
            else:
                st.warning(FINGERPRINT_MESSAGES.get(verification["status"], "The candidate could not be corroborated."))


def dashboard(api, auth_mode="demo"):
    st.header("Emergency access")
    requester, approver = st.tabs(["Request and retrieve", "Review and approve"])
    with requester:
        clinician_label = "Clinician access token" if auth_mode == "oidc" else "Clinician token"
        clinician = role_credential("requester", clinician_label, "emergency_clinician")
        has_case = bool(st.session_state.get("emergency_requester_case_id"))
        with st.expander("Open by patient identifier", expanded=not has_case):
            identifier_form(api, clinician)
        fingerprint_panel(api, clinician)
        show_recent_cases(api, clinician)
        review_case(api, clinician, "requester")

    with approver:
        approver_label = "Approver access token" if auth_mode == "oidc" else "Approver token"
        approval_token = role_credential("approver", approver_label, "emergency_approver")
        show_review_queue(api, approval_token)
        review_case(api, approval_token, "approver")


def identifier_form(api, clinician):
    session = st.session_state.get("requester_session", 0)
    with st.form(f"new_emergency_case_{session}_{st.session_state.get('new_case_id', '')}"):
        patient, dob = st.columns(2)
        identifier = patient.text_input("Synthetic patient identifier", placeholder="00-0000-0000-0005")
        birth_date = dob.date_input("Birth date", value=None, min_value=date(1900, 1, 1), max_value=date.today())
        reason = st.text_area("Emergency reason", max_chars=500, height=90)
        categories = st.multiselect("Requested categories", list(CATEGORIES), default=["allergies"],
                                    format_func=CATEGORIES.__getitem__)
        if not st.form_submit_button("Open case", type="primary"):
            return
    if not (clinician and identifier.strip() and birth_date and categories):
        st.error("Enter a clinician token and complete all case fields.")
        return
    if len(reason.strip()) < 8:
        st.error("Enter at least 8 characters for the emergency reason.")
        return
    ok, result = call(api, "POST", "/emergency-cases", clinician, payload={
        "identifier": identifier.strip(), "birth_date": birth_date.isoformat(),
        "reason": reason.strip(), "categories": sorted(categories),
    })
    if not ok:
        st.error(result)
        return
    select_opened_case(result["case_id"])
    reset_fingerprint_panel()
    st.rerun()


def approval_form(api, base, credential, case, form_key):
    with st.form(form_key, enter_to_submit=False):
        choices = ("denied",) if case.get("access_inactive_reason") else ("approved", "denied")
        decision = st.selectbox("Decision", choices, index=None, format_func=str.capitalize)
        reason = st.text_area("Decision reason", max_chars=500)
        if not st.form_submit_button("Submit decision", type="primary"):
            return
    if not decision or len(reason.strip()) < 8:
        st.error("Choose a decision and enter at least 8 characters of justification.")
        return
    ok, result = submit_change(api, base, credential, case, "approval", decision=decision, reason=reason.strip())
    if ok:
        st.rerun()
    st.error(result)


def end_case_form(api, base, credential, case, case_key, action):
    closing = action == "close"
    title = "Close case" if closing else "Revoke case access"
    label = "Closure reason" if closing else "Revocation reason"
    with st.expander(title):
        if closing:
            st.caption("Close when care ends. Access ends for this case and its expanded requests. "
                       "Any pending fallback review stays open.")
        with st.form(case_key + "_" + action, enter_to_submit=False):
            reason = st.text_area(label, max_chars=500)
            if not st.form_submit_button("Close case" if closing else "Revoke access"):
                return
        if len(reason.strip()) < 8:
            st.error(f"Enter at least 8 characters for the {label.lower()}.")
            return
        ok, result = submit_change(api, base, credential, case, action, reason=reason.strip())
        if ok:
            st.rerun()
        st.error(result)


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

    if role == "requester":
        if case_id == st.session_state.get("new_case_id"):
            st.caption("Most recently opened case")
        st.button("Refresh case status")
    base = f"/cases/{case_id}"
    ok, case = call(api, "GET", base, credential)
    if not ok:
        st.error(case)
        return
    show_case(case)
    case_key = f"{key}_{st.session_state.get(role + '_session', 0)}_{case_id}_{case.get('case_version', 0)}"
    if role == "requester" and case["status"] == "pending_approval":
        request_fallback(api, base, credential, case, case_key)
    if role == "approver" and case.get("fallback", {}).get("review_status") == "pending":
        review_fallback(api, base, credential, case, case_key)
    if role == "approver" and case["status"] == "pending_approval":
        approval_form(api, base, credential, case, case_key + "_approval")
    active = case["status"] in ("approved", "fallback_active") and not case.get("access_inactive_reason")
    if role == "requester" and active:
        label = "Retrieve fallback evidence" if case["status"] == "fallback_active" else "Retrieve approved evidence"
        if st.button(label, key=case_key + "_retrieve", type="primary"):
            with st.spinner("Requesting an emergency token…"):
                ok, token = call(api, "POST", base + "/eot", credential)
            if ok:
                render_retrieval_stream(api, base, credential, token["token"])
            else:
                st.error(token)
        if case["status"] == "approved":
            request_additional_categories(api, base, credential, case, case_key)
    if role == "requester" and case["status"] in ("pending_approval", "approved", "fallback_active", "mandatory_review"):
        end_case_form(api, base, credential, case, case_key, "close")
    if active or case["status"] == "pending_approval":
        end_case_form(api, base, credential, case, case_key, "revoke")
    if st.button("Show audit history", key=key + "_audit"):
        ok, history = call(api, "GET", base + "/audit-history", credential)
        if ok:
            if not history["chain_valid"]:
                st.error("Case audit integrity check failed. Refer this case to the audit operator for checkpoint verification.")
            else:
                st.caption("Local case hash chain verified.")
                st.dataframe([{"Time": item["timestamp"], "Actor": item["actor_id"], "Event": item["event"]}
                              for item in history["events"]], hide_index=True)
        else:
            st.error(history)
    if st.button("Prepare FHIR audit export", key=key + "_fhir_export"):
        ok, bundle = call(api, "GET", base + "/audit-history/fhir", credential)
        if ok:
            st.download_button("Download FHIR audit JSON", json.dumps(bundle, indent=2),
                               file_name=f"audit-{case_id}.json", mime="application/fhir+json",
                               key=key + "_fhir_download")
        else:
            st.error(bundle)
