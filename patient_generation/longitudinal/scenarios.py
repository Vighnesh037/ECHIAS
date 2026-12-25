"""Offline source-derived oracles and isolated synthetic counterfactual inputs."""
from datetime import datetime, timedelta

from .registry import CUTOFF, require

CATEGORIES = {"allergy": "allergies", "allergy_history": "allergies", "condition": "conditions",
              "medication": "medications", "order": "orders", "medication_history": "medications"}


def ground_truth(patient, case, routes):
    """Derive answers from source events before any runtime FHIR extraction."""
    facts, snapshots, latest = [], [], {}
    for event, r in zip(case["visits"], routes, strict=True):
        visible = []
        for fact in event["history_updates"]:
            kind = fact["kind"]
            latest[kind, fact["label"]] = fact
            facts.append(dict(id=fact["fact_id"], context=r["context_id"], category=CATEGORIES.get(kind, "history"),
                              kind=kind, label=fact["label"], state=fact["status"], occurred=fact["event_date"],
                              recorded=fact["recorded_on"], available=r["available_at"]))
            visible.append(fact["fact_id"])
        for o in event["observations"]:
            measured = r["visit_date"] if o["source"] == "visit" else None
            recency = "unknown" if not measured else (
                "stale" if (datetime.fromisoformat(CUTOFF) - datetime.fromisoformat(measured)).days > 90 else "recent")
            facts.append(dict(id=o["observation_id"], context=r["context_id"], category="findings",
                              label=o["name"], value=o["value"], unit=o["unit"], occurred=measured,
                              recorded=r["visit_date"], available=r["available_at"], recency_at_cutoff=recency))
            visible.append(o["observation_id"])
        snapshots.append(dict(as_of=r["available_at"], new_ids=visible, hip=r["hip_id"], context=r["context_id"],
                              document=r["document_id"], latest_by_label=[f["fact_id"] for f in latest.values()],
                              medication_states={k[1]: f["status"] for k, f in latest.items() if k[0] == "medication"},
                              allergy_scope_ids=[f["id"] for f in facts if f["category"] == "allergies"],
                              missing_semantics="unknown unless explicitly documented"))
    return dict(patient_id=patient["patient_id"], kit_patient_id=patient["kit_patient_id"],
                facts=facts, snapshots=snapshots)


def overlays(routes):
    """Each case starts from a fresh copy. Evidence overlays operate before grouping."""
    ix = {r["context_id"]: r for r in routes}
    a, b, c, d = ("SIM-C0000566", "SIM-C0000567", "SIM-C0000568", "SIM-C0000767")
    cases, answers = [], []

    def fault(name, context, layer, operation, expected, **data):
        r = ix[context]
        cases.append(dict(id=name, patient=r["patient_id"], hip=r["hip_id"], context=context,
                          baseline_sha256=r["sha256"], layer=layer, operation=operation, **data))
        answers.append(dict(id=name, **expected))

    allergy = a + "-F07"
    fault("identical", a, "evidence", "repeat", dict(duplicates=[[allergy, allergy]], conflicts=[]), fact=allergy)
    fault("equivalent", a, "evidence", "copy", dict(duplicates=[[allergy, "copy-1"]], conflicts=[]),
          fact=allergy, changes=dict(id="copy-1", label="DICLOFENAC", original=allergy))
    fault("allergy_conflict", c, "evidence", "append", dict(conflicts=[[allergy, "denial"]], duplicates=[]),
          item=dict(id="denial", kind="allergy_history", label="Diclofenac", state="explicitly_denied"))
    fault("blood_conflict", d, "evidence", "append", dict(conflicts=[[d+"-F01", "blood-2"]]),
          item=dict(id="blood-2", kind="blood_group", label="ABO and RhD", value="A positive"))
    fault("dose_conflict", b, "evidence", "append_pair", dict(conflicts=[["dose-1", "dose-2"]]),
          items=[dict(id=f"dose-{n}", drug="Losartan", recorded=ix[b]["recorded_at"], unit="mg", amount=v)
                 for n, v in enumerate((1, 2), 1)])
    fault("superseded", b, "evidence", "reconcile", dict(current=b+"-F01", state="stopped", historical=a+"-F04"),
          facts=[a+"-F04", b+"-F01"])
    fault("stale", b, "evidence", "as_of", dict(recency="stale"), fact=b+"-O03", as_of=CUTOFF)
    fault("unknown", a, "evidence", "replace_category", dict(summary="unknown"), category="allergies",
          state="unknown")
    fault("negative", a, "evidence", "replace_category", dict(summary="reported negative, source and time required"),
          category="allergies", state="none_reported")
    for name, op, data in [
        ("missing_field", "remove", {"path": "/entry/0/resource/status"}),
        ("malformed", "truncate_bytes", {"length": 120}),
        ("invalid_reference", "replace", {"path": "/entry/0/resource/subject/reference", "value": "Patient/missing"}),
        ("wrong_patient", "replace", {"path": "/entry/3/resource/identifier/0/value", "value": "00-0000-0000-0154"}),
        ("wrong_provider", "route_as", {"hip_id": "HIP5"})]:
        fault(name, a, "document", op, dict(action="reject_or_quarantine", disclose=False), **data)
    for name, operation in [("timeout", "delay"), ("outage", "offline"), ("partial", "partial_response"),
                            ("category_unavailable", "omit_allergies")]:
        fault(name, c, "transport", operation, dict(retain_hip="HIP4", complete=False, absence_assertion=False),
              delay_ms=20000 if name == "timeout" else 0)
    fault("network_duplicate", a, "transport", "return_twice", dict(document_count=1, lineage="preserve"))
    fault("late", c, "transport", "delay_with_overlay", dict(before=[allergy], after=[allergy, "denial"],
          conflict=True, overwrite=False), delay_ms=2300, overlay="allergy_conflict")
    return cases, answers


def controls(routes):
    """Counterfactual claims and event sequences only. No token minting or runtime seeding."""
    v = next(r for r in routes if r["context_id"] == "SIM-C0000566")
    actor, site = v["doctor_id"], v["hospital_id"]
    reviewer = "SIM-REVIEW-" + site
    base = dict(sub=actor, facility=site, patient=v["patient_id"], case="SIM-E1", purpose="emergency_care",
                audience=v["hip_id"], scope=["allergies"], jti="SIM-J1", issued=0, expires=120)
    patterns = [
        ("approved", ["request", "approve", "use"], "allowed", {}),
        ("rejected", ["request", "reject", "use"], "deny", {}),
        ("expired_approval", ["request", "approve", "issue_at_901s"], "deny", {}),
        ("self_approval", ["request", "self_approve"], "deny", {}),
        ("fallback", ["coverage_outage", "immediate_threat", "narrow_fallback"], "review_required", {}),
        ("abuse", ["coverage_available", "fallback"], "deny_and_alert", {}),
        ("scope", ["request", "approve", "expand_without_approval"], "deny", {"scope": ["allergies","history"]}),
        ("expanded", ["request", "approve", "justify", "independent_reapproval"], "new_scope_only", {}),
        ("wrong_patient", ["use"], "deny", {"patient": "ABHA900154"}),
        ("wrong_site", ["use"], "deny", {"facility": "HFR9005"}),
        ("wrong_audience", ["use"], "deny", {"audience": "HIP5"}),
        ("wrong_case", ["use"], "deny", {"case": "SIM-E2"}),
        ("expired", ["use_at_121s"], "deny", {}),
        ("revoked", ["revoke", "use"], "deny", {}),
        ("replay", ["use", "use"], "allow_once_then_deny", {}),
        ("overrides", ["fallback"] * 3, "enhanced_review", {}),
        ("suspicious", ["token_use_denied"] * 4, "review_alert", {}),
        ("failed_login", ["authentication_failed"] * 4, "no_session", {}),
        ("volume", ["case_created"] * 6, "review_alert", {}),
        ("complaint", ["close", "notify", "concern", "unsubstantiated"], "unchanged_trust", {}),
        ("validated", ["concern", "review_evidence", "validated_misuse"], "enhanced_scrutiny", {}),
        ("corrected", ["validated_misuse", "appeal", "overturned"], "restore_trust", {}),
        ("deferred_notice", ["close", "safety_deferral", "release"], "one_notification", {}),
        ("audit_edit", ["append", "checkpoint", "modify_event"], "integrity_failure", {}),
        ("rollback", ["append", "checkpoint", "truncate"], "checkpoint_mismatch", {}),
    ]
    patients = sorted({r["patient_id"] for r in routes if r["hospital_id"] == site})
    require(len(patients) >= 6, "Insufficient linked patients for volume case")
    inputs, answers = [], []
    for name, actions, expected, change in patterns:
        events = []
        for n, action in enumerate(actions):
            who = reviewer if action in {"approve", "reject", "independent_reapproval", "review_evidence",
                                          "validated_misuse", "unsubstantiated", "overturned", "release"} else actor
            if action == "concern":
                who = base["patient"]
            event = dict(action=action, actor=who, seconds={"use_at_121s":121, "issue_at_901s":901}.get(action, n))
            if name == "volume":
                event.update(patient=patients[n], case=f"SIM-V{n}")
            if action in ("validated_misuse", "overturned", "unsubstantiated"):
                event.update(review_id="review-" + name, evidence="synthetic review " + name, reason=action)
            events.append(event)
        inputs.append(dict(id=name, expected_binding=base, presented_claims={**base, **change},
                           independent_reviewer=reviewer, events=events))
        answers.append(dict(id=name, outcome=expected))
    return inputs, answers
