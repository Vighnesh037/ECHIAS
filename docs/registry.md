# Synthetic staff and facility registry

The API checks both the staff member and their facility on each authenticated staff request. A local operator can suspend, expire or reinstate a synthetic assignment without restarting the API or changing credentials. The demo uses fixed clinician, approver and institutional reviewer assignments. Patient accounts use the separate synthetic patient directory.

Each developer should follow the [Compose setup](platform.md) to create their own credentials and state. Keep `.echias_state/`, keys, databases and Docker volumes private.

## Inspect the current session

In the [local API docs](http://127.0.0.1:8000/docs), select **Authorize** and enter your own clinician token. Run these read-only requests.

| Request | Result |
| --- | --- |
| `GET /v1/me` | Your role, authentication mode and MFA status. Staff receive their staff and facility IDs. Patients receive their own patient key. |
| `GET /v1/registry/facilities/SYN-FACILITY-1` | Staff assigned to this facility receive its ID, current status and UTC verification time. |

Use the facility ID from your own session. Other and unknown facilities both return 404. A patient calling the facility route receives 403. Demo sessions report `mfa_verified: false`. OIDC sessions require recent MFA at the configured issuer. The local registry determines the role and facility in either mode.

## Run a suspension drill

Use a disposable synthetic case on your own running stack. First check that `SYN-CLINICIAN-1` is active. The following commands target the API container's persistent state.

```shell
docker compose --env-file .echias_state/compose.env exec api python staff_registry.py list
docker compose --env-file .echias_state/compose.env exec api python staff_registry.py set-status SYN-CLINICIAN-1 suspended --reason "Synthetic suspension drill"
```

Repeat `GET /v1/me` with the clinician token. Expect 403. Restore the assignment and inspect the recorded changes.

```shell
docker compose --env-file .echias_state/compose.env exec api python staff_registry.py set-status SYN-CLINICIAN-1 active --reason "Synthetic drill completed"
docker compose --env-file .echias_state/compose.env exec api python staff_registry.py history SYN-CLINICIAN-1
```

For a native API, run `python staff_registry.py list` and the same subcommands from the repository root with the API's dataset and state settings. The host's default SQLite file is separate from the Compose volume.

## Status and history

- `set-status` accepts an existing staff or facility ID, one of `active`, `suspended` or `expired`, and a reason of 8–500 characters. Use synthetic reasons without credentials or patient details. Expiry is set manually. Repeating the current status leaves history unchanged.
- A suspended or expired facility blocks all its staff. Other facilities and patient accounts remain independent. Fallback requires an eligible independent approver for subsequent review.
- Suspending or expiring a requesting clinician or facility revokes its issued and in-flight emergency tokens. New evidence is checked again before disclosure. Reinstatement cannot revive an old token. A requester can obtain a fresh token if the case still has an active approval. Suspending an approver blocks future actions by that approver and leaves prior case decisions in place.
- `history` without an ID lists all changes in audit order. Each entry includes the subject, status, UTC timestamp, reason, audit ID and actor. Manual changes share the actor `registry_operator`. The registry records status changes in a local append-only history outside the signed case checkpoints.

The first registry operation seeds `emergency.sqlite3` in the API state directory. Existing case data stays in place. The Compose `state` volume holds this database. The read-only `registry` volume holds patient and routing fixtures. The operator command relies on local access to the API state. It provides no remote provisioning or individual administrator authentication. See the [registry tests](../tests/test_staff_registry.py) for the access, concurrency and suspension checks.
