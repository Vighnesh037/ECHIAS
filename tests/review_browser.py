"""Start both local services for the Playwright smoke test, then stop them."""
import os
import subprocess
import sys
import time
from urllib.request import urlopen


def main():
    if os.environ.get("ECHIAS_PG_PORT") != "55433" or os.environ.get("COMPOSE_PROJECT_NAME") != "echias-test":
        raise SystemExit("Use the isolated echias-test database")
    processes = []
    try:
        for port, args, path in [(8281, [], "/"), (8282, ["--hospital"], "/hospital"),
                                 (8283, ["--scanner"], "/scanner")]:
            service = subprocess.Popen([sys.executable, "-m", "deployment.review", *args],
                                       env=dict(os.environ, ECHIAS_DEMO_PORT=str(port)))
            processes.append(service)
            for _ in range(50):
                if service.poll() is not None:
                    raise RuntimeError("Service failed to start")
                try:
                    with urlopen(f"http://127.0.0.1:{port}{path}", timeout=1):
                        break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError("Server did not respond")
        subprocess.run(["node", "review.mjs"], cwd="frontend", check=True, timeout=90)
    finally:
        for service in processes:
            service.terminate()
            service.wait(timeout=10)


if __name__ == "__main__":
    main()
