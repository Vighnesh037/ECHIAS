"""Compare the same labelled clinical fixtures with a latest-document baseline."""
import argparse
import json
from datetime import datetime
from pathlib import Path

from benchmark_clinical_safety import evaluate
from clinical.summary import clinical_summary


def latest_document(sources, categories, total_sources):
    # Pick the newest document containing each category, ignoring older
    # documents. Both arms then use the same alert and grouping logic.
    selected = {source["hip_id"]: {**source, "evidence": {}} for source in sources}
    empty = []
    for category in categories:
        available = [source for source in sources if source["evidence"].get(category)]
        if available:
            source = max(available, key=lambda item: (datetime.fromisoformat(item["document_timestamp"]), item["hip_id"]))
            selected[source["hip_id"]]["evidence"][category] = source["evidence"][category]
        else:
            empty.append(category)
    result = clinical_summary(list(selected.values()), categories, total_sources)
    for category in empty:
        result["categories"][category]["status"] = "assumed_absent"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {"latest_document_empty_as_absent": evaluate(latest_document), "evidence_state": evaluate()}
    result = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
