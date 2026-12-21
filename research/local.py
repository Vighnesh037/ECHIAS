"""Provision isolated local state and stop only processes started by the experiment."""
import os
import secrets
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx

from providers.config import ROOT


def clean_environment():
    return {key: value for key, value in os.environ.items()
            if not key.startswith("ECHIAS_") and key not in {f"HIP{n}_BASE_URL" for n in range(1, 5)}}


def environment(directory, *, raw_demo=False):
    env = clean_environment()
    env.update(ECHIAS_STATE_DIR=str(directory / "state"), ECHIAS_ENABLE_RAW_DEMO=str(int(raw_demo)),
               ECHIAS_CLINICIAN_1_TOKEN=secrets.token_urlsafe(), ECHIAS_APPROVER_1_TOKEN=secrets.token_urlsafe(),
               PYTHONDONTWRITEBYTECODE="1")
    # Launch the actual interpreter so Windows service children terminate with
    # their process handle; retain the active virtual environment's packages.
    if sys.platform == "win32":
        env["__PYVENV_LAUNCHER__"] = sys.executable
    subprocess.run([sys.executable, "-B", "emergency_tokens.py"], cwd=ROOT, env=env, check=True,
                   stdout=subprocess.DEVNULL, timeout=30)
    return env


@contextmanager
def service(kind, directory, env):
    ready = directory / (uuid4().hex + ".port")
    executable = sys._base_executable if sys.platform == "win32" else sys.executable
    child = subprocess.Popen([executable, "-B", "-m", "evaluation.service", kind, str(ready)],
                             cwd=ROOT, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        deadline = monotonic() + 40
        with httpx.Client(trust_env=False, timeout=1) as probe:
            while monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError(f"{kind} exited before reporting healthy")
                if ready.exists() and (address := ready.read_text(encoding="ascii")).isdigit():
                    url = f"http://127.0.0.1:{address}"
                    try:
                        if probe.get(url + "/health").json().get("status") == "healthy":
                            break
                    except httpx.TransportError:
                        pass
                sleep(0.1)
            else:
                raise RuntimeError(f"Timed out starting {kind}")
        yield url
    finally:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def providers(stack, directory, env):
    urls = []
    for n in range(1, 5):
        url = stack.enter_context(service(f"hip{n}", directory, env))
        env[f"HIP{n}_BASE_URL"] = url
        urls.append(url)
    return urls
