"""Start a measured federation API or HIP simulator."""
import argparse

import uvicorn

from deployment.telemetry import MeasuredService
from providers.app import create_app
from providers.config import HIP_NUMBERS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=["api", *(f"hip{n}" for n in HIP_NUMBERS)])
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    if args.name == "api":
        from main import app
        port = 8000
    else:
        number = int(args.name[3:])
        app = create_app(number)
        port = 8000 + number
    uvicorn.run(MeasuredService(app, args.name), host=args.host, port=port, access_log=False)


if __name__ == "__main__":
    main()
