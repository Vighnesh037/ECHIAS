"""Private subprocess entry point for an isolated loopback evaluation service."""
import argparse
import socket
from pathlib import Path

import uvicorn

from providers.config import HIP_NUMBERS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=(*(f"hip{n}" for n in HIP_NUMBERS), "parallel", "sequential"))
    parser.add_argument("ready_file", type=Path)
    args = parser.parse_args()
    if args.service.startswith("hip"):
        from providers.app import create_app
        app = create_app(int(args.service[3:]))
    else:
        import main as federation
        if args.service == "sequential":
            federation.MAX_PROVIDER_CONCURRENCY = 1
        app = federation.app
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        args.ready_file.write_text(str(listener.getsockname()[1]), encoding="ascii")
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
