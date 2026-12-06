"""Check the case-scoped FHIR export through the API and dashboard."""
from hashlib import sha256

from streamlit.testing.v1 import AppTest

from emergency_store import canonical, transaction
from tests.test_emergency_cases import CASE, auth, client
from tests.test_patient_concerns import COMPLAINT, released, submit
from tests.test_progressive_federation import federation
from ui import emergency


def test_bundle_preserves_visible_events_and_links_each_projection_to_its_source(client, released):
    assert submit(client, released).is_success
    path = f"/cases/{released}/audit-history"
    history = client.get(path, headers=auth("requester")).json()
    response = client.get(path + "/fhir", headers=auth("requester"))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/fhir+json"
    assert response.headers["cache-control"] == "no-store"
    bundle = response.json()
    assert (bundle["resourceType"], bundle["type"]) == ("Bundle", "collection")
    entries = bundle["entry"]
    assert len(entries) == len({item["fullUrl"] for item in entries}) == 2 * len(history["events"])
    for event, projected, origin in zip(history["events"], entries[::2], entries[1::2]):
        audit, provenance = projected["resource"], origin["resource"]
        assert (audit["resourceType"], provenance["resourceType"]) == ("AuditEvent", "Provenance")
        assert audit["recorded"] == event["timestamp"]
        assert audit["subtype"][0]["code"] == event["event"]
        assert audit["agent"][0]["who"]["identifier"]["value"] == event["actor_id"]
        assert audit["entity"][0]["what"]["identifier"]["value"] == released
        assert projected["fullUrl"] == "urn:uuid:" + audit["id"]
        assert provenance["target"] == [{"reference": projected["fullUrl"]}]
        assert provenance["recorded"] == bundle["timestamp"]
        assert provenance["entity"][0]["what"]["identifier"]["value"] == event["digest"]
    for private in (COMPLAINT["message"], "patient_notification_", "patient_concern_", "allergies",
                    CASE["identifier"], CASE["birth_date"], CASE["reason"], '"details"'):
        assert private not in response.text
    receipt = client.get(path, headers=auth("requester")).json()["events"][-1]
    assert (receipt["event"], receipt["actor_id"]) == ("audit_export_prepared", "SYN-CLINICIAN-1")
    assert receipt["details"] == {"visible_event_count": len(history["events"]),
                                  "bundle_digest": sha256(canonical(bundle).encode()).hexdigest()}
    other = client.get(path + "/fhir", headers=auth("approver")).json()["entry"]
    assert [item["fullUrl"] for item in entries[::2]] == [item["fullUrl"] for item in other[:-2:2]]
    assert other[-2]["resource"]["subtype"][0]["code"] == "audit_export_prepared"
    assert client.get(path + "/fhir").status_code == 401
    for token in ("reviewer", "patient"):
        assert client.get(path + "/fhir", headers=auth(token)).status_code == 403
    assert client.get(path + "/fhir", headers=auth("outside")).status_code == 404


def test_damaged_private_receipt_blocks_entire_clinician_export(client, released):
    with transaction(write=True) as db:
        db.execute("DROP TRIGGER audit_no_update")
        updated = db.execute("UPDATE audit SET digest='broken' WHERE case_id=? "
                             "AND json_extract(body, '$.event')='patient_notification_released'", (released,))
        assert updated.rowcount == 1
    response = client.get(f"/cases/{released}/audit-history/fhir", headers=auth("requester"))
    assert response.status_code == 503 and "entry" not in response.json()


def test_export_requires_a_durable_receipt(client, released):
    with transaction(write=True) as db:
        db.execute("CREATE TRIGGER reject_export BEFORE INSERT ON audit "
                   "WHEN json_extract(NEW.body, '$.event')='audit_export_prepared' "
                   "BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END")
    response = client.get(f"/cases/{released}/audit-history/fhir", headers=auth("requester"))
    assert response.status_code == 503 and "entry" not in response.json()


def test_dashboard_prepares_download_for_selected_case(client, released, monkeypatch):
    def local_api(api, method, path, credential, *, payload=None):
        response = client.request(method, path, headers=auth(credential), json=payload)
        return response.is_success, response.json() if response.is_success else response.json()["detail"]

    monkeypatch.setattr(emergency, "call", local_api)
    script = "from ui.emergency import review_case\nreview_case('http://testserver', 'requester', 'requester')"
    app = AppTest.from_string(script).run()
    app.text_input(key="emergency_requester_case_id").input(released).run()
    app.button(key="emergency_requester_fhir_export").click().run()
    assert not app.exception and not app.error
    assert [button.label for button in app.get("download_button")] == ["Download FHIR audit JSON"]
