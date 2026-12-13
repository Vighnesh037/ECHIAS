"""Create separate local demo credentials for Compose."""
import argparse
import os
from pathlib import Path
from secrets import token_urlsafe


ACCOUNTS = ("CLINICIAN_1", "APPROVER_1", "REVIEWER_1", "PATIENT_1", "TEST_ADMIN", "METRICS")


def generate(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        for role in ACCOUNTS:
            stream.write(f"ECHIAS_{role}_TOKEN={token_urlsafe(32)}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".echias_state/compose.env"))
    args = parser.parse_args()
    try:
        generate(args.output)
    except FileExistsError:
        parser.exit(message=f"Using existing credentials at {args.output}\n")
    print(f"Created local credentials at {args.output}")
