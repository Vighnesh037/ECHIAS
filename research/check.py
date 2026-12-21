"""Run the complete test suite with four independent HIPs and isolated demo state."""
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from evaluation.local import clean_environment, environment, providers, service
from providers.config import ROOT


def main():
    with TemporaryDirectory(prefix="echias-regression-") as folder, ExitStack() as stack:
        directory = Path(folder)
        env = environment(directory, raw_demo=True)
        hips = providers(stack, directory, env)
        api = stack.enter_context(service("parallel", directory, env))
        test_env = dict(clean_environment(), ECHIAS_STATE_DIR=str(directory / "test-state"), PYTHONDONTWRITEBYTECODE="1")
        test_env["ECHIAS_TEST_API_PORT"] = str(urlsplit(api).port)
        for number, url in enumerate(hips, 1):
            test_env[f"ECHIAS_TEST_HIP{number}_PORT"] = str(urlsplit(url).port)
        return subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", *sys.argv[1:]],
                              cwd=ROOT, env=test_env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
