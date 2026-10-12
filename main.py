
import asyncio
import os

import httpx
from fastapi import FastAPI, HTTPException

app = FastAPI(
    title="ECHIAS Integration API",
    description="Prototype federated retrieval from independent synthetic HIPs",
    version="0.3.0",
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
                    and metadata.get("source_file")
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


@app.get("/federated/patients/{patient_key}/records")
async def federated_patient_records(patient_key: str):
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT
    ) as client:
        results = await asyncio.gather(
            *[
                retrieve_from_hip(
                    client,
                    hip_id,
                    base_url,
                    patient_key,
                )
                for hip_id, base_url in HIP_SERVICES.items()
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
