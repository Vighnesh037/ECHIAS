"""Start all three loopback-only pilot services, optionally run the Chrome check and exit."""
import argparse
import os
import socket
import subprocess
import sys
import time

SERVICES = ((8281, "/", ()), (8282, "/hospital", ("--hospital",)), (8283, "/scanner", ("--scanner",)))


def main(smoke=False):
    processes = []
    env = os.environ.copy()
    env.pop("ECHIAS_DEMO_PORT", None)
    for port, _, _ in SERVICES:
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as exc:
                raise SystemExit(f"Pilot port {port} is already in use") from exc
    try:
        for _, _, flags in SERVICES:
            processes.append(subprocess.Popen(
                [sys.executable, "-m", "deployment.review", "--pilot", *flags], env=env))
        deadline = time.monotonic() + 90
        pending = {port: page for port, page, _ in SERVICES}
        while pending:
            if any(p.poll() is not None for p in processes) or time.monotonic() >= deadline:
                raise SystemExit("Pilot startup failed. Check database.setup --pilot and the frontend build.")
            for port in list(pending):
                with socket.socket() as sock:
                    sock.settimeout(0.2)
                    if sock.connect_ex(("127.0.0.1", port)) == 0:
                        print(f"http://127.0.0.1:{port}{pending.pop(port)}", flush=True)
            time.sleep(0.2)
        if smoke:
            subprocess.run(["node", "review.mjs", "--pilot"], cwd="frontend", check=True, timeout=150)
            return
        print("Pilot running. Press Ctrl+C to stop all three services.", flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        raise SystemExit("A pilot service stopped unexpectedly")
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="Exercise a synthetic case in headless Chrome")
    main(parser.parse_args().smoke)
