# ECHIAS

Emergency Critical Health Information Access System is a local prototype for testing emergency access to **synthetic records** across independent healthcare providers. The bundled dataset contains five patients and 18 FHIR documents across four providers.

## Run the demo

Start Docker and run these commands from the repository root with Python 3.12 and Docker Compose v2.

```shell
python -m deployment.setup
docker compose --env-file .echias_state/compose.env up -d --build --wait
```

Open the [clinician dashboard](http://127.0.0.1:8501) and the [API documentation](http://127.0.0.1:8000/docs). Setup creates local credentials in `.echias_state/compose.env`. Each developer generates their own. Keep that file, keys, databases and Docker volumes private.

1. In **Request and retrieve**, enter your local `ECHIAS_CLINICIAN_1_TOKEN`. Use identifier `00-0000-0000-0001` and birth date `1974-03-15`. Enter a synthetic emergency reason, request allergies and open the case.
2. In a separate browser session, open **Review and approve** with `ECHIAS_APPROVER_1_TOKEN`. Select the pending request, check its scope and submit a decision with a reason.
3. In the original session, refresh the case status. After approval, retrieve the evidence, inspect the audit history and close the case.

The [fingerprint demo](docs/fingerprint-research.md) uses synthetic samples. No scanner or real biometric data is required.

## Branch scope

This branch keeps the working Streamlit clinician workflow and independent approval during the redesign. The patient and reviewer screens, raw Bundle display and simulator controls have been removed from the dashboard. The existing accountability and risk APIs remain available for regression testing.

The planned doctor and Super Admin web interfaces, automatic rule decisions, PostgreSQL registry and SMS delivery are still pending. This prototype has no government connection or clinical authorization.

## Development

See [fresh-clone instructions](docs/contributing.md) for Git, environment setup and contribution steps. For local tests, run the following commands after activating a Python virtual environment.

```shell
python -m pip install -r requirements.txt
python -m evaluation.check
```

The regression runner starts temporary providers and an API with isolated state. The [deployment smoke test](docs/platform.md#verify-the-running-stack) checks the running Compose stack.

| Area | Source | Guide |
| --- | --- | --- |
| API and clinician interface | [main.py](main.py), [dashboard.py](dashboard.py), [ui](ui/) | [Native setup](docs/native.md) |
| Authentication and access | [oidc](oidc/), [clinician_auth.py](clinician_auth.py), [emergency_cases.py](emergency_cases.py), [emergency_tokens.py](emergency_tokens.py) | [Registry](docs/registry.md) |
| Synthetic data and provider services | [patient_generation](patient_generation/), [providers](providers/) | [Fixtures and topology](docs/providers.md) |
| Identity and evidence | [fingerprints](fingerprints/), [clinical](clinical/) | [FHIR validation](docs/clinical-validation.md) |
| Audit and review | [audit](audit/), [patients](patients/), [risk](risk/) | [Operator guide](docs/operations.md) |
| Deployment | [deployment](deployment/), [compose.yaml](compose.yaml) | [Docker Compose](docs/platform.md) |
| Tests and research | [tests](tests/), [evaluation](evaluation/) | [Experiments and results](docs/evaluation.md) |
