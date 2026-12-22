"""Map only the evidence supplied for V3 patient SIM-P000114 to R4 resources."""
from patient_generation.consultation import TERMINOLOGY, coding, snomed

CONDITIONS = {
    "Asthma": ("195967001", "Asthma"),
    "Hypertension": ("38341003", "Hypertensive disorder"),
    "Type 2 diabetes": ("44054006", "Type 2 diabetes mellitus"),
    "Left knee osteoarthritis": ("239873007", "Osteoarthritis of knee"),
}
MEDICINES = {
    "Amlodipine": ("386864001", "Amlodipine (substance)"),
    "Metformin": ("372567009", "Metformin (substance)"),
    "Losartan": ("373567002", "Losartan (substance)"),
    "Budesonide/formoterol": ("413717007", "Product containing budesonide and formoterol (medicinal product)"),
}
MEASUREMENTS = {
    # LOINC, label, source unit, UCUM code. Keep text when the source lacks a precise test method.
    "Pulse": ("8867-4", "Heart rate", "bpm", "/min"),
    "SpO2": ("2708-6", "Oxygen saturation in Arterial blood", "%", "%"),
    "Temperature": ("8310-5", "Body temperature", "degC", "Cel"),
    "Systolic BP": ("8480-6", "Systolic blood pressure", "mmHg", "mm[Hg]"),
    "Diastolic BP": ("8462-4", "Diastolic blood pressure", "mmHg", "mm[Hg]"),
    "Pre-bronchodilator FEV1": ("20157-4", "FEV1 --pre bronchodilation", "L", "L"),
    "Post-bronchodilator FEV1": ("20155-8", "FEV1 --post bronchodilation", "L", "L"),
    "Pre-bronchodilator FVC": ("19877-0", "Forced vital capacity [Volume] Respiratory system --pre bronchodilation", "L", "L"),
    "HbA1c": ("4548-4", "Hemoglobin A1c/Hemoglobin.total in Blood", "%", "%"),
    "Left knee flexion": (None, "Left knee flexion", "deg", "deg"),
    "Pain on stairs": (None, "Pain on stairs out of ten", "/10", None),
}


def concept(system, code, display):
    return {"coding": [coding(system, code, display)]}


def measured_value(item):
    name = item["name"].removeprefix("Report ")
    name = name[:1].upper() + name[1:]
    code, display, unit, ucum = MEASUREMENTS[name]
    if item["unit"] != unit:
        raise ValueError(f"Wrong unit for {item['observation_id']}")
    label = concept("http://loinc.org", code, display) if code else {"text": display}
    value = {"value": item["value"], "unit": unit}
    if ucum:
        value.update(system="http://unitsofmeasure.org", code=ucum)
    return {"code": label, "valueQuantity": value}


def measurement_groups(items):
    """Blood pressure is one panel. Retain both source IDs on its components."""
    readings = [i for i in items if i["name"] in ("Systolic BP", "Diastolic BP")]
    pressure = {i["name"]: i for i in readings}
    if readings and (len(pressure) != 2 or len(readings) != 2 or any(i["source"] != "visit" for i in readings)):
        raise ValueError("Expected a pair of visit blood pressure measurements")
    for item in items:
        if item["name"] == "Diastolic BP":
            continue
        if item["name"] == "Systolic BP":
            parts = [item, pressure["Diastolic BP"]]
            label = f"Blood pressure {item['value']}/{parts[1]['value']} mmHg"
            values = {"code": concept("http://loinc.org", "85354-9", "Blood pressure panel with all children optional"),
                      "component": [dict(id=p["observation_id"], **measured_value(p)) for p in parts]}
        else:
            label = f"{item['name']} {item['value']} {item['unit']}"
            values = measured_value(item)
        yield item, label, values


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
    if kind == "condition" and status in {"active", "improving"}:
        fields.update(subject=patient, recordedDate=recorded,
                      clinicalStatus=concept(TERMINOLOGY + "condition-clinical", "active", "Active"),
                      code=dict(snomed(*CONDITIONS[label]), text=label))
        if label == "Left knee osteoarthritis":
            fields["bodySite"] = [{"text": "Left knee"}]
        return "history", "Condition", detail, fields
    if kind == "medication" and status in {"active", "stopped"}:
        fields.update(subject=patient, status=status, dateAsserted=recorded,
                      medicationCodeableConcept=dict(snomed(*MEDICINES[label]), text=label))
        if event:
            fields["effectivePeriod"] = {"end" if status == "stopped" else "start": event}
        return "medications", "MedicationStatement", detail, fields
    if (kind, label, status) == ("allergy", "Diclofenac", "reported"):
        fields.update(patient=patient, asserter=patient, recordedDate=recorded, category=["medication"],
                      clinicalStatus=concept(TERMINOLOGY + "allergyintolerance-clinical", "active", "Active"),
                      verificationStatus=concept(TERMINOLOGY + "allergyintolerance-verification", "unconfirmed", "Unconfirmed"),
                      code=dict(snomed("7034005", "Diclofenac (substance)"), text=label),
                      reaction=[{"manifestation": [snomed("126485001", "Urticaria")], "onset": event}])
        return "allergies", "AllergyIntolerance", detail, fields
    if kind == "procedure" and status == "completed":
        fields.update(subject=patient, status=status, performedDateTime=event, code={"text": label})
        return "history", "Procedure", detail, fields
    if (kind, status) in {("device", "in_place"), ("adverse_effect", "suspected")}:
        # Reported implant history and a suspected side effect are findings, not new orders or allergies.
        title = "Reported implant" if kind == "device" else "Suspected adverse effect"
        fields.update(subject=patient, status="final", performer=[patient], effectiveDateTime=recorded,
                      code={"text": title}, valueString=detail)
        return "findings", "Observation", detail, fields
    raise ValueError(f"Unmapped clinical fact {fact['fact_id']}")
