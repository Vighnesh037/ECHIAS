"""Run the local synthetic doctor or hospital server with its built React UI."""
import argparse
import os
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def serve(hospital=False, scanner=False):
    dist = Path("frontend/dist")
    if not (dist / "index.html").exists():
        raise SystemExit("Run npm ci and npm run build in frontend first")
    if "ECHIAS_APP_PASSWORD" not in os.environ:
        config = dict(line.split("=", 1) for line in Path(".env.foundation").read_text().splitlines())
        os.environ["ECHIAS_APP_PASSWORD"] = config["ECHIAS_APP_PASSWORD"]
    if scanner:
        os.environ["ECHIAS_CAPTURE_MODE"] = "synthetic"
        from research.scanner import app
    elif hospital:
        from hospitals.server import app
    else:
        from backend.api import app
        key = Path(".echias_state/enrollment/otp.key")
        if key.exists():
            os.environ.setdefault("ECHIAS_OTP_KEY", key.read_text())
    app.mount("/assets", StaticFiles(directory=dist / "assets"))

    @app.get("/scanner" if scanner else "/hospital" if hospital else "/", include_in_schema=False)
    def screen():
        return FileResponse(dist / ("scanner.html" if scanner else "index.html"))

    port = int(os.getenv("ECHIAS_DEMO_PORT", 8183 if scanner else 8182 if hospital else 8181))
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--hospital", action="store_true")
    modes.add_argument("--scanner", action="store_true")
    args = parser.parse_args()
    serve(args.hospital, args.scanner)
