-- Human response queue; defaults are calculated for both historical and new tickets.
-- No historical ticket data is overwritten or automatically resolved.
CREATE OR REPLACE FUNCTION swad_support_queue(subject text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
 SELECT CASE
   WHEN subject IN ('Payment or refund','Payment or cash issue','Payout issue','Banking onboarding') THEN 'finance'
   WHEN subject IN ('Order delayed','Order issue','Preparation delay','Pickup delay','Unable to locate customer','Delivery code issue','Pickup or delivery code issue','Cancellation help','Unable to receive order','Pre-pickup release request','Vehicle problem') THEN 'operations'
   WHEN subject IN ('Safety (non-urgent)','Rider behaviour') THEN 'safety_review'
   WHEN subject IN ('Account or approval','Verification') THEN 'onboarding'
   WHEN subject='Account deletion request' THEN 'privacy'
   ELSE 'customer_support'
 END
$$;
CREATE OR REPLACE FUNCTION swad_support_target(queue text) RETURNS BIGINT
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
 SELECT CASE queue WHEN 'safety_review' THEN 15 WHEN 'operations' THEN 30
 WHEN 'finance' THEN 240 WHEN 'onboarding' THEN 1440 WHEN 'privacy' THEN 1440 ELSE 120 END::bigint
$$;
CREATE TABLE support_triage (
 ticket_id BIGINT PRIMARY KEY REFERENCES tickets(id),
 queue TEXT NOT NULL CHECK(queue IN ('finance','operations','safety_review','onboarding','privacy','customer_support')),
 target_minutes INTEGER NOT NULL CHECK(target_minutes BETWEEN 5 AND 10080),
 note TEXT NOT NULL, updated_by BIGINT NOT NULL REFERENCES users(id), updated_at BIGINT NOT NULL
);
CREATE INDEX support_triage_queue ON support_triage(queue,ticket_id);
CREATE INDEX support_default_queue ON tickets(swad_support_queue(subject),id DESC) WHERE status='open';
CREATE INDEX support_waiting ON tickets(at,id) WHERE status='open' AND coalesce(reply,'')='';
