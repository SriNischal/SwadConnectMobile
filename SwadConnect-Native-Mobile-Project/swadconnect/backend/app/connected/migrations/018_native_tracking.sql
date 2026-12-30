-- Tracking-only capability: never store a raw bearer or account credential.
ALTER TABLE rider_tracking_sessions ADD COLUMN native_digest TEXT;
ALTER TABLE rider_tracking_sessions ADD COLUMN session_digest TEXT;
CREATE UNIQUE INDEX rider_tracking_native_digest ON rider_tracking_sessions(native_digest) WHERE native_digest IS NOT NULL;
CREATE INDEX rider_tracking_login_digest ON rider_tracking_sessions(session_digest) WHERE session_digest IS NOT NULL;
