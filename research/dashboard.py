"""Measure scripted evidence display and scope validation in the Streamlit clinician view."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from streamlit.testing.v1 import AppTest

from clinical.evidence import source_evidence
from clinical.summary import clinical_summary
from evaluation.metrics import percentiles
from patient_generation.generate import bundles


def partial_result():
    categories = ["allergies"]
    sources = []
    for number, bundle in bundles():
        if not bundle["id"].startswith("SYN-P4-"):
            continue
        status = "unavailable" if number == 3 else "success"
        source = {"hip_id": f"HIP-{number}", "status": status, "records": bundle if status == "success" else None}
        sources.append(source_evidence(source, categories, datetime(2027, 2, 15, tzinfo=timezone.utc), patient_key="P4"))
    return {"status": "partial", "successful_sources": 3, "total_sources": 4, "sources": sources,
            "clinical_summary": clinical_summary(sources, categories, 4)}


def measure(repetitions):
    result = partial_result()
    elapsed = []
    passed = Counter()
    script = """
import streamlit as st
from ui.emergency import request_additional_categories, show_evidence
show_evidence(st.session_state["fixture"])
request_additional_categories("", "", "", {"case_id": "ui-fixture", "categories": ["allergies"]}, "ui-fixture")
"""
    for _ in range(repetitions):
        screen = AppTest.from_string(script)
        screen.session_state["fixture"] = result
        start = perf_counter()
        screen.run()
        if screen.exception:
            raise RuntimeError(screen.exception[0].message)
        warnings = [item.value for item in screen.warning]
        captions = [item.value for item in screen.caption]
        passed["conflicting_allergy_records"] += "Sources record both an allergy and no known allergy." in warnings
        passed["missing_provider_visible"] += ("Some linked evidence is unavailable." in warnings
                                               and "Unavailable" in captions)
        passed["older_evidence_visible"] += any("Older evidence" in item.value for item in screen.text)
        passed["both_conflict_sources_cited"] += all(any(hip in c and "SYN-P4-" in c for c in captions)
                                                     for hip in ("HIP-1", "HIP-2"))
        button = next(item for item in screen.button if item.label == "Request scope approval")
        button.click().run()
        if screen.exception:
            raise RuntimeError(screen.exception[0].message)
        passed["empty_scope_request_blocked"] += any("Select an additional category" in e.value for e in screen.error)
        elapsed.append(1000 * (perf_counter() - start))
    return {"repetitions": repetitions, "scripted_checks_passed": dict(passed),
            "failed_checks": repetitions * len(passed) - sum(passed.values()), "two_renders_ms": percentiles(elapsed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, choices=range(1, 101), default=10, metavar="1-100")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = measure(args.repetitions)
    result = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")
    return int(report["failed_checks"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
