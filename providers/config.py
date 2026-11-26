"""Local provider locations for the ECHIAS demo."""
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HIP_NUMBERS = (1, 2, 3, 4)
HIP_SERVICES = {
    f"HIP-{number}": os.getenv(f"HIP{number}_BASE_URL", f"http://127.0.0.1:{8000 + number}")
    for number in HIP_NUMBERS
}


def dataset_root() -> Path:
    """Return the configured synthetic dataset, or the built-in demo."""
    selected = os.getenv("ECHIAS_DATASET_ROOT")
    return Path(selected).resolve() if selected else ROOT


def data_directory(number: int, root: Path = ROOT) -> Path:
    return root / "providers" / f"hip{number}" / "data"


def document_ids(number: int, directory: Path) -> list[str]:
    """Load a HIP's own inventory. Older four-patient exports predate inventories."""
    inventory = directory / "documents.json"
    if not inventory.exists():
        legacy = [f"SYN-P{patient}-HIP{number}-OPConsultRecord-01" for patient in range(1, 5)]
        files = {path.stem.removeprefix("Bundle-") for path in directory.glob("Bundle-*.json")}
        if files != set(legacy):
            raise ValueError(f"Missing document inventory for HIP-{number}")
        return legacy
    documents = json.loads(inventory.read_text(encoding="utf-8"))
    pattern = rf"SYN-P[0-9]+-HIP{number}-OPConsultRecord-[0-9]+"
    if not isinstance(documents, list) or not all(
        isinstance(doc, str) and re.fullmatch(pattern, doc) for doc in documents
    ):
        raise ValueError(f"Invalid document inventory for HIP-{number}")
    if len({doc.split("-")[1] for doc in documents}) != len(documents):
        raise ValueError(f"Duplicate patient in HIP-{number} inventory")
    return documents
