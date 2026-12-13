"""Probe readiness or read bounded operator metrics inside a service container."""
import argparse
import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    parser.add_argument("--metrics", action="store_true")
    args = parser.parse_args()
    dashboard = args.port == 8501
    path = "/ops/metrics" if args.metrics else ("/_stcore/health" if dashboard else "/health")
    headers = {"Authorization": "Bearer " + os.getenv("ECHIAS_METRICS_TOKEN", "")} if args.metrics else {}
    try:
        request = Request(f"http://127.0.0.1:{args.port}{path}", headers=headers)
        with urlopen(request, timeout=3) as response:
            if dashboard and not args.metrics:
                return 0 if response.read(32).strip() == b"ok" else 1
            result = json.load(response)
        if args.metrics:
            print(json.dumps(result, indent=2))
            return 0
        return 0 if result["status"] == "healthy" else 1
    except (OSError, URLError, ValueError, KeyError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
