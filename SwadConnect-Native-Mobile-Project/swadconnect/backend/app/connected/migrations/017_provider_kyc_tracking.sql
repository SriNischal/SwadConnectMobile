ALTER TABLE otp_challenges ADD COLUMN auth_binding TEXT;
ALTER TABLE push_devices ADD COLUMN platform TEXT NOT NULL DEFAULT 'web' CHECK(platform IN ('web','android','ios'));
ALTER TABLE rider_locations ADD COLUMN observed_at BIGINT NOT NULL DEFAULT 0;
CREATE TABLE rider_tracking_sessions (
 order_id BIGINT PRIMARY KEY REFERENCES orders(id) ON DELETE CASCADE,
 rider_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 share_id TEXT NOT NULL,
 active BOOLEAN NOT NULL DEFAULT TRUE,
 started_at BIGINT NOT NULL,
 expires_at BIGINT NOT NULL
);
CREATE INDEX rider_tracking_sessions_expiry ON rider_tracking_sessions(expires_at);
CREATE OR REPLACE FUNCTION swad_end_tracking() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.rider_id IS DISTINCT FROM OLD.rider_id OR NEW.status IN ('cancelled','rejected','delivered') THEN
   DELETE FROM rider_locations WHERE order_id=NEW.id;
   UPDATE rider_tracking_sessions SET active=FALSE WHERE order_id=NEW.id;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER swad_end_tracking_on_order AFTER UPDATE OF rider_id,status ON orders FOR EACH ROW EXECUTE FUNCTION swad_end_tracking();
ALTER TABLE rider_verification_requests ADD COLUMN review_mode TEXT NOT NULL DEFAULT 'offline' CHECK(review_mode IN ('offline','document'));
CREATE TABLE rider_verification_documents (
 rider_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 kind TEXT NOT NULL CHECK(kind IN ('identity','driving_licence','vehicle_registration','insurance')),
 version INTEGER NOT NULL CHECK(version>0),
 identity_digest TEXT NOT NULL,
 image BYTEA NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),
 submitted_at BIGINT NOT NULL,
 reviewed_at BIGINT,
 reviewer_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
 review_note TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(rider_id,kind)
);
