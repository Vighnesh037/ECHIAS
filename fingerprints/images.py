"""Offline baseline using locally generated grayscale ridge impressions."""
from dataclasses import dataclass
from time import perf_counter

import numpy as np


GRID = np.arange(64, dtype=float) - 31.5
Y, X = np.meshgrid(GRID, GRID, indexing="ij")
MARGIN = 0.025


def impression(seed, partition, person, sample, *, degraded=False):
    """Render a repeatable ridge field with independent pose, pressure and noise."""
    key = [seed % (2**32), partition, person]
    anatomy = np.random.default_rng(key)
    capture = np.random.default_rng([*key, sample, 1])
    variability = 2.5 if degraded else 0.7
    angle = anatomy.uniform(-np.pi, np.pi) + capture.normal(0, 0.035 * variability)
    x = X - anatomy.uniform(-10, 10) - capture.normal(0, variability)
    y = Y - anatomy.uniform(-10, 10) - capture.normal(0, variability)
    u = np.cos(angle) * x + np.sin(angle) * y
    v = -np.sin(angle) * x + np.cos(angle) * y
    bend = anatomy.uniform(-0.025, 0.025) * u**2
    warp = anatomy.uniform(3, 8) * np.sin(u / anatomy.uniform(6, 18) + anatomy.uniform(-np.pi, np.pi))
    ridge = v + bend + warp
    if anatomy.random() < 0.5:
        ridge = np.hypot(u, anatomy.uniform(0.65, 1.5) * ridge)
    phase = 2 * np.pi * ridge / anatomy.uniform(4.3, 7) + capture.normal(0, 0.25)
    ink = capture.uniform(55, 95) * np.cos(phase)
    pixels = 128 + ink + capture.normal(0, 5 * variability, ink.shape)
    if degraded:
        start = capture.integers(0, 52)
        pixels[start:start + 12] = 128
    return np.clip(pixels, 0, 255).astype(np.uint8)


def template(image):
    """Pool local grayscale gradient orientations over 64 blocks."""
    if image.shape != (64, 64) or image.dtype != np.uint8 or image.std() < 12:
        return None
    gy, gx = np.gradient(image.astype(float))

    def blocks(field):
        return field.reshape(8, 8, 8, 8).mean(axis=(1, 3))

    energy = blocks(gx**2 + gy**2) + 1e-6
    return np.stack((blocks(gx**2 - gy**2) / energy, blocks(2 * gx * gy) / energy), axis=-1).ravel()


@dataclass(frozen=True)
class Trial:
    person: int
    best: int
    genuine: float
    wrong: float
    best_distance: float
    gap: float
    unknown_best: int
    unknown_distance: float
    unknown_gap: float
    degraded: bool


def observations(seed, partition, size, trials, timing):
    gallery = np.stack([template(impression(seed, partition, p, 0)) for p in range(size)])
    rows, latencies = [], []
    for index in range(trials):
        person = index % size
        degraded = index % 3 == 2
        image = impression(seed, partition, person, index + 1, degraded=degraded)
        unknown = impression(seed, partition, size + index, 1, degraded=degraded)
        start = perf_counter() if timing else 0
        distances = np.mean(np.abs(gallery - template(image)), axis=1)
        best, second = np.argsort(distances, kind="stable")[:2]
        if timing:
            latencies.append(1000 * (perf_counter() - start))
        outsiders = np.mean(np.abs(gallery - template(unknown)), axis=1)
        u, u_second = np.argsort(outsiders, kind="stable")[:2]
        rows.append(Trial(person, int(best), float(distances[person]), float(distances[(person + 1) % size]),
                          float(distances[best]), float(distances[second] - distances[best]), int(u),
                          float(outsiders[u]), float(outsiders[u_second] - outsiders[u]), degraded))
    return rows, latencies


def recognition(rows, threshold):
    total = len(rows)
    return {
        "correct_unique_identification_rate": sum(
            r.best == r.person and r.best_distance <= threshold and r.gap >= MARGIN for r in rows) / total,
        "open_set_false_candidate_rate": sum(r.unknown_distance <= threshold for r in rows) / total,
        "verification_false_non_match_rate": sum(r.genuine > threshold for r in rows) / total,
        "verification_false_match_rate": sum(r.wrong <= threshold for r in rows) / total,
    }


def tune(rows):
    """Equally weight identification, open-set rejection and both verification errors."""
    def loss(threshold):
        rates = recognition(rows, threshold)
        return (1 - rates["correct_unique_identification_rate"] + rates["open_set_false_candidate_rate"]
                + rates["verification_false_non_match_rate"] + rates["verification_false_match_rate"])

    return min((i / 100 for i in range(1, 101)), key=loss)


def identity_comparison(rows, threshold, size):
    baseline = {"correct_links": 0, "wrong_links": 0}
    assisted = baseline.copy()
    for i, r in enumerate(rows):
        has_identifier, has_dob = i % 3 == 0, i % 5 != 4
        if has_identifier and has_dob:
            baseline["correct_links"] += 1
            assisted["correct_links"] += 1
        elif has_dob and r.best_distance <= threshold and r.gap >= MARGIN and r.best // 2 == r.person // 2:
            assisted["correct_links" if r.best == r.person else "wrong_links"] += 1
        # An unenrolled probe has no matching identifier. Give it an in-gallery
        # birthday to test a wrong link even after demographic corroboration.
        if (has_dob and r.unknown_distance <= threshold and r.unknown_gap >= MARGIN
                and r.unknown_best // 2 == i % ((size + 1) // 2)):
            assisted["wrong_links"] += 1
    for result in (baseline, assisted):
        result["unresolved"] = 2 * len(rows) - result["correct_links"] - result["wrong_links"]
    return {"known_and_unknown_encounters": 2 * len(rows), "identifier_and_dob": baseline,
            "fingerprint_assisted_with_dob": assisted}


def evaluate_images(seed, trials, gallery_size, *, measure_latency=False):
    if gallery_size < 2 or trials < 1:
        raise ValueError("At least two enrolled identities and one trial are required")
    development, _ = observations(seed, 0, gallery_size, trials, False)
    threshold = tune(development)
    held_out, latency = observations(seed, 1, gallery_size, trials, measure_latency)
    report = {
        "seed": seed, "data": "procedural grayscale ridge fields, 64x64 pixels",
        "gallery_size_per_partition": gallery_size, "trials_per_metric_per_partition": trials,
        "shared_identities": 0, "distance_threshold": threshold, "uniqueness_margin": MARGIN,
        "tuning": recognition(development, threshold), "held_out": recognition(held_out, threshold),
        "by_capture_condition": {}, "identity_comparison": identity_comparison(held_out, threshold, gallery_size),
    }
    for condition in (False, True):
        subset = [r for r in held_out if r.degraded == condition]
        if subset:
            report["by_capture_condition"]["degraded" if condition else "nominal"] = {
                "trials": len(subset), **recognition(subset, threshold),
            }
    if latency:
        report["extract_and_search_ms"] = {f"p{p}": float(np.percentile(latency, p)) for p in (50, 95)}
    return report
