import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.mark.parametrize(("identifier", "birth_date", "candidates"), [
    ("00-0000-0000-0005", None, [{"patient_key": "P5", "birth_date_corroborated": False}]),
    ("00000000000005", "1988-01-15", [{"patient_key": "P5", "birth_date_corroborated": True}]),
    ("00-0000-0000-0005", "1988-01-16", []),
    ("00-0000-0000-0099", None, []),
    ("P5", None, []),
])
def test_synthetic_identity_lookup(identifier, birth_date, candidates, monkeypatch):
    monkeypatch.setenv("ECHIAS_CLINICIAN_1_TOKEN", "test-clinician-1")
    with TestClient(app, headers={"Authorization": "Bearer test-clinician-1"}) as client:
        response = client.post("/identity/candidates", json={"identifier": identifier, "birth_date": birth_date})
    assert response.status_code == 200
    assert response.json() == {"status": "candidate_found" if candidates else "no_match", "candidates": candidates}
