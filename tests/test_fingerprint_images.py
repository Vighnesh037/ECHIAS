"""Reproduce image extraction, held-out evaluation, and the identity comparator."""
import numpy as np

from fingerprints.images import evaluate_images, impression, template


def test_image_descriptors_use_pixels_and_independent_impressions():
    enrollment = impression(42, 0, 3, 0)
    capture = impression(42, 0, 3, 1)
    different_partition = impression(42, 1, 3, 0)
    assert enrollment.shape == (64, 64) and enrollment.dtype == np.uint8
    assert not np.array_equal(enrollment, capture)
    assert not np.array_equal(enrollment, different_partition)
    assert np.array_equal(enrollment, impression(42, 0, 3, 0))
    assert np.mean(np.abs(template(enrollment) - template(capture))) < np.mean(
        np.abs(template(enrollment) - template(different_partition)))
    assert template(np.zeros_like(enrollment)) is None


def test_image_study_keeps_partitions_separate_and_accounts_for_unknowns():
    study = evaluate_images(42, 19, 5)
    assert study == evaluate_images(42, 19, 5)
    assert study["shared_identities"] == 0 and 0 < study["distance_threshold"] <= 1
    assert sum(group["trials"] for group in study["by_capture_condition"].values()) == 19
    assert all(0 <= value <= 1 for value in study["held_out"].values())
    comparison = study["identity_comparison"]
    for name in ("identifier_and_dob", "fingerprint_assisted_with_dob"):
        assert sum(comparison[name].values()) == comparison["known_and_unknown_encounters"] == 38
