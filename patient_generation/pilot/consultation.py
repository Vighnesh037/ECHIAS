"""Use registry identifiers and a distinct encounter for each outpatient visit."""
from xml.sax.saxutils import escape

from patient_generation.consultation import Consultation, TERMINOLOGY, coding, identifier, snomed
from .evidence import concept, history_fact
from .measurements import measurement_groups

ID_TYPES = "https://nrces.in/ndhm/fhir/r4/CodeSystem/ndhm-identifier-type-code"
SECTIONS = {
    "exam": ("Physical examination", "425044008", "Physical exam section"),
    "allergies": ("Allergies", "722446000", "Allergy record"),
    "history": ("Medical history", "371529009", "History and physical report"),
    "medications": ("Medication history", "721912009", "Medication summary document"),
    "findings": ("Other observations", "404684003", "Clinical finding"),
}


def narrative(*lines):
    paragraphs = "".join(f"<p>{escape(line)}</p>" for line in lines)
    return {"status": "generated", "div": (
        '<div xmlns="http://www.w3.org/1999/xhtml" lang="en-IN" xml:lang="en-IN">'
        + paragraphs + "</div>")}


class RegistryConsultation(Consultation):
    def __init__(self, record, patient, hospital, doctor, visit):
        super().__init__(record, patient, hospital, prefix="kit-42-v2-" + visit["context_id"])
        self.doctor = doctor
        self.visit = visit
        self.system = "https://echias.example/" + visit["hip_id"].lower()

    def add_visit(self):
        self.clinician = self.add("prac", "Practitioner", self.doctor["doctor_name"], {
            "identifier": [identifier("HPID", "Healthcare Professional ID (HPID)",
                                      "https://doctor.ndhm.gov.in", self.doctor["hpid"], type_system=ID_TYPES)],
            "name": [{"text": self.doctor["doctor_name"]}],
        })
        self.facility = self.add("org", "Organization", self.hospital["hospital_name"], {
            "identifier": [identifier("PRN", "Provider number", "https://facility.ndhm.gov.in",
                                      self.hospital["facility_id"])],
            "name": self.hospital["hospital_name"],
        })
        self.subject = self.add("pat", "Patient", self.patient_name, {
            "identifier": [
                identifier("ABHA", "Ayushman Bharat Health Account (ABHA) ID",
                           "https://healthid.ndhm.gov.in", self.patient["abha_number"], type_system=ID_TYPES),
                identifier("MR", "Medical record number", self.system + "/patients", self.visit["local_patient_ref"]),
            ],
            "name": [{"text": self.patient_name}],
            "gender": self.patient["gender"], "birthDate": self.patient["birth_date"],
        })
        self.encounter = self.add("enc", "Encounter", "Outpatient visit " + self.date, {
            "identifier": [{"system": self.system + "/encounters", "value": self.visit["context_id"]}],
            "status": "finished", "class": coding(TERMINOLOGY + "v3-ActCode", "AMB", "ambulatory"),
            "subject": self.subject, "participant": [{"individual": self.clinician}],
            "serviceProvider": self.facility, "period": {"start": self.date + "T10:00:00+05:30", "end": self.timestamp},
        })

    def sections(self):
        groups = {key: [] for key in SECTIONS}
        for item, label, fields in measurement_groups(self.record["observations"]):
            key = item["observation_id"]
            fields.update(status="final", subject=self.subject, encounter=self.encounter)
            if "component" not in fields:
                fields["identifier"] = [{"system": self.system + "/measurements", "value": key}]
            if item["source"] == "visit":
                group = "exam"
                fields.update(effectiveDateTime=self.date, performer=[self.clinician])
                if item["name"] in {"Pulse", "Systolic BP", "SpO2", "Temperature", "Respiratory rate", "Weight"}:
                    fields["category"] = [concept(TERMINOLOGY + "observation-category", "vital-signs", "Vital Signs")]
            elif item["source"] in {"external_report", "reviewed_result"}:
                group = "findings"
                label = "Reviewed result. " + label
                fields["note"] = [{"text": f"Reviewed on {self.date}. Collection date and performing site unknown."}]
            else:
                raise ValueError(f"Unknown measurement source for {key}")
            groups[group].append(self.add(key, "Observation", label, fields))
        for item in self.record["history_updates"]:
            key = item["fact_id"]
            group, kind, label, fields = history_fact(item, self.subject)
            fields["identifier"] = [{"system": self.system + "/history", "value": key}]
            groups[group].append(self.add(key, kind, label, fields))
        sections = [{"title": "Reason for review", "code": snomed("422843007", "Chief complaint section"),
                     "text": narrative(self.record["reason"])}]
        for key, (title, code, display) in SECTIONS.items():
            if entries := groups[key]:
                sections.append({"title": title, "code": snomed(code, display), "entry": entries,
                                 "text": narrative(*(ref["display"] for ref in entries))})
        return sections

    def build(self):
        bundle = super().build()
        # The kit uses separate identifiers for the physical resource and the clinical document.
        bundle["id"] = self.visit["context_id"]
        bundle["identifier"] = {"system": self.system + "/documents", "value": self.visit["planned_document_id"]}
        composition = bundle["entry"][0]["resource"]
        composition["identifier"]["system"] = self.system + "/compositions"
        composition["title"] = self.record["title"]
        composition["text"] = narrative(
            "Synthetic outpatient consultation for " + self.patient_name + " on " + self.date,
            f"{self.hospital['hospital_name']} / {self.doctor['doctor_name']} ({self.doctor['specialty_label']})",
            self.record["title"], self.record["reason"], self.record["assessment"], self.record["follow_up_or_disposition"],
        )
        return bundle
