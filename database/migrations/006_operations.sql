-- A routing index only. Clinical contents remain in per-HIP bundles.
CREATE TABLE provider_documents (
    context_id text PRIMARY KEY,
    document_id text UNIQUE NOT NULL,
    patient text NOT NULL,
    hospital text NOT NULL REFERENCES accounts(id),
    doctor text NOT NULL REFERENCES accounts(id),
    hip_id text NOT NULL,
    local_patient_ref text NOT NULL,
    visit_date date NOT NULL,
    file text UNIQUE NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$')
);
CREATE INDEX provider_documents_patient ON provider_documents(patient,hospital,visit_date);
GRANT SELECT ON provider_documents TO echias_app;
