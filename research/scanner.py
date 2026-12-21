"""Loopback-only synthetic device. Never mount these routes on the doctor service."""
import base64
import binascii
import os
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from typing import Literal

import numpy as np
from fastapi import HTTPException, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from backend.identification import Capture, receive
from backend.storage import connect
from backend.web import service
from fingerprints.images import MARGIN, impression, template
from fingerprints.matching import Matcher, Probe

app = service("Synthetic scanner")
FINGERS = ("left_index", "right_index")
Finger = Literal["left_index", "right_index"]


def enabled():
    if os.getenv("ECHIAS_CAPTURE_MODE") != "synthetic":
        raise HTTPException(404, "Synthetic device disabled")


def png(index, side):
    out = BytesIO()
    Image.fromarray(impression(5492, side, index, 1)).save(out, format="PNG")
    return out.getvalue()


@lru_cache(maxsize=1)
def gallery():
    keys, templates, allowed = [], [], {}
    with connect("registry") as db:
        for patient, finger in db.execute("SELECT patient,finger FROM biometrics ORDER BY patient,finger"):
            index, side = int(patient[4:]), FINGERS.index(finger)
            keys.append((patient, finger))
            templates.append(template(impression(5492, side, index, 0)))
            allowed[sha256(png(index, side)).digest()] = (patient, finger)
    return keys, np.stack(templates), allowed


def image_match(payload):
    keys, templates, allowed = gallery()
    # Decode only known, generated samples. Never parse arbitrary images as biometrics.
    expected = allowed.get(sha256(payload).digest())
    if not expected:
        raise HTTPException(422, "Only unmodified simulator PNGs are accepted")
    with Image.open(BytesIO(payload)) as image:
        features = template(np.asarray(image))
    if features is None:
        return Capture("capture_failed")
    distances = np.mean(np.abs(templates - features), axis=1)
    best, second = np.argsort(distances)[:2]
    if distances[best] > 0.10:
        return Capture("no_match")
    if distances[second]-distances[best] < MARGIN or keys[best] != expected:
        return Capture("match_ambiguous")
    return Capture("matched", *keys[best])


def vector_match(patient, finger, quality):
    with connect("registry") as db:
        vectors = {(p, f): tuple(v) for p, f, v in
                   db.execute("SELECT patient,finger,features FROM biometrics")}
    vector = vectors.get((patient, finger))
    if vector is None:
        return Capture("no_reference")
    probe = Probe(vector if quality != "unknown" else (0.0,)*16,
                  quality=0.1 if quality == "damaged" else 1.0)
    match = Matcher(vectors).search(probe)
    if match.status != "candidate_found":
        return Capture(match.status)
    return Capture("matched", *match.candidates[0])


class Pairing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pairing: str = Field(pattern="^[0-9A-F]{12}$")


class Scan(Pairing):
    patient: int = Field(ge=1, le=1000)
    finger: Finger
    quality: Literal["normal", "damaged", "unknown"] = "normal"


class Upload(Pairing):
    png: str = Field(max_length=12000)


@app.get("/fixture/{patient}/{finger}")
def fixture(patient: int, finger: Finger):
    enabled()
    if not 1 <= patient <= 1000:
        raise HTTPException(404, "Unknown fixture")
    return Response(png(patient, FINGERS.index(finger)), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="sample-{patient}-{finger}.png"'})


@app.get("/card/{patient}")
def card(patient: int):
    enabled()
    with connect("registry") as db:
        row = db.execute("SELECT id,dob FROM patients WHERE id=%s", (f"ABHA{patient:06}",)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown fixture")
    return dict(reference=row[0], dob=row[1])


@app.post("/scan")
def scan(body: Scan):
    enabled()
    result = receive(body.pairing, lambda: vector_match(f"ABHA{body.patient:06}", body.finger, body.quality),
                     "synthetic_scanner")
    return dict(status=result["status"], outcome=result.get("outcome"))


@app.post("/upload")
def upload(body: Upload):
    enabled()
    try:
        data = base64.b64decode(body.png, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, "Invalid sample encoding")
    result = receive(body.pairing, lambda: image_match(data), "synthetic_image")
    return dict(status=result["status"], outcome=result.get("outcome"))
