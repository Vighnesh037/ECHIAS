"""Keep synthetic probe stimuli separate from both enrollment and the answer key."""
import numpy as np

from fingerprints.matching import Matcher, Probe, MIN_MARGIN, MAX_DISTANCE, valid_vector
from .registry import FINGERS, enrollment, require


def enroll(patients):
    records = []
    for p in patients:
        for finger in FINGERS:
            key = p["patient_id"]
            features = enrollment(key, finger)
            require(valid_vector(features), "Invalid synthetic vector")
            records.append(dict(template_ref=f"{key}/{finger}", patient_id=key, scan_index=p["scan_index"],
                                finger=finger, features=features))
    # Check the entire gallery in blocks using the matcher's mean absolute distance.
    values = np.asarray([r["features"] for r in records])
    for start in range(0, len(values), 64):
        distances = np.abs(values[start:start+64, None] - values).mean(axis=2)
        require(np.all(np.count_nonzero(distances < MIN_MARGIN, axis=1) == 1), "Ambiguous exact enrollment")
    return records


def probes(records):
    gallery = {e["template_ref"]: tuple(e["features"]) for e in records}
    anchor, other = "ABHA900114/left_index", "ABHA900114/right_index"
    first = gallery[anchor]
    noisy = tuple(min(1., max(0., v + (-.012 if i % 2 else .012))) for i, v in enumerate(first))
    stimuli, truth = [], []

    def scenario(name, vector, expected, *, quality=1., actual=anchor, match=None, comparison=None,
                 corroboration=None, decision="abstain"):
        cohort = gallery if comparison is None else {**gallery, "control/left_index": comparison}
        probe = Probe(tuple(vector), quality)
        result = Matcher(cohort).search(probe)
        require(result.status == expected and (match is None or result.candidates == (match,)),
                f"Unexpected synthetic probe outcome for {name}")
        stimuli.append(dict(id=name, probe=list(vector), quality=quality, control_enrollment=comparison,
                            requested_finger="left_index", corroborating_dob=corroboration))
        truth.append(dict(id=name, actual=actual, expected=expected, candidate=match,
                          candidates=list(result.candidates), identity_action=decision, authorizes_access=False))

    scenario("genuine", first, "candidate_found", match=anchor, decision="corroborate")
    scenario("noise", noisy, "candidate_found", match=anchor, decision="corroborate")
    scenario("partial", first[:8] + (0.,)*8, "capture_failed", quality=.4)
    scenario("incorrect_finger", gallery[other], "candidate_found", actual=other, match=other)
    scenario("unenrolled", (0.,)*16, "no_match", actual=None)
    shifted = tuple(v + .12 if v < .5 else v - .12 for v in first)
    midpoint = tuple((a+b)/2 for a,b in zip(first, shifted))
    scenario("similar", noisy, "candidate_found", match=anchor, comparison=shifted, decision="corroborate")
    scenario("ambiguous", midpoint, "match_ambiguous", comparison=shifted)
    scenario("forced_false_candidate", noisy, "candidate_found", actual=None, match=anchor)
    scenario("forced_false_negative", shifted, "no_match")
    scenario("capture_failure", first, "capture_failed", quality=.1)
    scenario("corroboration_mismatch", first, "candidate_found", match=anchor, corroboration="1966-01-21")
    return stimuli, truth
