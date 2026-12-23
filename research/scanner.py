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
# V2 uses seed 42. Its sparse sample numbers overlap the original simulator,
# so generate a separate set of prints and include the mapping in the cache key.
ENROLLMENTS = """
    SELECT s.scan_index,s.patient,b.finger,a.patient IS NOT NULL
      FROM scan_indices s JOIN biometrics b ON b.patient=s.patient
      LEFT JOIN abha_profiles a ON a.patient=s.patient"""


def enabled():
    if os.getenv("ECHIAS_CAPTURE_MODE") != "synthetic":
        raise HTTPException(404, "Synthetic device disabled")


def png(index, side, pilot):
    out = BytesIO()
    Image.fromarray(impression(42 if pilot else 5492, side, index, 1)).save(out, format="PNG")
    return out.getvalue()


@lru_cache(maxsize=1)
def gallery(enrollments):
    """Cache only the image features for this exact registry mapping."""
    keys, templates, allowed = [], [], {}
    for index, patient, finger, pilot in enrollments:
        side = FINGERS.index(finger)
        keys.append((patient, finger))
        templates.append(template(impression(42 if pilot else 5492, side, index, 0)))
        allowed[sha256(png(index, side, pilot)).digest()] = (patient, finger)
    return keys, np.stack(templates), allowed


def image_match(payload):
    with connect("registry") as db:
        enrollments = tuple(db.execute(ENROLLMENTS + " ORDER BY s.scan_index,b.finger"))
    if len(enrollments) < 2:
        return Capture("no_reference")
    keys, templates, allowed = gallery(enrollments)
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


def vector_match(index, finger, quality):
    vectors, vector = {}, None
    with connect("registry") as db:
        for sample, patient, side, features in db.execute("""
                SELECT scan_index,patient,finger,features FROM scan_indices JOIN biometrics USING(patient)"""):
            vectors[patient, side] = tuple(features)
            if (sample, side) == (index, finger):
                vector = vectors[patient, side]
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


@app.get("/samples")
def samples():
    enabled()
    with connect("registry") as db:
        return [dict(index=index, name=name) for index, name in db.execute("""
            SELECT s.scan_index,p.name FROM scan_indices s JOIN patients p ON p.id=s.patient
            ORDER BY s.scan_index""")]


@app.get("/fixture/{patient}/{finger}")
def fixture(patient: int, finger: Finger):
    enabled()
    with connect("registry") as db:
        enrolled = db.execute(ENROLLMENTS + " WHERE s.scan_index=%s AND b.finger=%s",
                              (patient, finger)).fetchone()
    if not enrolled:
        raise HTTPException(404, "Unknown fixture")
    return Response(png(patient, FINGERS.index(finger), enrolled[3]), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="sample-{patient}-{finger}.png"'})


@app.get("/card/{patient}")
def card(patient: int):
    enabled()
    with connect("registry") as db:
        row = db.execute("""SELECT p.id,p.dob FROM scan_indices s JOIN patients p ON p.id=s.patient
                            WHERE s.scan_index=%s""", (patient,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown fixture")
    return dict(reference=row[0], dob=row[1])


@app.post("/scan")
def scan(body: Scan):
    enabled()
    result = receive(body.pairing, lambda: vector_match(body.patient, body.finger, body.quality),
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
