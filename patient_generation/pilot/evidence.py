"""Map the V3 history updates to evidence recorded at each outpatient visit."""
from patient_generation.consultation import TERMINOLOGY, coding, snomed

CONDITIONS = {
    "Asthma": ("195967001", "Asthma"),
    "Hypertension": ("38341003", "Hypertensive disorder"),
    "Type 2 diabetes": ("44054006", "Type 2 diabetes mellitus"),
    "Left knee osteoarthritis": ("239873007", "Osteoarthritis of knee"),
}
CONDITION_STATUS = {
    "active": "active", "improving": "active", "worsening": "active", "provisional": "active",
    "resolved": "resolved", "in_remission": "remission", "biochemical_recurrence": "recurrence",
    # The supplied status alone does not establish whether disease is still present.
    "treated": None, "under_surveillance": None,
}
MEDICINES = {
    "Amlodipine": ("386864001", "Amlodipine (substance)"),
    "Metformin": ("372567009", "Metformin (substance)"),
    "Losartan": ("373567002", "Losartan (substance)"),
    "Budesonide/formoterol": ("413717007", "Product containing budesonide and formoterol (medicinal product)"),
    "Cefixime": ("387536009", "Cefixime (substance)"),
    "Co-trimoxazole": ("398731002", "Product containing sulfamethoxazole and trimethoprim (medicinal product)"),
    "Telmisartan": ("387069000", "Telmisartan (substance)"),
    "Nitrofurantoin": ("373543005", "Nitrofurantoin (substance)"),
    "Apixaban": ("698090000", "Apixaban (substance)"),
    "Atorvastatin": ("373444002", "Atorvastatin (substance)"),
    "Ferrous sulfate": ("387402000", "Ferrous sulfate (substance)"),
    "Letrozole": ("386911004", "Letrozole (substance)"),
    "Anastrozole": ("386910003", "Anastrozole (substance)"),
    "Tiotropium": ("409169006", "Tiotropium (substance)"),
    "Prednisolone": ("116601002", "Prednisolone (substance)"),
    "Carbimazole": ("395831005", "Carbimazole (substance)"),
    "Levothyroxine": ("710809001", "Levothyroxine (substance)"),
}
ALLERGENS = {
    "Diclofenac": ("7034005", "Diclofenac (substance)"),
    "Co-trimoxazole": MEDICINES["Co-trimoxazole"],
}


def concept(system, code, display):
    return {"coding": [coding(system, code, display)]}


def labelled(label, codes):
    return dict(snomed(*codes[label]), text=label) if label in codes else {"text": label}


def history_fact(fact, patient):
    """Return the section, resource type, human-readable summary and source-specific fields."""
    kind, label, status = fact["kind"], fact["label"], fact["status"]
    recorded, event = fact["recorded_on"], fact["event_date"]
    if kind == "medication" and (fact["dose"] is not None or fact["frequency"] is not None):
        raise ValueError("This case mapper only handles undosed medication histories")
    detail = f"{label} ({status.replace('_', ' ')}). {fact['detail']}"
    source = f"Source {fact['evidence'].replace('_', ' ')}. Recorded {recorded}."
    if event:
        source += f" Reported event or status date {event}."
    fields = {"note": [{"text": f"{detail} {source}"}]}
    if kind == "condition" and status in CONDITION_STATUS:
        fields.update(subject=patient, recordedDate=recorded)
        if state := CONDITION_STATUS[status]:
            fields["clinicalStatus"] = concept(TERMINOLOGY + "condition-clinical", state, state.capitalize())
        if status == "provisional":
            fields["verificationStatus"] = concept(TERMINOLOGY + "condition-ver-status", status, "Provisional")
        fields["code"] = labelled(label, CONDITIONS)
        if label == "Left knee osteoarthritis":
            fields["bodySite"] = [{"text": "Left knee"}]
        return "history", "Condition", detail, fields
    if kind == "medication" and status in {"active", "stopped", "completed"}:
        fields.update(subject=patient, status=status, dateAsserted=recorded,
                      medicationCodeableConcept=dict(snomed(*MEDICINES[label]), text=label))
        if event:
            fields["effectivePeriod"] = {"start" if status == "active" else "end": event}
        return "medications", "MedicationStatement", detail, fields
    if kind == "allergy" and status in {"reported", "suspected"}:
        fields["patient"] = patient
        if fact["evidence"] == "patient_report":
            fields["asserter"] = patient
        if "hives" in fact["detail"].lower():
            reaction = snomed("126485001", "Urticaria")
        elif "rash" in fact["detail"].lower():
            reaction = {"text": "Rash"}
        else:
            raise ValueError(f"Unmapped reaction for {fact['fact_id']}")
        fields.update(recordedDate=recorded, category=["environment" if label == "Latex" else "medication"],
                      clinicalStatus=concept(TERMINOLOGY + "allergyintolerance-clinical", "active", "Active"),
                      verificationStatus=concept(TERMINOLOGY + "allergyintolerance-verification", "unconfirmed", "Unconfirmed"),
                      code=labelled(label, ALLERGENS), reaction=[{"manifestation": [reaction], "onset": event}])
        return "allergies", "AllergyIntolerance", detail, fields
    if kind == "procedure" and status in {"completed", "ongoing"}:
        fields.update(subject=patient, status="in-progress" if status == "ongoing" else status,
                      performedDateTime=event, code={"text": label})
        return "history", "Procedure", detail, fields
    fields.update(subject=patient, status="final")
    if fact["evidence"] == "patient_report":
        fields["performer"] = [patient]
    fields["effectiveDateTime"] = recorded
    fields.update(history_observation(fact, detail))
    if "effectivePeriod" in fields:
        del fields["effectiveDateTime"]
    return "findings", "Observation", detail, fields


def history_observation(fact, detail):
    """Document historical findings and discussions without ordering treatment."""
    kind, status, event = fact["kind"], fact["status"], fact["event_date"]
    if kind in {"allergy_history", "medication_history"} and status in {"unknown", "none_reported"}:
        code = {"text": fact["label"]}
        if status == "unknown":
            return {"code": code, "dataAbsentReason": concept(TERMINOLOGY + "data-absent-reason", "unknown", "Unknown")}
        return {"code": code, "valueString": detail}
    if kind == "admission" and status == "discharged":
        return {"code": {"text": "Previous hospital admission"}, "valueString": detail,
                "effectivePeriod": {"start": event, "end": fact["discharge_date"]}}
    if kind == "blood_group" and status == "documented":
        return {"code": {"text": "Historical ABO and RhD"}, "effectiveDateTime": event,
                "valueString": f"{fact['ABO']} {fact['RhD']}"}
    if kind == "immunization" and status == "recorded":
        return {"code": {"text": "Immunization history"}, "effectiveDateTime": event, "valueString": detail}
    if kind == "device" and status in {"in_place", "removed", "in_use", "discontinued"}:
        title = "Reported implant" if status == "in_place" else "Device history"
    elif kind == "adverse_effect" and status == "suspected":
        title = "Suspected adverse effect"
    elif kind == "procedure" and status == "proposed":
        title = "Proposed procedure"
    elif kind == "social_history" and status == "former":
        title = "Smoking history"
    else:
        raise ValueError(f"Unmapped clinical fact {fact['fact_id']}")
    return {"code": {"text": title}, "valueString": detail}
