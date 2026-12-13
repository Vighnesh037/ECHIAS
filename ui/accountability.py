"""Patient access notices and independent institutional review in the synthetic dashboard."""
from datetime import datetime, timezone
from uuid import uuid4

import streamlit as st

from ui.emergency import CATEGORIES, call


CONCERNS = {
    "unrecognized_access": "I don't recognize this access",
    "incorrect_information": "Some information is incorrect",
    "other": "Another concern",
}
OUTCOMES = {
    "explained": "Access explained",
    "correction_requested": "Correction requested",
    "referred_for_investigation": "Referred for investigation",
}
RISK_OUTCOMES = {"validated": "Validate for follow-up", "dismissed": "Dismiss as explained",
                 "overturned": "Overturn the earlier validation"}


def time_label(value, *, seconds=False):
    moment = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    return moment.strftime("%d %b %Y %H:%M:%S UTC" if seconds else "%d %b %Y %H:%M UTC")


def clear_drafts():
    for key in list(st.session_state):
        if key.startswith("portal_form_"):
            del st.session_state[key]
    st.session_state.pop("portal_confirmation", None)
    st.session_state["portal_session"] = uuid4().hex


def sign_out():
    st.session_state["portal_credential"] = ""
    clear_drafts()


def submit(api, path, credential, confirmation, payload=None):
    ok, result = call(api, "POST", path, credential, payload=payload)
    if ok:
        st.session_state["portal_confirmation"] = confirmation
        st.rerun()
    st.error(result)


def access_summary(record):
    st.text(f"Facility · {record['facility_id']}")
    st.text("Purpose · Emergency care")
    st.text("Authorized categories · " + ", ".join(CATEGORIES[item] for item in record["categories"]))
    st.text("First access · " + time_label(record["first_access_at"]))
    if record["last_access_at"] != record["first_access_at"]:
        st.text("Latest access · " + time_label(record["last_access_at"]))
    st.caption(f"Case reference · {record['case_id']}")


def select_access(records, label, prefix):
    by_case = {entry["case_id"]: entry for entry in records}

    def label_record(case_id):
        record = by_case[case_id]
        return f"{record['facility_id']} · {time_label(record['first_access_at'])} · {case_id[:8]}"

    case_id = st.selectbox(label, list(by_case), format_func=label_record, key=prefix + "_case")
    return by_case[case_id]


def patient_portal(api, credential, prefix):
    ok, result = call(api, "GET", "/patient/access-history", credential)
    if not ok:
        st.error(result)
        return
    st.subheader("Emergency access history")
    accesses = result["accesses"]
    if not accesses:
        st.info("There are no released access notices in your portal.")
        return
    unread = sum(item["notification"]["read_at"] is None for item in accesses)
    st.caption(f"Unread notices · {unread}")
    access = select_access(accesses, "Access notice", prefix)
    access_summary(access)
    case_id = access["case_id"]
    notice = access["notification"]
    st.caption("Notice released · " + time_label(notice["released_at"]))
    if notice["read_at"]:
        st.caption("Marked as read · " + time_label(notice["read_at"]))
    elif st.button("Mark as read", key=prefix + "_read_" + case_id):
        submit(api, f"/patient/notifications/{case_id}/read", credential, "Notice marked as read.")

    ok, result = call(api, "GET", "/patient/concerns", credential)
    if not ok:
        st.error(result)
        return
    st.subheader("Concerns about this access")
    for concern in result["concerns"]:
        if concern["case_id"] == case_id:
            st.text(CONCERNS[concern["category"]] + " · " + time_label(concern["submitted_at"]))
            if concern["status"] == "pending":
                st.info("Your concern is awaiting independent review.")
            else:
                st.text(OUTCOMES[concern["outcome"]] + " · " + time_label(concern["reviewed_at"]))
    form_key = prefix + "_concern_" + case_id
    with st.form(form_key, clear_on_submit=False):
        category = st.selectbox("Type of concern", list(CONCERNS), index=None, format_func=CONCERNS.__getitem__,
                                key=form_key + "_category")
        message = st.text_area("What would you like reviewed?", max_chars=500, key=form_key + "_message")
        if st.form_submit_button("Send concern"):
            if category and len(message.strip()) >= 8:
                submit(api, "/patient/concerns", credential, "Your concern was submitted for independent review.",
                       {"case_id": case_id, "category": category, "message": message.strip()})
            else:
                st.error("Choose a concern type and enter at least 8 characters.")


def notification_queue(api, credential, prefix):
    ok, result = call(api, "GET", "/review/notifications", credential)
    if not ok:
        st.error(result)
        return
    notices = result["notifications"]
    if not notices:
        st.info("No patient notices are awaiting a safety decision at this facility.")
        return
    access = select_access(notices, "Notice to review", prefix)
    st.text(f"Patient · {access['patient_key']}")
    access_summary(access)
    if access["deferred_at"]:
        st.caption("Previously deferred · " + time_label(access["deferred_at"]))
        st.text(f"Deferral reason · {access['defer_reason']}")
    if not access["release_ready"]:
        st.info("The case still has active emergency access. The notice can be released once access ends.")
    actions = {"release": "Release to patient portal", "defer": "Defer notification"}
    options = list(actions) if access["release_ready"] else ["defer"]
    form_key = prefix + "_notice_" + access["case_id"]
    with st.form(form_key):
        action = st.selectbox("Notification decision", options, index=None, format_func=actions.__getitem__,
                              key=form_key + "_action")
        reason = st.text_area("Reason for the safety decision", max_chars=500, key=form_key + "_reason")
        if st.form_submit_button("Record notification decision"):
            if action and len(reason.strip()) >= 8:
                confirmation = "Notice released to the patient portal." if action == "release" else "Notification deferred."
                submit(api, f"/review/notifications/{access['case_id']}/{action}", credential, confirmation,
                       {"reason": reason.strip()})
            else:
                st.error("Choose a decision and enter at least 8 characters of justification.")


def concern_queue(api, credential, prefix):
    ok, result = call(api, "GET", "/review/concerns", credential)
    if not ok:
        st.error(result)
        return
    concerns = {item["concern_id"]: item for item in result["concerns"]}
    if not concerns:
        st.info("No patient concerns are awaiting review at this facility.")
        return

    def label_concern(concern_id):
        item = concerns[concern_id]
        return f"{CONCERNS[item['category']]} · {time_label(item['submitted_at'])} · {concern_id[:8]}"

    concern_id = st.selectbox("Concern to review", list(concerns), format_func=label_concern, key=prefix + "_concern")
    item = concerns[concern_id]
    access_summary(item["access"])
    st.text(f"Requester · {item['requester_id']}")
    st.text("Authorization · " + ("Emergency fallback" if item["approval_mode"] == "fallback" else "Independent approval"))
    st.text(item["message"])
    form_key = prefix + "_review_" + concern_id
    with st.form(form_key):
        outcome = st.selectbox("Review outcome", list(OUTCOMES), index=None, format_func=OUTCOMES.__getitem__,
                               key=form_key + "_outcome")
        reason = st.text_area("Internal review findings", max_chars=500, key=form_key + "_reason")
        if st.form_submit_button("Complete concern review"):
            if outcome and len(reason.strip()) >= 8:
                submit(api, f"/review/concerns/{concern_id}/review", credential, "Concern review recorded.",
                       {"outcome": outcome, "reason": reason.strip()})
            else:
                st.error("Choose an outcome and document at least 8 characters of findings.")


def risk_queue(api, credential, prefix):
    ok, result = call(api, "GET", "/review/risk-alerts", credential)
    if not ok:
        st.error(result)
        return
    items = {item["alert_id"]: item for item in result["alerts"]}
    if not items:
        st.info("No risk alerts are available for independent review at this facility.")
        return

    def label_alert(alert_id):
        item = items[alert_id]
        return f"{item['label']} · {item['status']} · {time_label(item['detected_at'])} · {alert_id[:8]}"

    alert_id = st.selectbox("Risk alert", list(items), format_func=label_alert, key=prefix + "_risk")
    path = f"/review/risk-alerts/{alert_id}"
    ok, alert = call(api, "GET", path, credential)
    if not ok:
        st.error(alert)
        return
    st.text(f"Account · {alert['actor_id']}")
    st.text(f"{alert['label']} · {alert['threshold']} events within {alert['window_minutes']} minutes")
    for item in alert["evidence"]:
        context = "Cross-facility lookup" if alert["rule"] == "repeated_facility_mismatch" else "Candidate search"
        if item["case_id"]:
            context = f"Case {item['case_id']}"
        if "duty_window_utc" in item:
            context += f" · Duty hours {item['duty_window_utc']} UTC"
        st.text(f"{time_label(item['recorded_at'], seconds=True)} · {context}")
    for decision in alert["decisions"]:
        st.text(f"{decision['outcome'].capitalize()} · {decision['reviewer_id']} · {time_label(decision['recorded_at'])}")
        st.text(decision["reason"])
    key = f"{prefix}_risk_{alert_id}_{alert['revision']}"
    with st.form(key):
        outcome = st.selectbox("Risk review decision", alert["allowed_outcomes"],
                               format_func=RISK_OUTCOMES.__getitem__, index=None, key=key + "_outcome")
        reason = st.text_area("Reason for the risk decision", max_chars=500, key=key + "_reason")
        if st.form_submit_button("Record risk decision"):
            if outcome and len(reason.strip()) >= 8:
                submit(api, path + "/decisions", credential, "Risk review decision recorded.",
                       {"expected_revision": alert["revision"], "outcome": outcome, "reason": reason.strip()})
            else:
                st.error("Choose an outcome and enter at least 8 characters of justification.")


def accountability_portal(api, view):
    patient = view == "patient"
    st.title("Patient portal" if patient else "Institutional review")
    label = "Patient access token" if patient else "Institutional reviewer access token"
    credential = st.text_input(label, type="password", key="portal_credential", on_change=clear_drafts).strip()
    if not credential:
        return
    st.button("Sign out", on_click=sign_out)
    st.button("Refresh")
    if confirmation := st.session_state.pop("portal_confirmation", None):
        st.success(confirmation)
    prefix = "portal_form_" + st.session_state.setdefault("portal_session", uuid4().hex)
    if patient:
        patient_portal(api, credential, prefix)
    else:
        queue = st.radio("Review queue", ("Patient notices", "Patient concerns", "Risk alerts"),
                         horizontal=True, key=prefix + "_queue")
        if queue == "Patient notices":
            notification_queue(api, credential, prefix)
        elif queue == "Patient concerns":
            concern_queue(api, credential, prefix)
        else:
            risk_queue(api, credential, prefix)
