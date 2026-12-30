-- Durable object-store mirror. PostgreSQL retains canonical bytes for safe rollback,
-- existing backups and fallbacks during S3 outages. No data is discarded.
ALTER TABLE catalogue_photos ADD COLUMN IF NOT EXISTS object_key TEXT;
CREATE INDEX IF NOT EXISTS catalogue_photos_pending_mirror
 ON catalogue_photos(created_at,id) WHERE object_key IS NULL;
CREATE TABLE IF NOT EXISTS media_object_deletes (
 object_key TEXT PRIMARY KEY
);
CREATE OR REPLACE FUNCTION swad_queue_media_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.object_key IS NOT NULL THEN
   INSERT INTO media_object_deletes(object_key) VALUES (OLD.object_key) ON CONFLICT DO NOTHING;
 END IF;
 RETURN OLD;
END $$;
CREATE TRIGGER swad_catalogue_media_delete AFTER DELETE ON catalogue_photos
 FOR EACH ROW EXECUTE FUNCTION swad_queue_media_delete();
-- Encrypted merchant verification documents use a different, never-public prefix.
ALTER TABLE restaurant_verification_documents ADD COLUMN IF NOT EXISTS object_key TEXT;
CREATE INDEX IF NOT EXISTS verification_pending_mirror
 ON restaurant_verification_documents(restaurant_id,kind) WHERE image_encrypted AND object_key IS NULL;
CREATE OR REPLACE FUNCTION swad_queue_verification_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN
   IF OLD.object_key IS NOT NULL THEN
     INSERT INTO media_object_deletes VALUES(OLD.object_key) ON CONFLICT DO NOTHING;
   END IF;
   RETURN OLD;
 END IF;
 IF OLD.version IS DISTINCT FROM NEW.version OR OLD.image IS DISTINCT FROM NEW.image OR OLD.image_encrypted IS DISTINCT FROM NEW.image_encrypted THEN
   IF OLD.object_key IS NOT NULL THEN
     INSERT INTO media_object_deletes VALUES(OLD.object_key) ON CONFLICT DO NOTHING;
   END IF;
   NEW.object_key=NULL;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER swad_verification_media_change BEFORE UPDATE OR DELETE ON restaurant_verification_documents
 FOR EACH ROW EXECUTE FUNCTION swad_queue_verification_delete();

-- Bound periodic telemetry and oldest-pending lookup as job history grows.
CREATE INDEX IF NOT EXISTS phase2_job_status ON background_jobs(status);
CREATE INDEX IF NOT EXISTS phase2_job_pending_age ON background_jobs(created_at) WHERE status IN ('pending','running');
