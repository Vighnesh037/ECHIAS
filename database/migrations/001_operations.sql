CREATE TABLE accounts (
    id text PRIMARY KEY, role text NOT NULL CHECK (role IN ('doctor','super_admin')),
    password_hash text
);
CREATE TABLE cases (
    id uuid PRIMARY KEY, doctor text NOT NULL REFERENCES accounts, hospital text NOT NULL,
    patient text, scenario text NOT NULL, justification text NOT NULL, urgency text NOT NULL,
    opened_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
    expires_at timestamptz
);
CREATE TABLE events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, case_id uuid REFERENCES cases,
    actor text NOT NULL, action text NOT NULL, details jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE notifications (
    id uuid PRIMARY KEY, case_id uuid NOT NULL REFERENCES cases,
    disclosure bigint NOT NULL REFERENCES events, recipient text NOT NULL,
    status text NOT NULL DEFAULT 'pending', attempts integer NOT NULL DEFAULT 0,
    UNIQUE (disclosure, recipient)
);
CREATE TABLE test_scenarios (
    id integer PRIMARY KEY, scenario text NOT NULL, patient text NOT NULL,
    doctor text NOT NULL REFERENCES accounts, hospital text NOT NULL
);
GRANT SELECT ON accounts TO echias_app;
GRANT SELECT, INSERT, UPDATE ON cases, notifications TO echias_app;
GRANT SELECT, INSERT ON events TO echias_app;
