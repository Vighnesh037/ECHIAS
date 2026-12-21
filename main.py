import asyncio
import json
import os
from contextlib import aclosing
from pathlib import Path
from threading import local
from time import time
from uuid import UUID
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import StreamingResponse

from clinical.summary import clinical_summary
from clinician_auth import Clinician, auth_mode, require_clinician, router as registry_router
from emergency_cases import consume_eot, finish_retrieval, router as emergency_router
from clinical.evidence import validate_provider_evidence
from emergency_tokens import public_jwks, sign_provider_token
from federation_policy import CircuitBreaker, validate_provider_base_url
from fingerprints.api import router as fingerprint_router
from identity import router as identity_router
from patients.concerns import router as patient_concerns_router
from patients.history import router as patient_history_router
from providers.config import HIP_SERVICES, ROOT, dataset_root
from risk.api import router as risk_router

app = FastAPI(
    title="ECHIAS Integration API",
    description="Prototype federated retrieval from independent synthetic HIPs",
    version="0.4.0",
)

api = APIRouter()
api.include_router(registry_router)
api.include_router(identity_router)
api.include_router(fingerprint_router)
api.include_router(emergency_router)
api.include_router(patient_history_router)
api.include_router(patient_concerns_router)
api.include_router(risk_router)

REQUEST_TIMEOUT = 5.0
FEDERATION_DEADLINE = 5.0
PROVIDER_ATTEMPT_BUDGET = 4.0
MAX_PROVIDER_CONCURRENCY = 4
MAX_PROVIDER_BYTES = 256 * 1024
RETRY_DELAY = 0.05
# Load the CA bundle once, outside the event loop. Each retrieval still owns its client.
PROVIDER_TLS_CONTEXT = httpx.create_ssl_context(trust_env=False)
provider_breaker = CircuitBreaker()
provider_limits = local()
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
        "auth_mode": auth_mode(),
        "simulation_auth_required": dataset_root() != ROOT,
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


async def discover_routes(patient_key: str):
    key = patient_key.strip().upper()
    empty_result = {"patient_key": patient_key, "sources": [], "clinical_absence_inferred": False}
    try:
        root = dataset_root()
        directory = CARE_CONTEXT_FILE if root == ROOT else root / "care_contexts.json"
        routes = await asyncio.to_thread(load_care_contexts, directory)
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

    return key, routes[key]


async def federated_patient_records(patient_key: str):
    key, routes = await discover_routes(patient_key)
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
                for hip_id, document_id in routes.items()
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


def source_failure(hip_id, categories, status):
    return {"hip_id": hip_id, "status": status, "source_file": None,
            "evidence": {category: [] for category in categories}}


def provider_limit():
    loop = asyncio.get_running_loop()
    if getattr(provider_limits, "loop", None) is not loop:
        provider_limits.loop = loop
        provider_limits.semaphore = asyncio.Semaphore(MAX_PROVIDER_CONCURRENCY)
    return provider_limits.semaphore


async def retrieve_scoped_from_hip(client, hip_id, document_id, grant, categories):
    base_url = validate_provider_base_url(HIP_SERVICES[hip_id])
    document = quote(document_id, safe="")
    url = f"{base_url}/emergency-records/{document}"
    headers = {"Authorization": f"Bearer {grant}"}

    for attempt in range(2):
        try:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code == 200:
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_PROVIDER_BYTES:
                            raise ValueError("Provider response exceeded the evidence size limit")
                        body.extend(chunk)
                    return validate_provider_evidence(json.loads(body), hip_id, document_id, categories)
                status = {
                    401: "provider_authorization_failed", 403: "provider_authorization_failed",
                    404: "document_not_found", 422: "invalid_response", 503: "unavailable",
                }.get(response.status_code, "provider_error")
                break
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # Only retry failed connections. A read failure may follow consumption of the grant.
            if attempt == 0:
                await asyncio.sleep(RETRY_DELAY)
                continue
            status = "timeout" if isinstance(exc, httpx.ConnectTimeout) else "connection_error"
        except httpx.TimeoutException:
            status = "timeout"
            break
        except (ValueError, httpx.DecodingError):
            status = "invalid_response"
            break
        except httpx.RequestError:
            status = "connection_error"
            break
    return source_failure(hip_id, categories, status)


async def fetch_provider(client, case, hip_id, document_id, expires_at):
    categories = case["categories"]
    try:
        base_url = validate_provider_base_url(HIP_SERVICES[hip_id])
    except ValueError:
        return source_failure(hip_id, categories, "provider_configuration_error")

    async with provider_limit():
        lease = provider_breaker.permit((hip_id, base_url))
        if lease is None:
            return source_failure(hip_id, categories, "circuit_open")
        try:
            grant = await asyncio.to_thread(sign_provider_token, case, hip_id, document_id, expires_at)
            result = await asyncio.wait_for(
                retrieve_scoped_from_hip(client, hip_id, document_id, grant, categories),
                timeout=PROVIDER_ATTEMPT_BUDGET,
            )
        except asyncio.TimeoutError:
            result = source_failure(hip_id, categories, "timeout")
        except HTTPException:
            provider_breaker.abandon(lease)
            return source_failure(hip_id, categories, "grant_unavailable")
        except (asyncio.CancelledError, Exception):
            provider_breaker.abandon(lease)
            raise
        provider_breaker.record(lease, result["status"])
        return result


def retrieval_snapshot(results, routes, started, first_evidence_ms, provider_requests, *, terminal=False):
    sources = [results[hip_id] for hip_id in routes if hip_id in results]
    successful = sum(source["status"] == "success" for source in sources)
    if terminal:
        status = "complete" if successful == len(routes) else "partial" if successful else "unavailable"
    else:
        status = "in_progress"
    return {
        "status": status, "sources": sources,
        "successful_sources": successful, "completed_sources": len(sources), "total_sources": len(routes),
        "elapsed_ms": round((asyncio.get_running_loop().time() - started) * 1000, 2),
        "first_evidence_ms": first_evidence_ms, "provider_requests": provider_requests,
    }


async def progressive_evidence(case, expires_at):
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + min(FEDERATION_DEADLINE, max(0, expires_at - time()))
    def remaining():
        return max(0, deadline - loop.time())
    try:
        _, routes = await asyncio.wait_for(discover_routes(case["patient_key"]), timeout=remaining())
    except asyncio.TimeoutError as exc:
        raise HTTPException(503, detail={"status": "discovery_timeout", "sources": []}) from exc

    results = {}
    first_evidence_ms = None
    provider_requests = 0

    async def count_request(request):
        nonlocal provider_requests
        provider_requests += 1

    yield False, retrieval_snapshot(results, routes, started, first_evidence_ms, provider_requests)

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, verify=PROVIDER_TLS_CONTEXT,
                                 trust_env=False, follow_redirects=False,
                                 event_hooks={"request": [count_request]}) as client:
        async def fetch(hip_id, document_id):
            result = await fetch_provider(client, case, hip_id, document_id, expires_at)
            return result, loop.time()

        pending = {asyncio.create_task(fetch(hip_id, document_id)): hip_id for hip_id, document_id in routes.items()}
        try:
            while pending:
                done = {task for task in pending if task.done()}
                if not done and remaining():
                    done, _ = await asyncio.wait(pending, timeout=remaining(), return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    break
                completed = []
                for task in done:
                    hip_id = pending.pop(task)
                    result, finished = task.result()
                    completed.append((finished, hip_id, result))
                for finished, hip_id, result in sorted(completed):
                    if finished > deadline:
                        results[hip_id] = source_failure(hip_id, case["categories"], "timeout")
                        continue
                    results[hip_id] = result
                    if first_evidence_ms is None and any(result["evidence"].values()):
                        first_evidence_ms = round((finished - started) * 1000, 2)
                    if len(results) < len(routes):
                        yield False, retrieval_snapshot(results, routes, started, first_evidence_ms, provider_requests)
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    for hip_id in pending.values():
        results[hip_id] = source_failure(hip_id, case["categories"], "timeout")
    yield True, retrieval_snapshot(results, routes, started, first_evidence_ms, provider_requests, terminal=True)


async def retrieve_emergency_evidence(case, expires_at):
    async with aclosing(progressive_evidence(case, expires_at)) as updates:
        async for terminal, result in updates:
            if terminal:
                if result["status"] == "unavailable":
                    raise HTTPException(503, detail=result)
                return result


@app.get("/.well-known/jwks.json")
def jwks():
    return public_jwks()


@api.get("/cases/{case_id}/critical")
async def emergency_records(
    case_id: UUID,
    response: Response,
    clinician: Clinician = Depends(require_clinician),
    eot: str | None = Header(default=None, alias="X-ECHIAS-EOT"),
):
    case, token_id, expires_at = await asyncio.to_thread(consume_eot, case_id, eot, clinician)
    try:
        result = await retrieve_emergency_evidence(case, expires_at)
        status_code = 200
    except HTTPException as exc:
        result = exc.detail if isinstance(exc.detail, dict) else {"status": "retrieval_failed", "sources": []}
        status_code = exc.status_code

    sources = result["sources"]
    status = result.get("status", "unavailable")
    await asyncio.to_thread(finish_retrieval, case, clinician, token_id, [
        {"hip_id": source["hip_id"], "status": source["status"]} for source in sources
    ], status)
    payload = emergency_payload(case, result)
    if status_code != 200:
        raise HTTPException(status_code, detail=payload, headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return payload

def emergency_payload(case, result):
    sources = result["sources"]
    total = result.get("total_sources", len(sources))
    return {
        "case_id": case["case_id"], "patient_key": case["patient_key"],
        "approval_mode": case.get("approval_mode", "independent"),
        "status": result.get("status", "unavailable"), "categories": case["categories"],
        "clinical_absence_inferred": False,
        "successful_sources": result.get("successful_sources", sum(s["status"] == "success" for s in sources)),
        "completed_sources": result.get("completed_sources", len(sources)),
        "total_sources": total,
        "elapsed_ms": result.get("elapsed_ms"), "first_evidence_ms": result.get("first_evidence_ms"),
        "provider_requests": result.get("provider_requests", 0),
        "sources": sources,
        "clinical_summary": clinical_summary(sources, case["categories"], total),
    }


def stream_event(event, data):
    return json.dumps({"event": event, "data": data}, ensure_ascii=False) + "\n"


async def audited_stream(case, clinician, token_id, expires_at):
    disclosed = set()
    try:
        async with aclosing(progressive_evidence(case, expires_at)) as updates:
            async for terminal, result in updates:
                # Persist a disclosure check before emitting any evidence. Only newly
                # published sources enter the progress audit; the final event lists all.
                sources = [{"hip_id": source["hip_id"], "status": source["status"]}
                           for source in result["sources"] if terminal or source["hip_id"] not in disclosed]
                if sources or terminal:
                    await asyncio.to_thread(finish_retrieval, case, clinician, token_id, sources, result["status"],
                                            progress=not terminal)
                disclosed.update(source["hip_id"] for source in sources)
                yield stream_event("complete" if terminal else "progress", emergency_payload(case, result))
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and "sources" in exc.detail:
            try:
                await asyncio.to_thread(finish_retrieval, case, clinician, token_id, [], exc.detail["status"])
            except HTTPException as blocked:
                yield stream_event("error", {"detail": str(blocked.detail)})
            else:
                yield stream_event("complete", emergency_payload(case, exc.detail))
        else:
            yield stream_event("error", {"detail": str(exc.detail)})


@api.get("/cases/{case_id}/critical/stream")
async def stream_emergency_records(
    case_id: UUID,
    clinician: Clinician = Depends(require_clinician),
    eot: str | None = Header(default=None, alias="X-ECHIAS-EOT"),
):
    case, token_id, expires_at = await asyncio.to_thread(consume_eot, case_id, eot, clinician)
    return StreamingResponse(audited_stream(case, clinician, token_id, expires_at),
                             media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# Both paths share the same dependencies, custom route classes and durable state.
app.include_router(api, prefix="/v1")
app.include_router(api, include_in_schema=False)
