ALTER TABLE accounts ADD COLUMN otp_secret bytea;
CREATE TABLE login_state (
    account text PRIMARY KEY REFERENCES accounts,
    failures int NOT NULL DEFAULT 0,
    last_failure timestamptz,
    last_step bigint NOT NULL DEFAULT -1
);
INSERT INTO login_state(account) SELECT id FROM accounts;
CREATE TABLE challenges (
    digest text PRIMARY KEY, account text NOT NULL UNIQUE REFERENCES accounts,
    deadline timestamptz NOT NULL DEFAULT now() + interval '3 minutes'
);
CREATE TABLE sessions (
    digest text PRIMARY KEY, account text NOT NULL REFERENCES accounts, hospital text,
    deadline timestamptz NOT NULL DEFAULT now() + interval '8 hours',
    idle_until timestamptz NOT NULL DEFAULT now() + interval '15 minutes'
);
GRANT SELECT, UPDATE ON login_state TO echias_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON challenges, sessions TO echias_app;
