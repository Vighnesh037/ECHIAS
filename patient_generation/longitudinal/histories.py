"""Seeded outpatient scenarios. These are synthetic source events, never clinical advice."""
from datetime import date, datetime, timedelta
from random import Random

from patient_generation.pilot.consultation import RegistryConsultation, narrative
from patient_generation.pilot.evidence import MEDICINES, concept
from patient_generation.consultation import TERMINOLOGY, snomed
from .registry import age, require

# Each course has a reason, an assessment and an explicit change in evidence at each review.
COURSES = {
    "prevention": (
        ("Preventive review", "Baseline activity and family history recorded."),
        ("Intermittent nasal congestion", "Seasonal symptoms reported without a confirmed trigger."),
        ("Symptom review", "Congestion has settled since the previous visit."),
        ("Immunization history", "Patient or caregiver recalls a prior vaccination."),
        ("Interval health review", "Activity tolerance and interval illness reviewed.")),
    "injury": (
        ("Ankle pain after a fall", "A soft tissue injury is suspected."),
        ("Ankle review", "Walking tolerance is improving."),
        ("Mobility review", "Residual stiffness follows prolonged activity."),
        ("Rehabilitation review", "Usual walking activity has resumed."),
        ("Interval review", "No recurrent ankle pain reported.")),
    "asthma": (
        ("Wheeze on exertion", "Established asthma and inhaler history recorded."),
        ("Symptom review", "Occasional symptoms persist with dust exposure."),
        ("Outside result review", "Outside lung function measurement reviewed."),
        ("Medication review", "Continuing inhaler use reported."),
        ("Activity review", "Fewer symptoms on usual activity.")),
    "pressure": (
        ("Blood pressure review", "Previously diagnosed hypertension. Medication list reconciled."),
        ("Ankle swelling", "Possible medication intolerance. A change is recorded."),
        ("Medication check", "Swelling improved after the reported medication change."),
        ("Blood pressure follow-up", "Interval pressure and tolerance reviewed."),
        ("Long-term review", "Ongoing therapy reported.")),
    "diabetes": (
        ("Chronic disease review", "Type 2 diabetes recorded from prior care."),
        ("Outside laboratory review", "Outside glycated haemoglobin result reviewed."),
        ("Medication reconciliation", "Continuing medication reported."),
        ("Interval review", "Second outside glycated haemoglobin result reviewed."),
        ("Chronic disease follow-up", "Current medication and activity history reviewed.")),
    "iron": (
        ("Fatigue", "Previously assessed iron deficiency. An oral medication order is recorded."),
        ("Laboratory review", "An outside haemoglobin result was brought to clinic."),
        ("Course review", "The patient reports completing the course."),
        ("Follow-up measurement", "Outside haemoglobin measurement reviewed again."),
        ("Activity review", "Fatigue has resolved by patient report.")),
    "child": (
        ("Child health review", "Caregiver reports immunization history."),
        ("Acute runny nose", "Self-limiting upper respiratory illness suspected."),
        ("Interval review", "Respiratory symptoms have resolved."),
        ("Development review", "Caregiver describes progress in usual activities."),
        ("Preventive review", "Activity and caregiver concerns reviewed.")),
}


def course_for(years, rng):
    if years < 12:
        return "child"
    choices = ["prevention", "prevention", "injury", "asthma"]
    if years >= 18:
        choices.append("iron")
    if years >= 40:
        choices.extend(["pressure", "diabetes"])
    return rng.choice(choices)


def history(person, visits):
    rng = Random("v4/42/" + person["kit_patient_id"])
    years = age(person["birth_date"], visits[0]["visit_date"])
    course = course_for(years, rng)
    baseline = rng.randint(65, 83) if years >= 12 else rng.randint(92, 105)
    offset = rng.randint(-5, 5)
    prior = date.fromisoformat(visits[0]["visit_date"]) - timedelta(days=40)
    require(prior.isoformat() > person["birth_date"], "Insufficient pre-visit history")
    events = []
    for i, (v, (reason, assessment)) in enumerate(zip(visits, COURSES[course], strict=True)):
        key, day = v["context_id"], v["visit_date"]
        facts, obs = [], []

        def add(kind, label, status, detail, when=day, evidence="visit", **extra):
            facts.append(dict(fact_id=f"{key}-F{len(facts)+1:02}", kind=kind, label=label, status=status,
                              detail=detail, recorded_on=day, event_date=when, evidence=evidence, **extra))

        def medicine(name, state, detail, when=None):
            add("medication", name, state, detail, when, "patient_report", dose=None, frequency=None)

        def measure(name, value, unit, source="visit"):
            obs.append(dict(observation_id=f"{key}-O{len(obs)+1:02}", name=name,
                            value=value, unit=unit, source=source))

        if i == 0:
            if rng.random() < .24:
                add("allergy_history", "Allergy history", "none_reported",
                    "No known allergies reported at interview.", None, "patient_report")
            else:
                add("allergy_history", "Allergy history", "unknown",
                    "Prior reaction history unavailable.", None, "patient_report")
            if years >= 18 and course != "prevention" and rng.random() < .28:
                add("family_history", "Family history", "reported",
                    "Parent with hypertension by history.", None, "patient_report")
            if person["gender"] == "female" and 23 <= years <= 40 and rng.random() < .35:
                add("obstetric_history", "Prior pregnancy", "historical",
                    "Past pregnancy reported. Current pregnancy status unknown.", None, "patient_report")
            if years >= 55 and rng.random() < .18:
                add("admission", "Prior hospital stay", "discharged", "Admission for cataract surgery.",
                    prior.isoformat(), "patient_report", discharge_date=(prior + timedelta(days=1)).isoformat())
                add("procedure", "Cataract surgery", "completed", "Reported lens replacement.",
                    prior.isoformat(), "patient_report")
                add("device", "Intraocular lens", "in_place", "Reported after surgery.",
                    prior.isoformat(), "patient_report")
        if i == 2 and events[0]["history_updates"][0]["status"] == "unknown" and rng.random() < .25:
            add("allergy", "Latex", "reported", "Rash after glove exposure recalled at this visit.",
                prior.isoformat(), "patient_report")
        if course in ("child", "prevention"):
            if i == (0 if course == "child" else 3):
                add("immunization", "Vaccination history", "recorded", "Product and lot unknown.",
                    prior.isoformat(), "patient_report")
            if i in (1, 2):
                add("condition", "Nasal congestion", "active" if i == 1 else "resolved", assessment)
            if i == (3 if course == "child" else 0):
                add("family_history", "Family history", "unknown", "Family history incomplete.", None,
                    "patient_report")
        elif course == "injury":
            if i in (0, 1, 3):
                add("condition", "Ankle injury", {0:"provisional", 1:"improving", 3:"resolved"}[i], assessment)
            measure("Ankle pain", [rng.randint(5, 7), 3, 2, 0, 0][i], "/10")
        elif course == "asthma":
            if i == 0:
                add("condition", "Asthma", "active", "Established diagnosis on prior record.", None, "referral")
            if i in (0, 3):
                medicine("Budesonide/formoterol", "active", "Inhaler use reported.")
            if i == 2:
                measure("FEV1", round(rng.uniform(1.7, 2.9), 2), "L", "external_report")
            measure("Respiratory rate", rng.randint(14, 19), "breaths/min")
        elif course == "pressure":
            measure("Systolic BP", [147, 142, 139, 135, 132][i] + offset, "mmHg")
            measure("Diastolic BP", [92, 88, 86, 84, 82][i] + offset, "mmHg")
            if i == 0:
                add("condition", "Hypertension", "active", "Prior diagnosis.", None, "referral")
                medicine("Amlodipine", "active", "Reported at first review.")
            if i == 1:
                add("adverse_effect", "Ankle swelling", "suspected", "Reported while taking amlodipine.")
                medicine("Amlodipine", "stopped", "Discontinued per updated list.", day)
                medicine("Losartan", "active", "Reported replacement.", day)
            if i == 4:
                medicine("Losartan", "active", "Still on reported list.")
        elif course == "diabetes":
            if i == 0:
                add("condition", "Type 2 diabetes", "active", "Previous diagnosis.", None, "referral")
            if i in (0, 2, 4):
                medicine("Metformin", "active", "Patient-reported ongoing use.")
            if i in (1, 3):
                measure("HbA1c", round((7.8 if i == 1 else 7.3) + offset / 10, 1), "%", "external_report")
        elif course == "iron":
            if i == 0:
                add("condition", "Iron deficiency", "active", "Prior diagnosis.", None, "referral")
                add("order", "Ferrous sulfate", "active", "Oral order. Dose not supplied.")
            if i in (1, 3):
                measure("Haemoglobin", round((10.9 if i == 1 else 12.1) + offset / 10, 1),
                        "g/dL", "external_report")
            if i in (1, 2):
                medicine("Ferrous sulfate", "active" if i == 1 else "completed", assessment, day if i == 2 else None)
            if i == 4:
                add("condition", "Fatigue", "resolved", assessment)
        measure("Pulse", baseline + rng.randint(-4, 5) + (12 if age(person["birth_date"], day) < 2 else 0), "bpm")
        measure("Temperature", round(rng.uniform(36.4, 37.2), 1), "degC")
        review = any(o["source"] == "external_report" for o in obs)
        events.append(dict(synthetic=True, context_id=key, date=day, age_years=age(person["birth_date"], day),
                           title=reason, reason=reason, assessment=assessment,
                           follow_up_or_disposition="Outpatient review documented.",
                           visit_kind="outside_review" if review else "outpatient", observations=obs,
                           history_updates=facts))
    return dict(synthetic=True, source="v4-programmatic", patient=person["kit_patient_id"],
                course=course, visits=events)


class Consultation(RegistryConsultation):
    """V3 mapping plus history-only observations and genuine simulated orders."""
    def __init__(self, record, patient, hospital, doctor, visit):
        super().__init__(record, patient, hospital, doctor, visit)
        self.timestamp = (datetime.fromisoformat(visit["start"]) + timedelta(minutes=30)).isoformat()

    def add_visit(self):
        super().add_visit()
        encounter = self.entries[-1]["resource"]
        encounter["period"]["start"] = self.visit["start"]
        encounter["reasonCode"] = [{"text": self.record["reason"]}]

    def sections(self):
        extra = {"family_history", "obstetric_history", "order"}
        facts = self.record["history_updates"]
        record = self.record
        self.record = dict(record, history_updates=[f for f in facts if f["kind"] not in extra])
        try:
            sections = super().sections()
        finally:
            self.record = record
        for f in facts:
            if f["kind"] not in extra:
                continue
            key = f["fact_id"]
            label = f"{f['label']} ({f['status']}). {f['detail']}"
            fields = dict(identifier=[dict(system=self.system + "/history", value=key)], subject=self.subject)
            if f["kind"] == "order":
                kind = "MedicationRequest"
                fields.update(status="active", intent="order", requester=self.clinician, authoredOn=self.date,
                              medicationCodeableConcept=snomed(*MEDICINES[f["label"]]),
                              dosageInstruction=[{"text": f["detail"]}])
                title, code, display = "Medications", "721912009", "Medication summary document"
            else:
                kind = "Observation"
                fields.update(status="final", code={"text": f["label"]}, effectiveDateTime=self.date,
                              performer=[self.subject])
                if f["status"] == "unknown":
                    fields["dataAbsentReason"] = concept(TERMINOLOGY + "data-absent-reason", "unknown", "Unknown")
                else:
                    fields["valueString"] = label
                title, code, display = "Other observations", "404684003", "Clinical finding"
            ref = self.add(key, kind, label, fields)
            section = next((s for s in sections if s["title"] == title), None)
            if not section:
                section = dict(title=title, code=snomed(code, display), text=narrative(label), entry=[])
                sections.append(section)
            else:
                section["text"] = narrative(*(r["display"] for r in section["entry"]), label)
            section["entry"].append(ref)
        return sections
