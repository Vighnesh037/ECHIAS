-- A simulator sample number is independent of the patient's local or external ID.
CREATE TABLE scan_indices (
    scan_index integer PRIMARY KEY CHECK (scan_index BETWEEN 1 AND 1000),
    patient text UNIQUE NOT NULL REFERENCES patients(id)
);
-- Upgrade previously enrolled foundation fixtures, which used the numeric suffix.
INSERT INTO scan_indices(scan_index, patient)
SELECT right(id,6)::integer, id FROM patients
WHERE id ~ '^ABHA[0-9]{6}$' AND right(id,6) BETWEEN '000001' AND '001000';
GRANT SELECT ON scan_indices TO echias_app;
