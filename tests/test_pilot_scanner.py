"""Synthetic matching with sparse registry sample numbers and a separate demo gallery."""
import csv
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from database import pilot
from government.registry.cohort import ROOT
from research import scanner


@pytest.fixture
def registry(monkeypatch):
    db = Mock()
    monkeypatch.setattr(scanner, "connect", lambda name: nullcontext(db))
    return db


@pytest.fixture(scope="module")
def enrolled():
    with (ROOT / "pilot/patients.csv").open(encoding="utf-8", newline="") as stream:
        return [(int(p["scan_index"]), p["patient_id"], side, True)
                for p in csv.DictReader(stream) for side in scanner.FINGERS]


def test_scans_use_the_registered_local_identity(enrolled, registry):
    rows = pilot.load().registry
    numbers = {row[1]: row[0] for table, row in rows if table == "scan_indices"}
    registry.execute.return_value = [
        (numbers[row[0]], *row) for table, row in rows if table == "biometrics"
    ]
    assert len(enrolled) == 20
    for i, patient, side, _ in enrolled:
        assert scanner.vector_match(i, side, "normal") == scanner.Capture("matched", patient, side)
    assert scanner.vector_match(1, "left_index", "normal") == scanner.Capture("no_reference")
    assert scanner.vector_match(114, "left_index", "damaged") == scanner.Capture("capture_failed")
    assert scanner.vector_match(154, "left_index", "unknown") == scanner.Capture("no_match")


def test_png_identity_and_rejection(enrolled, registry):
    registry.execute.return_value = enrolled
    for i, patient, side, pilot in enrolled:
        payload = scanner.png(i, scanner.FINGERS.index(side), pilot)
        result = scanner.image_match(payload)
        if (i, side) == (124, "right_index"):
            # The independent impression naturally exceeds the match threshold.
            assert result == scanner.Capture("no_match")
        else:
            assert result == scanner.Capture("matched", patient, side)


def test_png_cache_follows_the_registry(enrolled, registry):
    pilot = scanner.png(114, 0, True)
    legacy = scanner.png(114, 0, False)
    registry.execute.return_value = [(114, "ABHA000114", s, False) for s in scanner.FINGERS]
    assert scanner.image_match(legacy).patient == "ABHA000114"
    with pytest.raises(HTTPException) as exc:
        scanner.image_match(pilot)
    assert exc.value.status_code == 422
    registry.execute.return_value = enrolled
    assert scanner.image_match(pilot).patient == "ABHA900114"
    with pytest.raises(HTTPException) as exc:
        scanner.image_match(legacy)
    assert exc.value.status_code == 422
