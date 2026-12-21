ALTER TABLE accounts DROP CONSTRAINT accounts_role_check;
ALTER TABLE accounts ADD CONSTRAINT accounts_role_check
    CHECK (role IN ('doctor','super_admin','hospital'));
ALTER TABLE sessions ADD COLUMN session_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid();

ALTER TABLE cases
    ADD COLUMN originating_session uuid,
    ADD COLUMN review_until timestamptz NOT NULL DEFAULT now()+interval '5 minutes',
    ADD COLUMN decision text CHECK (decision IN ('approved','rejected')),
    ADD COLUMN reviewed_by text REFERENCES accounts,
    ADD COLUMN reviewed_at timestamptz,
    ADD COLUMN review_note text,
    ADD CONSTRAINT complete_decision CHECK (
        (decision IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL) OR
        (decision IS NOT NULL AND reviewed_by IS NOT NULL AND reviewed_by=hospital
        AND reviewed_at IS NOT NULL AND reviewed_at < review_until)),
    ADD CONSTRAINT approval_before_identification CHECK (
        patient IS NULL OR decision IS NOT DISTINCT FROM 'approved');
CREATE INDEX cases_waiting ON cases(hospital,review_until) WHERE decision IS NULL AND closed_at IS NULL;
CREATE INDEX cases_session ON cases(originating_session,opened_at);

CREATE VIEW case_status AS
SELECT c.id, c.doctor, c.hospital, c.scenario, c.justification, c.urgency,
       c.opened_at, c.review_until, c.reviewed_at, c.expires_at, c.closed_at,
       c.originating_session, c.review_note,
       CASE WHEN c.closed_at IS NOT NULL THEN 'closed'
            WHEN c.decision='rejected' THEN 'rejected'
            WHEN NOT EXISTS (SELECT FROM sessions s WHERE s.session_id=c.originating_session
                              AND s.account=c.doctor AND s.hospital=c.hospital
                              AND least(s.deadline,s.idle_until)>clock_timestamp()) THEN 'expired'
            WHEN c.decision='approved' AND c.expires_at>clock_timestamp() THEN 'approved'
            WHEN c.decision IS NULL AND c.review_until>clock_timestamp() THEN 'pending'
            ELSE 'expired' END AS status
FROM cases c;
GRANT SELECT ON case_status TO echias_app;
