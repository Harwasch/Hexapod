-- Bind one-use email changes to the original login and carry company
-- authentication through a second step. Store only digests of the handles.
CREATE TABLE email_change (
 digest text PRIMARY KEY,
 sid text NOT NULL REFERENCES "session" ON DELETE CASCADE,
 expires_at timestamptz NOT NULL
);
CREATE TABLE company_challenge (
 digest text PRIMARY KEY, provider text NOT NULL, expires_at timestamptz NOT NULL
);
CREATE INDEX company_expiry ON company_challenge(expires_at);
CREATE INDEX budget_expiry ON budget(starts);
GRANT SELECT,INSERT,DELETE ON email_change,company_challenge TO signin_runtime;
