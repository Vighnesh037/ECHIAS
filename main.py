
import asyncio
import os

import httpx
from fastapi import FastAPI, HTTPException

app = FastAPI(
    title="ECHIAS Integration API",
    description="Prototype federated retrieval from independent synthetic HIPs",
    version="0.2.0",
)

HIP_SERVICES = {
    "HIP-1": os.getenv("HIP1_BASE_URL", "http://127.0.0.1:8001"),
    "HIP-2": os.getenv("HIP2_BASE_URL", "http://127.0.0.1:8002"),
}

REQUEST_TIMEOUT = 5.0


@app.get("/")
async def home():
    return {
        "service": "ECHIAS Integration API",
        "status": "running",
        "hip_services": HIP_SERVICES,
        "prototype": True,
    }


@app.get("/health")
async def health():
    return {
        "service": "ECHIAS Integration API",
        "status": "healthy",
        "prototype": True,
    }


async def retrieve_from_hip(client, hip_id, base_url, patient_key):
    url = f"{base_url.rstrip('/')}/patients/{patient_key}/records"

    try:
        response = await client.get(url)

        if response.status_code == 404:
            return {
                "hip_id": hip_id,
                "status": "patient_not_found",
                "records": None,
            }

        if response.status_code == 503:
            return {
                "hip_id": hip_id,
                "status": "unavailable",
                "records": None,
            }

        if response.status_code >= 500:
            return {
                "hip_id": hip_id,
                "status": "provider_error",
                "http_status": response.status_code,
                "records": None,
            }

        response.raise_for_status()
        bundle = response.json()

        if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
            return {
                "hip_id": hip_id,
                "status": "invalid_response",
                "records": None,
            }

        return {
            "hip_id": hip_id,
            "status": "success",
            "source_file": bundle.get("source_file"),
            "records": bundle,
        }

    except httpx.TimeoutException:
        return {
            "hip_id": hip_id,
            "status": "timeout",
            "records": None,
        }

    except httpx.ConnectError:
        return {
            "hip_id": hip_id,
            "status": "connection_error",
            "records": None,
        }

    except httpx.HTTPStatusError as exc:
        return {
            "hip_id": hip_id,
            "status": "http_error",
            "http_status": exc.response.status_code,
            "records": None,
        }

    except (ValueError, httpx.DecodingError):
        return {
            "hip_id": hip_id,
            "status": "invalid_response",
            "records": None,
        }


@app.get("/federated/patients/{patient_key}/records")
async def federated_patient_records(patient_key: str):
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT
    ) as client:
        results = await asyncio.gather(
            *[
                retrieve_from_hip(
                    client, hip_id, base_url, patient_key
                )
                for hip_id, base_url in HIP_SERVICES.items()
            ]
        )

    successful = sum(
        result["status"] == "success" for result in results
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
            "complete" if successful == len(results)
            else "partial"
        ),
        "successful_sources": successful,
        "total_sources": len(results),
        "clinical_absence_inferred": False,
        "sources": results,
        "prototype": True,
    }
