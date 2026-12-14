"""FastAPI application shared by independent HIP processes."""
import asyncio
import json
import os
from pathlib import Path
from secrets import compare_digest
from threading import Lock
from time import time

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from clinical.evidence import objects, source_evidence
from emergency_tokens import verify_provider_token

from .config import HIP_NUMBERS, ROOT, data_directory, dataset_root, document_ids


provider_bearer = HTTPBearer(auto_error=False)


def require_raw_demo():
    if os.getenv("ECHIAS_ENABLE_RAW_DEMO") != "1":
        raise HTTPException(404, detail="Raw synthetic Bundle demo is disabled")


def load_bundles(directory, documents):
    records = []
    invalid_documents = set()
    for document_id in documents:
        path = directory / f"Bundle-{document_id}.json"
        try:
            bundle = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError):
            invalid_documents.add(document_id)
            continue
        if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle" or bundle.get("id") != document_id:
            invalid_documents.add(document_id)
            continue
        resources = [entry["resource"] for entry in objects(bundle.get("entry")) if isinstance(entry.get("resource"), dict)]
        patient = next((r for r in resources if r.get("resourceType") == "Patient"), {})
        records.append((path.name, bundle, patient))
    return records, invalid_documents


def patient_summary(hip_id, filename, bundle, patient):
    names = patient.get("name") or [{}]
    first = names[0]
    name = first.get("text") or " ".join([*first.get("given", []), first.get("family", "")]).strip()
    identifier = next((item["value"] for item in patient.get("identifier", []) if item.get("value")), None)
    return {
        "hip_id": hip_id, "patient_id": patient.get("id"), "patient_key": filename.split("-")[2],
        "name": name or "Unknown patient", "identifier": identifier, "source_file": filename,
        "bundle_type": bundle.get("type"), "resource_count": len(bundle.get("entry", [])),
    }


def create_app(number: int, directory: Path | None = None) -> FastAPI:
    if type(number) is not int or number not in HIP_NUMBERS:
        raise ValueError("Provider number is outside the configured topology")
    hip_id = f"HIP-{number}"
    app = FastAPI(title=f"ECHIAS {hip_id} Prototype", version="0.2.0",
                  description="Synthetic FHIR Bundle API with localhost demo latency/outage controls.")
    root = dataset_root()
    directory = directory if directory is not None else data_directory(number, root)
    simulation_auth_required = root != ROOT
    expected_count = None
    try:
        documents = document_ids(number, directory)
        expected_count = len(documents)
        records, invalid_documents = load_bundles(directory, documents)
        data_error = None
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        records, invalid_documents, data_error = [], set(), str(exc)

    local_documents = {bundle["id"]: (filename, bundle) for filename, bundle, _ in records}
    used_grants: dict[str, int] = {}
    simulation = {"latency_ms": 0, "outage_enabled": False}
    lock = Lock()

    @app.middleware("http")
    async def simulate(request: Request, call_next):
        path = request.url.path
        if path not in ("/", "/health", "/simulation") and not path.startswith("/simulation/"):
            with lock:
                delay, outage = simulation["latency_ms"], simulation["outage_enabled"]
            if delay:
                await asyncio.sleep(delay / 1000)
            if outage:
                return JSONResponse(status_code=503, content={
                    "hip_id": hip_id, "error": "simulated_hip_unavailable",
                    "message": "Demo-only simulated outage; source data was not changed.",
                })
        return await call_next(request)

    def require_data():
        if data_error:
            raise HTTPException(500, detail=f"{hip_id} data loading failed: {data_error}")

    def require_test_admin(credentials: HTTPAuthorizationCredentials | None = Depends(provider_bearer)):
        if not simulation_auth_required:
            return
        token = os.getenv("ECHIAS_TEST_ADMIN_TOKEN", "").encode("utf-8")
        supplied = credentials.credentials.encode("utf-8") if credentials else b""
        if not token or not compare_digest(token, supplied):
            raise HTTPException(401, detail="Valid test-admin credentials required",
                                headers={"WWW-Authenticate": "Bearer"})

    def find_patient(key):
        require_data()
        key = key.strip().casefold()
        for record in records:
            summary = patient_summary(hip_id, *record)
            aliases = (summary["patient_key"], summary["patient_id"], summary["identifier"])
            if any(isinstance(alias, str) and key == alias.casefold() for alias in aliases):
                return record
        raise HTTPException(404, detail=f"Patient record not found in {hip_id}.")

    @app.get("/")
    def root():
        return {"service": f"ECHIAS {hip_id} Prototype", "hip_id": hip_id,
                "status": "data_error" if data_error else "ok", "docs": "/docs", "health": "/health"}

    @app.get("/health")
    def health():
        with lock:
            settings = simulation.copy()
        return {"hip_id": hip_id, "status": "unhealthy" if data_error else "healthy",
                "loaded_patient_bundles": len(records), "expected_patient_bundles": expected_count,
                "invalid_document_count": len(invalid_documents), "data_error": data_error,
                "simulation": settings, "prototype": True}

    @app.get("/simulation", dependencies=[Depends(require_test_admin)])
    def simulation_status():
        with lock:
            return {"hip_id": hip_id, **simulation, "note": "Settings reset on restart."}

    @app.post("/simulation/latency/{milliseconds}", dependencies=[Depends(require_test_admin)])
    def set_latency(milliseconds: int):
        if not 0 <= milliseconds <= 10000:
            raise HTTPException(400, detail="Latency must be 0..10000 milliseconds.")
        with lock:
            simulation["latency_ms"] = milliseconds
        return {"hip_id": hip_id, "latency_ms": milliseconds, "message": "Delay applies to data endpoints."}

    @app.post("/simulation/outage/{enabled}", dependencies=[Depends(require_test_admin)])
    def set_outage(enabled: bool):
        with lock:
            simulation["outage_enabled"] = enabled
        message = "Simulated outage enabled." if enabled else "Simulated outage disabled; service restored."
        return {"hip_id": hip_id, "outage_enabled": enabled, "message": message}

    @app.get("/patients", dependencies=[Depends(require_raw_demo)])
    def patients():
        require_data()
        return {"hip_id": hip_id, "count": len(records),
                "patients": [patient_summary(hip_id, *record) for record in records]}

    @app.get("/patients/{patient_key}", dependencies=[Depends(require_raw_demo)])
    def patient(patient_key: str):
        filename, _, resource = find_patient(patient_key)
        return {"hip_id": hip_id, "patient": resource, "source_file": filename}

    @app.get("/patients/{patient_key}/records", dependencies=[Depends(require_raw_demo)])
    def patient_records(patient_key: str):
        _, bundle, _ = find_patient(patient_key)
        return JSONResponse(content=bundle)

    @app.get("/documents", dependencies=[Depends(require_raw_demo)])
    def documents():
        require_data()
        items = []
        for filename, bundle, patient in records:
            summary = patient_summary(hip_id, filename, bundle, patient)
            items.append({
                "source_file": filename, "bundle_id": bundle.get("id"), "bundle_type": summary["bundle_type"],
                "resource_count": summary["resource_count"], "patient": summary["name"],
                "patient_identifier": summary["identifier"],
            })
        return {"hip_id": hip_id, "count": len(items), "documents": items}

    @app.get("/emergency-records/{document_id}")
    def emergency_records(
        document_id: str,
        credentials: HTTPAuthorizationCredentials | None = Depends(provider_bearer),
    ):
        if credentials is None:
            raise HTTPException(401, detail="Provider grant required", headers={"WWW-Authenticate": "Bearer"})

        claims = verify_provider_token(credentials.credentials, hip_id)
        if claims["document_id"] != document_id:
            raise HTTPException(403, detail="Provider grant does not authorize this document")
        require_data()
        if document_id in invalid_documents:
            raise HTTPException(422, detail="Provider document failed scoped validation")
        record = local_documents.get(document_id)
        if record is None:
            raise HTTPException(404, detail="Authorized document is unavailable at this provider")
        filename, bundle = record
        if claims["patient_key"] != filename.split("-")[2]:
            raise HTTPException(403, detail="Provider grant does not authorize this patient")

        with lock:
            now = int(time())
            for jti, expiration in list(used_grants.items()):
                if expiration <= now:
                    del used_grants[jti]
            if claims["exp"] <= now:
                raise HTTPException(401, detail="Provider grant expired")
            if claims["jti"] in used_grants:
                raise HTTPException(409, detail="Provider grant has already been used")
            used_grants[claims["jti"]] = claims["exp"]

        try:
            scoped = source_evidence({
                "hip_id": hip_id, "status": "success", "metadata_status": "verified",
                "source_file": filename, "records": bundle,
            }, claims["scope"], patient_key=claims["patient_key"])
        except ValueError as exc:
            raise HTTPException(422, detail="Provider document failed scoped validation") from exc
        return JSONResponse(content=scoped, headers={"Cache-Control": "no-store"})

    return app
