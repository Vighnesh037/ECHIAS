FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
WORKDIR /app
COPY requirements.txt ./
RUN pip install --disable-pip-version-check --no-cache-dir -r requirements.txt
RUN useradd --create-home --uid 10001 echias && install -d -o echias -g echias /var/lib/echias-state /var/lib/echias-trust /var/lib/echias-registry
COPY main.py dashboard.py clinician_auth.py staff_registry.py identity.py emergency_cases.py emergency_store.py emergency_tokens.py fallback_policy.py federation_policy.py ./
COPY oidc/__init__.py oidc/auth.py oidc/
COPY audit/ audit/
COPY clinical/ clinical/
COPY deployment/ deployment/
COPY fingerprints/ fingerprints/
COPY patients/ patients/
COPY providers/ providers/
COPY risk/ risk/
COPY ui/ ui/
USER echias
CMD ["python", "-m", "deployment.service", "api"]
