"""ECHIAS HIP-1 local prototype with demo-only latency/outage simulation."""
import json, threading, time
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
HIP_ID = "HIP-1"
app = FastAPI(title=f"ECHIAS {HIP_ID} Prototype", version="0.2.0",
              description="Synthetic FHIR Bundle API with localhost demo latency/outage controls.")
_lock = threading.Lock()
_sim = {"latency_ms": 0, "outage_enabled": False}

class SimulationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        control = request.url.path in ("/", "/health", "/simulation") or request.url.path.startswith("/simulation/")
        with _lock:
            delay, outage = _sim["latency_ms"], _sim["outage_enabled"]
        if not control and delay:
            time.sleep(delay / 1000)
        if not control and outage:
            return JSONResponse(status_code=503, content={
                "hip_id": HIP_ID, "error": "simulated_hip_unavailable",
                "message": "Demo-only simulated outage; source data was not changed."
            })
        return await call_next(request)

app.add_middleware(SimulationMiddleware)

def resource(bundle: dict[str, Any], kind: str):
    for entry in bundle.get("entry", []):
        r = entry.get("resource", {})
        if r.get("resourceType") == kind:
            return r
    return None

def patient_name(p):
    names = p.get("name", [])
    if not names: return "Unknown patient"
    n = names[0]
    return n.get("text") or " ".join(x for x in [" ".join(n.get("given", [])), n.get("family", "")] if x) or "Unknown patient"

def identifier(p):
    return next((i.get("value") for i in p.get("identifier", []) if i.get("value")), None)

def load_data():
    files = sorted(DATA_DIR.glob("Bundle-SYN-P*-HIP1-OPConsultRecord-*.json"))
    if len(files) != 4:
        raise RuntimeError(f"Expected 4 HIP-1 JSON Bundles in {DATA_DIR}, found {len(files)}")
    result = []
    for path in files:
        try:
            with path.open(encoding="utf-8-sig") as f: bundle = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            raise RuntimeError(f"Cannot parse {path.name}: {e}") from e
        if bundle.get("resourceType") != "Bundle": raise RuntimeError(f"{path.name} is not a FHIR Bundle")
        p = resource(bundle, "Patient")
        if not p: raise RuntimeError(f"{path.name} has no Patient resource")
        result.append({"filename": path.name, "bundle": bundle, "patient": p})
    return result

try:
    BUNDLES, DATA_ERROR = load_data(), None
except Exception as e:
    BUNDLES, DATA_ERROR = [], str(e)

def require_data():
    if DATA_ERROR: raise HTTPException(500, detail=f"HIP-1 data loading failed: {DATA_ERROR}")

def summary(x):
    p=x["patient"]
    return {"hip_id": HIP_ID, "patient_id": p.get("id"), "patient_key": x["filename"].split("-")[2],
            "name": patient_name(p), "identifier": identifier(p), "source_file": x["filename"],
            "bundle_type": x["bundle"].get("type"), "resource_count": len(x["bundle"].get("entry", []))}

@app.get("/")
def root():
    return {"service": f"ECHIAS {HIP_ID} Prototype", "hip_id": HIP_ID,
            "status": "ok" if not DATA_ERROR else "data_error", "docs": "/docs", "health": "/health"}

@app.get("/health")
def health():
    with _lock: sim=dict(_sim)
    return {"hip_id": HIP_ID, "status": "healthy" if not DATA_ERROR else "unhealthy",
            "loaded_patient_bundles": len(BUNDLES), "expected_patient_bundles": 4,
            "data_error": DATA_ERROR, "simulation": sim, "prototype": True}

@app.get("/simulation")
def simulation_status():
    with _lock: return {"hip_id": HIP_ID, **_sim, "note": "Settings reset on restart."}

@app.post("/simulation/latency/{milliseconds}")
def set_latency(milliseconds: int):
    if not 0 <= milliseconds <= 10000:
        raise HTTPException(400, detail="Latency must be 0..10000 milliseconds.")
    with _lock: _sim["latency_ms"] = milliseconds
    return {"hip_id": HIP_ID, "latency_ms": milliseconds, "message": "Delay applies to data endpoints."}

@app.post("/simulation/outage/{enabled}")
def set_outage(enabled: bool):
    with _lock: _sim["outage_enabled"] = enabled
    return {"hip_id": HIP_ID, "outage_enabled": enabled,
            "message": "Simulated outage enabled." if enabled else "Simulated outage disabled; service restored."}

@app.get("/patients")
def patients():
    require_data()
    return {"hip_id": HIP_ID, "count": len(BUNDLES), "patients": [summary(x) for x in BUNDLES]}

def find_patient(key):
    require_data()
    key=key.strip().upper()
    for x in BUNDLES:
        s=summary(x)
        if key in (s["patient_key"], s["patient_id"], s["identifier"]): return x
    raise HTTPException(404, detail=f"Patient record not found in HIP-1.")

@app.get("/patients/{patient_key}")
def patient(patient_key: str):
    x=find_patient(patient_key)
    return {"hip_id": HIP_ID, "patient": x["patient"], "source_file": x["filename"]}

@app.get("/patients/{patient_key}/records")
def records(patient_key: str):
    return JSONResponse(content=find_patient(patient_key)["bundle"])

@app.get("/documents")
def documents():
    require_data()
    return {"hip_id": HIP_ID, "count": len(BUNDLES), "documents": [
        {"source_file": x["filename"], "bundle_id": x["bundle"].get("id"),
          "bundle_type": x["bundle"].get("type"), "resource_count": len(x["bundle"].get("entry", [])),
          "patient": patient_name(x["patient"]), "patient_identifier": identifier(x["patient"])}
        for x in BUNDLES]}
