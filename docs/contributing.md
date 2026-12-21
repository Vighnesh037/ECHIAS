# Run ECHIAS from a fresh clone

The [dev1 branch](https://github.com/Vighnesh037/ECHIAS/tree/dev1) is the shared baseline. Once the cleaned branch is published, replace `dev1` in the clone command with `feature/core-flow` to get this version. Follow the instructions in the checked-out branch because the dashboard and command names differ between versions.

If the repository is private, each contributor needs access through their own GitHub account. A clone includes the four provider inventories, 18 synthetic records for five patients, and the setup scripts. No hidden files need to be sent separately.

## Start the local demo

Install Git, Python 3.12 and Docker with Compose v2. Start Docker with Linux containers. Use `py -3.12` on Windows or `python3` on macOS/Linux if the interpreter is unavailable as `python`.

```shell
git clone --branch dev1 https://github.com/Vighnesh037/ECHIAS.git
cd ECHIAS
python -m deployment.setup
docker compose --env-file .echias_state/compose.env up -d --build --wait
docker compose --env-file .echias_state/compose.env ps
```

The setup command generates credentials locally and preserves them on repeat runs. Compose creates the signing keys and storage. Open your own `.echias_state/compose.env` in an editor. Use `ECHIAS_CLINICIAN_1_TOKEN` and `ECHIAS_APPROVER_1_TOKEN` in separate [dashboard](http://127.0.0.1:8501) browser sessions. For an identifier lookup, try `00-0000-0000-0001` and birth date `1974-03-15`. See the [demo walkthrough and port settings](platform.md) or [API docs](http://127.0.0.1:8000/docs).

Keep credentials, private keys, databases, Docker volumes, `.echias_state/`, `.echias_datasets/` and `.venv/` on your machine. Use synthetic inputs only. Redact tokens in screenshots and logs. To stop the stack and preserve local state, run `docker compose --env-file .echias_state/compose.env down`.

## Make and test a change

Create a branch from your fresh checkout with `git switch -c feature/my-change`. Rerun the Compose startup command after changing application code to rebuild the image.

For local tests, create a virtual environment with `python -m venv .venv`. Use its interpreter directly in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m evaluation.check
.\.venv\Scripts\python.exe -m deployment.smoke --env-file .echias_state/compose.env
```

On macOS/Linux, use `.venv/bin/python` for each command. The regression suite starts temporary services with isolated state. The smoke test creates a synthetic case in the running Compose stack.

Stage only the intended files. Check `git status --short` and `git diff --cached` before committing. Push your feature branch to a repository you can write to and open a pull request targeting the branch you started from. Include the tests you ran and any remaining limitations.
