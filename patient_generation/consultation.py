"""Build ABDM outpatient consultations, including the original HIP-1 and HIP-2 examples."""
from uuid import UUID, uuid5
from xml.sax.saxutils import escape

NAMESPACE = UUID("6f1c0a52-0000-4000-8000-5ec0d0000001")
PROFILE = "https://nrces.in/ndhm/fhir/r4/StructureDefinition/"
TERMINOLOGY = "http://terminology.hl7.org/CodeSystem/"


def coding(system, code, display):
    return {"system": system, "code": code, "display": display}


def snomed(code, display):
    return {"coding": [coding("http://snomed.info/sct", code, display)]}


def identifier(code, label, system, value, *, type_system=TERMINOLOGY + "v2-0203"):
    return {
        "type": {"coding": [coding(type_system, code, label)]},
        "system": system,
        "value": value,
    }


def medication_label(display):
    return display.split(" (")[0].split(" hydrochloride")[0]


def indexed_key(base, index):
    return base if index == 0 else f"{base}{index + 1}"


class Consultation:
    def __init__(self, record, patient, hospital, *, prefix=None):
        self.record = record
        self.patient = patient
        self.hospital = hospital
        self.patient_name = record.get("name", patient["name"])
        self.date = record["date"]
        self.timestamp = self.date + "T10:30:00+05:30"
        self.prefix = prefix or f"P{record['patient_number']}-HIP{record['provider_number']}"
        self.entries = []

    def uid(self, key):
        return str(uuid5(NAMESPACE, f"{self.prefix}-{key}"))

    def reference(self, key, display):
        return {"reference": "urn:uuid:" + self.uid(key), "display": display}

    def add(self, key, kind, label, fields):
        resource = {
            "resourceType": kind,
            "id": self.uid(key),
            "meta": {"profile": [PROFILE + kind]},
            **fields,
            "text": {
                "status": "generated",
                "div": f'<div xmlns="http://www.w3.org/1999/xhtml" lang="en-IN" xml:lang="en-IN">SYNTHETIC {kind}: {escape(label)}</div>',
            },
        }
        self.entries.append({"fullUrl": "urn:uuid:" + resource["id"], "resource": resource})
        return self.reference(key, label)

    def add_visit(self):
        p, hip = self.record["patient_number"], self.record["provider_number"]
        self.clinician = self.add("prac", "Practitioner", self.hospital["clinician_name"], {
            "identifier": [identifier("MD", "Medical License number", "https://doctor.ndhm.gov.in", self.hospital["clinician_id"])],
            "name": [{"text": self.hospital["clinician_name"]}],
        })
        self.facility = self.add("org", "Organization", self.hospital["facility_name"], {
            "identifier": [identifier("PRN", "Provider number", "https://facility.ndhm.gov.in", self.hospital["facility_id"])],
            "name": self.hospital["facility_name"],
            "telecom": [{"system": "phone", "value": f"+91 000 0000 000{hip}", "use": "work"}],
        })
        self.subject = self.add("pat", "Patient", self.patient_name, {
            "identifier": [identifier("MR", "Medical record number", "https://healthid.ndhm.gov.in", f"00-0000-0000-000{p}")],
            "name": [{"text": self.patient_name}],
            "telecom": [{"system": "phone", "value": f"+91900000000{p}", "use": "home"}],
            "gender": self.patient["gender"], "birthDate": self.patient["birth_date"],
        })
        self.add("enc", "Encounter", "Ambulatory visit " + self.date, {
            "identifier": [{"system": "https://ndhm.in", "value": f"HIP{hip}-ENC-{p:04d}"}],
            "status": "finished", "class": coding(TERMINOLOGY + "v3-ActCode", "AMB", "ambulatory"),
            "subject": self.subject, "period": {"start": self.date + "T10:00:00+05:30", "end": self.timestamp},
        })

    def allergies(self):
        references = []
        category = {"91936005": "medication", "764146007": "medication", "300916003": "environment", "91935009": "food"}
        for index, item in enumerate(self.record["allergies"]):
            status = item["verification"]
            fields = {
                "clinicalStatus": {"coding": [coding(TERMINOLOGY + "allergyintolerance-clinical", "active", "Active")]},
                "verificationStatus": {"coding": [coding(TERMINOLOGY + "allergyintolerance-verification", status, status.capitalize())]},
            }
            if item["criticality"]:
                fields.update(type="allergy", category=[category[item["code"]]], criticality=item["criticality"])
            fields.update(code={**snomed(item["code"], item["display"]), "text": item["text"]},
                          patient=self.subject, recordedDate=self.date + "T10:15:00+05:30", recorder=self.clinician)
            if item["reaction"]:
                fields["reaction"] = [{"manifestation": [snomed(*item["reaction"])], "severity": "moderate"}]
            if item["note"]:
                fields["note"] = [{"text": item["note"]}]
            key = indexed_key("allergy", index)
            self.add(key, "AllergyIntolerance", item["text"], fields)
            references.append(self.reference(key, item["display"]))
        return references

    def condition(self, key, code, display, onset=None):
        fields = {
            "clinicalStatus": {"coding": [coding(TERMINOLOGY + "condition-clinical", "active", "Active")]},
            "code": {**snomed(code, display), "text": display}, "subject": self.subject,
        }
        if onset:
            fields["onsetDateTime"] = onset
        return self.add(key, "Condition", display, fields)

    def medications(self, history):
        references = []
        for index, (code, display, start) in enumerate(self.record["medication_statements"]):
            key = indexed_key("medstmt", index)
            self.add(key, "MedicationStatement", display, {
                "status": "active", "medicationCodeableConcept": snomed(code, display), "subject": self.subject,
                "effectivePeriod": {"start": start}, "dateAsserted": self.timestamp,
            })
            references.append(self.reference(key, medication_label(display) + " (current)"))
        for index, item in enumerate(self.record["prescriptions"]):
            key = indexed_key("medreq", index)
            fields = {
                "status": "active", "intent": "order", "medicationCodeableConcept": snomed(item["code"], item["display"]),
                "subject": self.subject, "authoredOn": self.date, "requester": self.clinician,
            }
            if item.get("history_index") is not None:
                fields["reasonReference"] = [history[item["history_index"]]]
            fields["dosageInstruction"] = [{"text": item["text"], "route": snomed("26643006", "Oral route")}]
            self.add(key, "MedicationRequest", item["display"], fields)
            references.append(self.reference(key, f"{medication_label(item['display'])} ({item.get('label', 'ordered')})"))
        return references

    def sections(self):
        allergies = self.allergies()
        complaints = [self.condition(f"cond_cc{i + 1}", *row) for i, row in enumerate(self.record["chief_complaints"])]
        history = [self.condition(indexed_key("cond_hx", i), *row) for i, row in enumerate(self.record["medical_history"])]
        sections = [
            ("Chief complaints", "422843007", "Chief complaint section", complaints),
            ("Allergies", "722446000", "Allergy record", allergies),
            ("Medical History", "371529009", "History and physical report", history),
            ("Medications", "721912009", "Medication summary document", self.medications(history)),
        ]
        return [{"title": title, "code": snomed(code, display), "entry": refs}
                for title, code, display, refs in sections if refs]

    def build(self):
        self.entries = []
        self.add_visit()
        sections = self.sections()
        meta = {"versionId": "1", "lastUpdated": self.timestamp}
        self.add("comp", "Composition", "Consultation Report", {
            "meta": {**meta, "profile": [PROFILE + "OPConsultRecord"]}, "language": "en-IN",
            "identifier": {"system": "https://ndhm.in/phr", "value": self.uid("comp-identifier")},
            "status": "final",
            "type": {**snomed("371530004", "Clinical consultation report"), "text": "Clinical Consultation report"},
            "subject": self.subject, "encounter": self.reference("enc", "Encounter"), "date": self.timestamp,
            "author": [self.clinician], "title": "Consultation Report", "custodian": self.facility,
            "section": sections,
        })
        self.entries.insert(0, self.entries.pop())
        return {
            "resourceType": "Bundle", "id": f"SYN-{self.prefix}-OPConsultRecord-01",
            "meta": {**meta, "profile": [PROFILE + "DocumentBundle"], "security": [
                coding(TERMINOLOGY + "v3-Confidentiality", "V", "very restricted"),
                coding(TERMINOLOGY + "v3-ActReason", "HTEST", "test health data"),
            ]},
            "identifier": {"system": "http://hip.in", "value": self.uid("bundle")},
            "type": "document", "timestamp": self.timestamp, "entry": self.entries,
        }
