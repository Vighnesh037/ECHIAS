"""Render V3 measurements without inferring specimens, test methods or reference ranges."""
from math import isfinite

from patient_generation.consultation import coding


# Only use a LOINC term when the supplied label is sufficiently specific.
# Names follow the V3 CSV after removing its "Report " prefix.
LOINC = {
    "Pulse": ("8867-4", "Heart rate", "bpm"),
    "Respiratory rate": ("9279-1", "Respiratory rate", "breaths/min"),
    "Weight": ("29463-7", "Body weight", "kg"),
    "SpO2": ("2708-6", "Oxygen saturation in Arterial blood", "%"),
    "Temperature": ("8310-5", "Body temperature", "degC"),
    "Systolic BP": ("8480-6", "Systolic blood pressure", "mmHg"),
    "Diastolic BP": ("8462-4", "Diastolic blood pressure", "mmHg"),
    "FEV1": ("20150-9", "FEV1", "L"),
    "Pre-bronchodilator FEV1": ("20157-4", "FEV1 --pre bronchodilation", "L"),
    "Post-bronchodilator FEV1": ("20155-8", "FEV1 --post bronchodilation", "L"),
    "FVC": ("19870-5", "Forced vital capacity [Volume] Respiratory system", "L"),
    "Pre-bronchodilator FVC": ("19877-0", "Forced vital capacity [Volume] Respiratory system --pre bronchodilation", "L"),
    "Post-bronchodilator FVC": ("19875-4", "Forced vital capacity [Volume] Respiratory system --post bronchodilation", "L"),
    "FEV1/FVC": ("19926-5", "FEV1/FVC", "%"),
    "Post-bronchodilator FEV1/FVC": ("69970-2", "FEV1/FVC --post bronchodilation", "%"),
    "HbA1c": ("4548-4", "Hemoglobin A1c/Hemoglobin.total in Blood", "%"),
}
UCUM = {
    "bpm": "/min", "breaths/min": "/min", "mmHg": "mm[Hg]", "degC": "Cel",
    "10^9/L": "10*9/L", "mIU/L": "m[IU]/L", "mL/min/1.73m2": "mL/min/{1.73_m2}",
    **{unit: unit for unit in ("%", "L", "cm", "deg", "fL", "g/dL", "kg", "m", "mg/dL",
                               "min", "mm", "ms", "ng/dL", "ng/mL", "pg/mL", "U/L")},
}


def loinc(code, display):
    return {"coding": [coding("http://loinc.org", code, display)]}


def measured_value(item):
    name = item["name"].removeprefix("Report ")
    name = name[:1].upper() + name[1:]
    value, unit = item["value"], item["unit"]
    if name in LOINC:
        code, display, expected = LOINC[name]
        if unit != expected:
            raise ValueError(f"Wrong unit for {item['observation_id']}")
        label = loinc(code, display)
    else:
        label = {"text": name}
    if isinstance(value, str) and value.strip() and unit is None:
        return {"code": label, "valueString": value}
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"Expected a finite number for {item['observation_id']}")
    quantity = {"value": value, "unit": unit}
    if unit in ("/5", "/10"):
        # A score out of ten is a scale, not a UCUM rate.
        if not 0 <= value <= int(unit[1:]):
            raise ValueError(f"Score outside its scale for {item['observation_id']}")
        label = {"text": name + (" out of ten" if unit == "/10" else " out of five")}
    elif unit in UCUM:
        quantity.update(system="http://unitsofmeasure.org", code=UCUM[unit])
    else:
        raise ValueError(f"Unsupported unit for {item['observation_id']}")
    return {"code": label, "valueQuantity": quantity}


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
            values = {"code": loinc("85354-9", "Blood pressure panel with all children optional"),
                      "component": [dict(id=p["observation_id"], **measured_value(p)) for p in parts]}
        else:
            values = measured_value(item)
            label = f"{item['name']} {item['value']}"
            if item["unit"] is not None:
                label += " " + item["unit"]
        yield item, label, values
