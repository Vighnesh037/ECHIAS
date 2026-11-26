"""Offline matching experiment using generated vectors in place of fingerprint features."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite

FEATURE_COUNT = 16
MAX_DISTANCE = 0.10
MIN_MARGIN = 0.04
MIN_QUALITY = 0.60

Vector = tuple[float, ...]


@dataclass(frozen=True)
class Probe:
    features: Vector
    quality: float = 1.0
    integrity_ok: bool = True


@dataclass(frozen=True)
class Match:
    status: str
    candidates: tuple[str, ...] = ()


def valid_vector(features: Vector) -> bool:
    return len(features) == FEATURE_COUNT and all(isfinite(value) and 0 <= value <= 1 for value in features)


def capture_status(probe: Probe) -> str | None:
    if not probe.integrity_ok:
        return "spoof_or_tamper_suspected"
    if not MIN_QUALITY <= probe.quality <= 1 or not valid_vector(probe.features):
        return "capture_failed"
    return None


def distance(probe: Vector, reference: Vector) -> float:
    return sum(abs(a - b) for a, b in zip(probe, reference, strict=True)) / FEATURE_COUNT


class Matcher:
    def __init__(self, gallery: Mapping[str, Vector]):
        if any(not valid_vector(vector) for vector in gallery.values()):
            raise ValueError("Enrollment vectors must contain 16 finite features in [0, 1]")
        self.gallery = dict(gallery)

    def search(self, probe: Probe) -> Match:
        if status := capture_status(probe):
            return Match(status)
        if not self.gallery:
            return Match("no_reference")
        ranked = sorted((distance(probe.features, vector), key) for key, vector in self.gallery.items())
        best, _ = ranked[0]
        if best > MAX_DISTANCE:
            return Match("no_match")

        # A nearby alternative can make the result ambiguous even if it just misses the threshold.
        candidates = tuple(key for value, key in ranked if value - best < MIN_MARGIN)
        return Match("match_ambiguous" if len(candidates) > 1 else "candidate_found", candidates)

    def verify(self, probe: Probe, candidate: str) -> Match:
        if status := capture_status(probe):
            return Match(status)
        if candidate not in self.gallery:
            return Match("no_reference")
        if distance(probe.features, self.gallery[candidate]) > MAX_DISTANCE:
            return Match("no_match")
        return Match("candidate_supported", (candidate,))
