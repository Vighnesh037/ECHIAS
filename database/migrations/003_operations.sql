DELETE FROM challenges WHERE account IN (SELECT id FROM accounts WHERE role='doctor');
DELETE FROM login_state WHERE account IN (SELECT id FROM accounts WHERE role='doctor');
UPDATE accounts SET password_hash=NULL, otp_secret=NULL WHERE role='doctor';
ALTER TABLE accounts ADD CONSTRAINT doctor_registry_only
    CHECK (role <> 'doctor' OR (password_hash IS NULL AND otp_secret IS NULL));

-- Mirror a newly registered HPR identity for session and case foreign keys.
-- The application cannot choose a role or alter an existing account.
CREATE FUNCTION ensure_doctor(doctor_id text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.accounts(id, role) VALUES (doctor_id, 'doctor')
        ON CONFLICT (id) DO NOTHING;
    RETURN EXISTS (SELECT 1 FROM public.accounts WHERE id=doctor_id AND role='doctor');
END;
$$;
REVOKE ALL ON FUNCTION ensure_doctor(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ensure_doctor(text) TO echias_app;
