CREATE TABLE hospitals (
    id text PRIMARY KEY, name text UNIQUE NOT NULL, valid_until date NOT NULL
);
CREATE TABLE doctors (
    id text PRIMARY KEY, name text NOT NULL, specialty text NOT NULL,
    suspended boolean NOT NULL, valid_until date NOT NULL
);
CREATE TABLE affiliations (
    doctor text REFERENCES doctors, hospital text REFERENCES hospitals,
    PRIMARY KEY (doctor, hospital)
);
CREATE TABLE patients (
    id text PRIMARY KEY, name text NOT NULL, dob date NOT NULL, phone text UNIQUE NOT NULL
);
CREATE TABLE biometrics (
    patient text REFERENCES patients, finger text, features double precision[] NOT NULL,
    PRIMARY KEY (patient, finger), CHECK (cardinality(features) = 16)
);
GRANT SELECT ON hospitals, doctors, affiliations, patients, biometrics TO echias_app;
