import asyncio
import json
import os
from pathlib import Path
from uuid import UUID
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Response

from clinician_auth import Clinician, require_clinician
from emergency_cases import consume_eot, finish_retrieval, router as emergency_router
from emergency_evidence import source_evidence
from emergency_tokens import public_jwks
from identity import router as identity_router
from providers.config import HIP_SERVICES, ROOT

app = FastAPI(
    title="ECHIAS Integration API",
    description="Prototype federated retrieval from independent synthetic HIPs",
    version="0.3.0",
)

app.include_router(identity_router)
app.include_router(emergency_router)

REQUEST_TIMEOUT = 5.0
CARE_CONTEXT_FILE = ROOT / "care_contexts.json"


def load_care_contexts(path: Path) -> dict[str, dict[str, str]]:
    """Index the generated patient -> HIP -> document links for one lookup."""
    directory = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(directory, dict) or directory.get("schema_version") != 1:
        raise ValueError("Unsupported care-context directory")
    patients = directory.get("patients")
    if not isinstance(patients, dict):
        raise ValueError("Missing patient directory")

    routes = {}
    claimed_documents = set()
    for key, links in patients.items():
        if not key or key != key.strip().upper() or not isinstance(links, list) or not links:
            raise ValueError("Invalid patient directory entry")
        providers = {}
        for link in links:
            if not isinstance(link, dict):
                raise ValueError("Invalid care-context link")
            hip = link.get("hip_id")
            document = link.get("document_id")
            if not isinstance(hip, str) or hip not in HIP_SERVICES or hip in providers:
                raise ValueError("Unknown or repeated provider")
            if not isinstance(document, str) or not document.strip() or (hip, document) in claimed_documents:
                raise ValueError("Missing or repeated document")
            providers[hip] = document
            claimed_documents.add((hip, document))
        routes[key] = providers
    return routes


@app.get("/")
async def home():
    return {
        "service": "ECHIAS Integration API",
        "status": "running",
        "hip_services": HIP_SERVICES,
        "raw_demo_enabled": raw_demo_enabled(),
        "prototype": True,
    }


@app.get("/health")
async def health():
    return {
        "service": "ECHIAS Integration API",
        "status": "healthy",
        "prototype": True,
    }


async def retrieve_from_hip(client, hip_id, base_url, patient_key, document_id):
    patient_key = quote(patient_key, safe="")
    records_url = (
        f"{base_url.rstrip('/')}/patients/{patient_key}/records"
    )

    try:
        response = await client.get(records_url)

        if response.status_code == 404:
            return {
                "hip_id": hip_id,
                "status": "patient_not_found",
                "source_file": None,
                "records": None,
            }

        if response.status_code == 503:
            return {
                "hip_id": hip_id,
                "status": "unavailable",
                "source_file": None,
                "records": None,
            }

        if response.status_code >= 500:
            return {
                "hip_id": hip_id,
                "status": "provider_error",
                "http_status": response.status_code,
                "source_file": None,
                "records": None,
            }

        response.raise_for_status()
        bundle = response.json()

        if (
            not isinstance(bundle, dict)
            or bundle.get("resourceType") != "Bundle"
            or bundle.get("id") != document_id
        ):
            return {
                "hip_id": hip_id,
                "status": "invalid_response",
                "source_file": None,
                "records": None,
            }

        # Obtain source metadata separately.
        # Keep the original FHIR Bundle unchanged.
        source_file = None
        metadata_status = "unavailable"

        metadata_url = (
            f"{base_url.rstrip('/')}/patients/{patient_key}"
        )

        try:
            metadata_response = await client.get(metadata_url)

            if metadata_response.status_code == 200:
                metadata = metadata_response.json()

                if (
                    isinstance(metadata, dict)
                    and metadata.get("hip_id") == hip_id
                    and isinstance(metadata.get("patient"), dict)
                    and metadata.get("source_file") == f"Bundle-{document_id}.json"
                ):
                    source_file = metadata["source_file"]
                    metadata_status = "verified"
                else:
                    metadata_status = "invalid_response"

            elif metadata_response.status_code == 404:
                metadata_status = "patient_not_found"
            else:
                metadata_status = "metadata_error"

        except httpx.TimeoutException:
            metadata_status = "timeout"
        except httpx.ConnectError:
            metadata_status = "connection_error"
        except (ValueError, httpx.DecodingError):
            metadata_status = "invalid_response"
        except httpx.HTTPError:
            metadata_status = "metadata_error"

        return {
            "hip_id": hip_id,
            "status": "success",
            "source_file": source_file,
            "metadata_status": metadata_status,
            "records": bundle,
        }

    except httpx.TimeoutException:
        return {
            "hip_id": hip_id,
            "status": "timeout",
            "source_file": None,
            "records": None,
        }

    except httpx.ConnectError:
        return {
            "hip_id": hip_id,
            "status": "connection_error",
            "source_file": None,
            "records": None,
        }

    except httpx.HTTPStatusError as exc:
        return {
            "hip_id": hip_id,
            "status": "http_error",
            "http_status": exc.response.status_code,
            "source_file": None,
            "records": None,
        }

    except (ValueError, httpx.DecodingError):
        return {
            "hip_id": hip_id,
            "status": "invalid_response",
            "source_file": None,
            "records": None,
        }

    except httpx.RequestError:
        return {
            "hip_id": hip_id,
            "status": "connection_error",
            "source_file": None,
            "records": None,
        }


def raw_demo_enabled():
    return os.getenv("ECHIAS_ENABLE_RAW_DEMO") == "1"


@app.get("/federated/patients/{patient_key}/records")
async def raw_demo_records(patient_key: str):
    if not raw_demo_enabled():
        raise HTTPException(404, detail="Raw synthetic Bundle demo is disabled")
    return await federated_patient_records(patient_key)


async def federated_patient_records(patient_key: str):
    key = patient_key.strip().upper()
    empty_result = {"patient_key": patient_key, "sources": [], "clinical_absence_inferred": False}
    try:
        routes = await asyncio.to_thread(load_care_contexts, CARE_CONTEXT_FILE)
    except (OSError, ValueError) as exc:
        raise HTTPException(503, detail={
            **empty_result, "status": "discovery_unavailable",
            "message": "The care-context directory is unavailable.",
        }) from exc
    if key not in routes:
        raise HTTPException(404, detail={
            **empty_result, "status": "unknown_patient",
            "message": "No care context was found for this patient key.",
        })

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT
    ) as client:
        results = await asyncio.gather(
            *[
                retrieve_from_hip(
                    client,
                    hip_id,
                    HIP_SERVICES[hip_id],
                    key,
                    document_id,
                )
                for hip_id, document_id in routes[key].items()
            ]
        )

    successful = sum(
        result["status"] == "success"
        for result in results
    )

    if successful == 0:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "No HIP returned a usable record Bundle",
                "patient_key": patient_key,
                "sources": results,
                "clinical_absence_inferred": False,
            },
        )

    return {
        "patient_key": patient_key,
        "status": (
            "complete"
            if successful == len(results)
            else "partial"
        ),
        "successful_sources": successful,
        "total_sources": len(results),
        "clinical_absence_inferred": False,
        "sources": results,
        "prototype": True,
    }

@app.get("/.well-known/jwks.json")
def jwks():
    return public_jwks()


@app.get("/cases/{case_id}/critical")
async def emergency_records(
    case_id: UUID,
    response: Response,
    clinician: Clinician = Depends(require_clinician),
    eot: str | None = Header(default=None, alias="X-ECHIAS-EOT"),
):
    if not eot:
        raise HTTPException(401, detail="Emergency token required")
    case, token_id = await asyncio.to_thread(consume_eot, case_id, eot, clinician)
    try:
        result = await federated_patient_records(case["patient_key"])
        status_code = 200
    except HTTPException as exc:
        result = exc.detail
        status_code = exc.status_code

    sources = [source_evidence(source, case["categories"]) for source in result["sources"]]
    status = result.get("status", "unavailable")
    await asyncio.to_thread(finish_retrieval, case, clinician, token_id, [
        {"hip_id": source["hip_id"], "status": source["status"]} for source in sources
    ], status)
    payload = {
        "case_id": str(case_id), "patient_key": case["patient_key"], "status": status,
        "categories": case["categories"], "clinical_absence_inferred": False,
        "successful_sources": sum(source["status"] == "success" for source in sources),
        "total_sources": len(sources), "sources": sources,
    }
    if status_code != 200:
        raise HTTPException(status_code, detail=payload, headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return payload
