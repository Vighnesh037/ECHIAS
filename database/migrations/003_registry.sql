-- Preserve the verified V2 payloads and the separate local and kit keys.
CREATE TABLE abha_profiles (
    patient text PRIMARY KEY REFERENCES patients(id),
    kit_patient_id text UNIQUE NOT NULL,
    abha_number text UNIQUE NOT NULL,
    profile jsonb NOT NULL CHECK (profile ? 'ABHANumber' AND profile->>'ABHANumber'=abha_number)
);
CREATE TABLE hfr_profiles (
    hospital text PRIMARY KEY REFERENCES hospitals(id),
    kit_facility_id text UNIQUE NOT NULL,
    facility_id text UNIQUE NOT NULL,
    hip_id text UNIQUE NOT NULL,
    profile jsonb NOT NULL CHECK (profile ? 'facilityId' AND profile->>'facilityId'=facility_id)
);
CREATE TABLE hpr_profiles (
    doctor text PRIMARY KEY REFERENCES doctors(id),
    kit_doctor_id text UNIQUE NOT NULL,
    hpid text UNIQUE NOT NULL,
    profile jsonb NOT NULL CHECK (profile ? 'hprIdNumber' AND profile->>'hprIdNumber'=hpid),
    registration jsonb NOT NULL
);
GRANT SELECT ON abha_profiles, hfr_profiles, hpr_profiles TO echias_app;
