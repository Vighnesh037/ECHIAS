"""FastAPI application shared by the four independent HIP processes."""
import asyncio
import json
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .config import data_directory, document_ids


def load_bundles(directory, documents):
    records = []
    for document_id in documents:
        path = directory / f"Bundle-{document_id}.json"
        try:
            bundle = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"Cannot parse {path.name}: {exc}") from exc
        if bundle.get("resourceType") != "Bundle":
            raise ValueError(f"{path.name} is not a FHIR Bundle")
        if bundle.get("id") != document_id:
            raise ValueError(f"{path.name}: Bundle ID does not match inventory")
        resources = (entry.get("resource", {}) for entry in bundle.get("entry", []))
        patient = next((r for r in resources if r.get("resourceType") == "Patient"), None)
        if not patient:
            raise ValueError(f"{path.name} has no Patient resource")
        records.append((path.name, bundle, patient))
    return records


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
    hip_id = f"HIP-{number}"
    app = FastAPI(title=f"ECHIAS {hip_id} Prototype", version="0.2.0",
                  description="Synthetic FHIR Bundle API with localhost demo latency/outage controls.")
    directory = directory if directory is not None else data_directory(number)
    expected_count = None
    try:
        documents = document_ids(number, directory)
        expected_count = len(documents)
        records = load_bundles(directory, documents)
        data_error = None
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        records, data_error = [], str(exc)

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
                "data_error": data_error, "simulation": settings, "prototype": True}

    @app.get("/simulation")
    def simulation_status():
        with lock:
            return {"hip_id": hip_id, **simulation, "note": "Settings reset on restart."}

    @app.post("/simulation/latency/{milliseconds}")
    def set_latency(milliseconds: int):
        if not 0 <= milliseconds <= 10000:
            raise HTTPException(400, detail="Latency must be 0..10000 milliseconds.")
        with lock:
            simulation["latency_ms"] = milliseconds
        return {"hip_id": hip_id, "latency_ms": milliseconds, "message": "Delay applies to data endpoints."}

    @app.post("/simulation/outage/{enabled}")
    def set_outage(enabled: bool):
        with lock:
            simulation["outage_enabled"] = enabled
        message = "Simulated outage enabled." if enabled else "Simulated outage disabled; service restored."
        return {"hip_id": hip_id, "outage_enabled": enabled, "message": message}

    @app.get("/patients")
    def patients():
        require_data()
        return {"hip_id": hip_id, "count": len(records),
                "patients": [patient_summary(hip_id, *record) for record in records]}

    @app.get("/patients/{patient_key}")
    def patient(patient_key: str):
        filename, _, resource = find_patient(patient_key)
        return {"hip_id": hip_id, "patient": resource, "source_file": filename}

    @app.get("/patients/{patient_key}/records")
    def patient_records(patient_key: str):
        _, bundle, _ = find_patient(patient_key)
        return JSONResponse(content=bundle)

    @app.get("/documents")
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

    return app
