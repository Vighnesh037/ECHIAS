"""Authenticated research workflow for generated fingerprint-like features."""
import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from hashlib import sha256
from math import ceil
from random import Random
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, model_validator

from clinician_auth import Clinician, require_clinician
from fingerprints.handoff import issue_handoff
from fingerprints.matching import FEATURE_COUNT, Match, Matcher, Probe, distance
from patients.registry import load_patients
from providers.config import dataset_root
from risk.discovery import record_search

CAPTURE_SECONDS = 90
MAX_CAPTURES = 256
RATE_WINDOW_SECONDS = 60
RATE_LIMIT = 20
MAX_TRACKED_OPERATORS = 512
MAX_CANDIDATES = 3
MAX_REQUEST_BYTES = 4096

class ResearchRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def sanitized(request):
            received = 0

            async def bounded_receive():
                nonlocal received
                message = await request.receive()
                received += len(message.get("body", b""))
                if received > MAX_REQUEST_BYTES:
                    raise HTTPException(413, detail="Synthetic fingerprint request is too large")
                return message

            try:
                return await handle(Request(request.scope, receive=bounded_receive))
            except RequestValidationError as exc:
                raise HTTPException(422, detail="Invalid synthetic fingerprint fixture request") from exc

        return sanitized


router = APIRouter(prefix="/identity/fingerprint", tags=["synthetic fingerprint research"],
                   route_class=ResearchRoute)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


PatientKey = Annotated[str, Field(pattern=r"^P[1-9][0-9]{0,3}$")]
CaptureKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{32}$")]
Scenario = Literal["enrolled", "unknown", "ambiguous", "low_quality", "tamper", "missing"]


class CaptureRequest(Input):
    scenario: Scenario
    patient_key: PatientKey | None = None

    @model_validator(mode="after")
    def validate_fixture(self):
        if (self.scenario == "enrolled") != (self.patient_key is not None):
            raise ValueError("An enrolled fixture requires a patient key")
        return self


class SearchRequest(Input):
    capture_id: CaptureKey


class VerificationRequest(SearchRequest):
    patient_key: PatientKey
    birth_date: date | None = None
    purpose: Literal["emergency_care"] | None = None


@dataclass(frozen=True)
class Capture:
    owner: tuple[str, str]
    dataset: tuple[str, str]
    probe: Probe | None
    expires_at: float
    wall_deadline: float


class CaptureStore:
    def __init__(self):
        self._captures: dict[str, Capture] = {}
        self._limits: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = Lock()

    def allow(self, owner):
        now = monotonic()
        with self._lock:
            self._limits = {key: value for key, value in self._limits.items() if value[0] > now}
            if owner not in self._limits and len(self._limits) >= MAX_TRACKED_OPERATORS:
                raise HTTPException(429, detail="Fingerprint research is temporarily at capacity")
            reset, attempts = self._limits.get(owner, (now + RATE_WINDOW_SECONDS, 0))
            if attempts >= RATE_LIMIT:
                raise HTTPException(429, detail="Fingerprint research rate limit reached",
                                    headers={"Retry-After": str(ceil(reset - now))})
            self._limits[owner] = (reset, attempts + 1)

    def create(self, owner, dataset, probe):
        now = monotonic()
        with self._lock:
            self._captures = {key: value for key, value in self._captures.items() if value.expires_at > now}
            if len(self._captures) >= MAX_CAPTURES:
                raise HTTPException(503, detail="Synthetic capture storage is temporarily at capacity")
            capture_id = token_urlsafe(24)
            self._captures[capture_id] = Capture(owner, dataset, probe, now + CAPTURE_SECONDS, time() + CAPTURE_SECONDS)
            return capture_id

    def load(self, capture_id, owner, dataset):
        with self._lock:
            capture = self._captures.get(capture_id)
            if capture and capture.expires_at <= monotonic():
                del self._captures[capture_id]
                capture = None
            if not capture or capture.owner != owner or capture.dataset != dataset:
                raise HTTPException(404, detail="Synthetic capture not found or expired")
            return capture


capture_store = CaptureStore()


def require_operator(clinician: Clinician = Depends(require_clinician)):
    if clinician.can_approve:
        raise HTTPException(403, detail="A requesting clinician is required for fingerprint research")
    owner = (clinician.facility_id, clinician.clinician_id)
    capture_store.allow(owner)
    return owner


def registry_context():
    patients = load_patients()
    registry = {f"P{number}": patient["birth_date"] for number, patient in patients.items()}
    encoded = json.dumps(registry, sort_keys=True).encode("utf-8")
    dataset = (str(dataset_root()), sha256(encoded).hexdigest())
    keys = tuple(sorted(registry, key=lambda key: int(key[1:])))
    return dataset, registry, synthetic_matcher(dataset[1], keys)


@lru_cache(maxsize=2)
def synthetic_matcher(revision, keys):
    random = Random(revision)
    first = tuple(random.uniform(0.18, 0.24) for _ in range(FEATURE_COUNT))
    second = tuple(value + 0.14 for value in first)
    midpoint = tuple((a + b) / 2 for a, b in zip(first, second, strict=True))
    gallery = dict(zip(keys[:2], (first, second)))
    for key in keys[2:]:
        vector = tuple(random.uniform(0.18, 0.82) for _ in range(FEATURE_COUNT))
        if distance(vector, midpoint) < 0.16:
            vector = tuple(0.65 + 0.30 * value for value in vector)
        gallery[key] = vector
    return Matcher(gallery)


def synthetic_probe(request, gallery):
    if request.scenario == "missing":
        return None
    if request.scenario == "unknown":
        return Probe((0.0,) * FEATURE_COUNT)
    if request.scenario == "enrolled":
        vector = gallery.get(request.patient_key)
        if vector is None:
            raise HTTPException(404, detail="Synthetic enrollment not found")
        return Probe(tuple(value + (0.01 if index % 2 else -0.01) for index, value in enumerate(vector)))

    vectors = iter(gallery.values())
    first = next(vectors)
    if request.scenario == "low_quality":
        return Probe(first, quality=0.2)
    if request.scenario == "tamper":
        return Probe(first, integrity_ok=False)
    second = next(vectors, None)
    if second is None:
        raise HTTPException(409, detail="This fixture requires at least two synthetic enrollments")
    return Probe(tuple((a + b) / 2 for a, b in zip(first, second, strict=True)))


def candidate_result(match):
    return {
        "status": match.status,
        "candidates": [{"patient_key": key} for key in match.candidates[:MAX_CANDIDATES]],
    }


@router.post("/captures", status_code=201)
def create_capture(request: CaptureRequest, response: Response, owner=Depends(require_operator)):
    dataset, _, matcher = registry_context()
    probe = synthetic_probe(request, matcher.gallery)
    capture_id = capture_store.create(owner, dataset, probe)
    response.headers["Cache-Control"] = "no-store"
    return {"capture_id": capture_id, "expires_in": CAPTURE_SECONDS}


@router.post("/candidates")
def search_candidates(request: SearchRequest, response: Response, owner=Depends(require_operator)):
    dataset, _, matcher = registry_context()
    probe = capture_store.load(request.capture_id, owner, dataset).probe
    match = Match("capture_failed") if probe is None else matcher.search(probe)
    record_search(*owner, request.capture_id)
    response.headers["Cache-Control"] = "no-store"
    return candidate_result(match)


@router.post("/verify")
def verify_candidate(request: VerificationRequest, response: Response, owner=Depends(require_operator)):
    dataset, registry, matcher = registry_context()
    capture = capture_store.load(request.capture_id, owner, dataset)
    probe = capture.probe
    search = Match("capture_failed") if probe is None else matcher.search(probe)
    record_search(*owner, request.capture_id)
    corroborated = False
    match = search
    if search.status == "candidate_found":
        match = matcher.verify(probe, request.patient_key)
        if match.status == "candidate_supported" and search.candidates != (request.patient_key,):
            match = Match("no_match")
        if match.status == "candidate_supported" and request.birth_date is not None:
            corroborated = request.birth_date.isoformat() == registry[request.patient_key]
            if not corroborated:
                match = Match("demographic_mismatch")
    response.headers["Cache-Control"] = "no-store"
    result = {**candidate_result(match), "birth_date_corroborated": corroborated}
    if corroborated and request.purpose == "emergency_care":
        deadline = min(capture.wall_deadline, time() + (capture.expires_at - monotonic()))
        result["case_handoff"] = issue_handoff(request.capture_id, owner, dataset, request.patient_key, deadline)
    return result
