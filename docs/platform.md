# Run ECHIAS with Docker Compose

For a new machine, start with the [fresh-clone guide](contributing.md). From the repository root, start Docker Engine and use the Compose v2 CLI. The setup command needs only Python's standard library.

```shell
python -m deployment.setup
docker compose --env-file .echias_state/compose.env up --build --wait
```

Open the [clinician dashboard](http://127.0.0.1:8501), [patient portal](http://127.0.0.1:8501/?view=patient), [reviewer portal](http://127.0.0.1:8501/?view=reviewer), or [API docs](http://127.0.0.1:8000/docs).

The setup command generates separate random credentials in the ignored file `.echias_state/compose.env` and preserves them on repeat runs. Use the `CLINICIAN_1`, `APPROVER_1`, `PATIENT_1`, and `REVIEWER_1` token entries in their respective dashboard forms. Use separate browser sessions for requester and approver. Patient P1's synthetic identifier is `00-0000-0000-0001` and the date of birth is `1974-03-15`.

If the default ports are occupied, append `ECHIAS_API_PORT=18470` and `ECHIAS_DASHBOARD_PORT=18471` on separate lines in the credentials file before starting Compose. Then use the corresponding ports in your browser.

## Verify the running stack

From a host Python environment with the repository requirements installed, run the smoke test. It checks the [staff and facility registry](registry.md), captures a synthetic print, finds P1, corroborates the birth date and opens a pending case. It checks that the requester cannot obtain a grant before independent approval, retrieves allergy evidence across four providers, then closes the case twice. The test requires a single closure event, denial of further grants, a verified retrieval audit and operator counters.

To follow the workflow in the clinician dashboard, enter the requester credential and expand **Synthetic fingerprint research**. Choose the enrolled sample, enter `P1` and select **Capture and search**. Enter `1974-03-15`, select **Verify candidate**, enter the emergency reason and select **Open case for verified candidate**.

In the approver session, open **Review and approve** and enter the approver credential. Select the matching **Pending request** using the requester and first eight characters of the case ID. Check the patient, reason and categories, then choose a decision and enter a justification. In the requester session, select **Refresh case status** to see the result. Use **My recent cases** to return to a case after signing back in. Choose **Close case** when care ends. Access also ends if the approval expires or the case or a parent is revoked or closed.

```shell
python -m deployment.smoke --env-file .echias_state/compose.env
docker compose --env-file .echias_state/compose.env ps
docker compose --env-file .echias_state/compose.env exec hip1 python -m deployment.health 8001 --metrics
```

The API and HIP services expose `GET /ops/metrics` to the metrics bearer credential. The endpoint returns response counts by status class and the last 32 request outcomes with first-body and completion times in milliseconds. Health checks and metrics reads are excluded. Counters reset when a process restarts.

## Data and service boundaries

| Service | Data it receives |
| --- | --- |
| Provisioner | Reads the synthetic fixture registry, initializes the signing key, and publishes public verification keys. Exits after initialization. |
| API | Persists cases, the local SQLite audit and signing keys in the state volume. Loads routing and patient identity from a read-only registry volume. |
| HIP 1–4 | Each reads its own synthetic Bundle directory and public keys through read-only mounts, and persists [replay markers](providers.md#one-use-grants) in its own writable volume. HIP services listen inside the Compose network. Their simulation controls require the test-admin credential. |
| Dashboard | Calls the API and HIPs over their service names. The dashboard and API publish ports on the host loopback interface. |

This command stops the stack and preserves its state and keys for the next run.

```shell
docker compose --env-file .echias_state/compose.env down
```

This configuration runs the bundled synthetic dataset with local demo accounts. Raw Bundle access is disabled. Production deployment, external identity-provider integration and clinical use require separate validation.
