CREATE TABLE identification (
    case_id uuid PRIMARY KEY REFERENCES cases,
    pairing text UNIQUE,
    deadline timestamptz,
    candidate text,
    finger text,
    failures int NOT NULL DEFAULT 0 CHECK(failures BETWEEN 0 AND 3),
    outcome text NOT NULL DEFAULT 'waiting',
    method text CHECK(method IN ('dob','second_finger','hospital')),
    verified_at timestamptz,
    CHECK ((method IS NULL) = (verified_at IS NULL))
);
GRANT SELECT, INSERT, UPDATE ON identification TO echias_app;

CREATE FUNCTION discard_capture() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE identification SET pairing=NULL, candidate=NULL, finger=NULL WHERE case_id=NEW.id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER discard_on_close AFTER UPDATE OF closed_at ON cases
    FOR EACH ROW WHEN (NEW.closed_at IS NOT NULL) EXECUTE FUNCTION discard_capture();
