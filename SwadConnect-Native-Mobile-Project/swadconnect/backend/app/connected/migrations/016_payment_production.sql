-- Existing intents have unknown gateway mode. Never process them using live credentials automatically.
ALTER TABLE payment_intents ADD COLUMN provider_mode TEXT NOT NULL DEFAULT 'legacy' CHECK(provider_mode IN ('legacy','test','live'));
ALTER TABLE payment_intents ADD COLUMN fingerprint TEXT;
CREATE UNIQUE INDEX payment_active_cart ON payment_intents(customer_id,provider_mode,fingerprint)
 WHERE fingerprint IS NOT NULL AND status IN ('creating','creation_review','pending','captured_review');
ALTER TABLE payment_intents ADD COLUMN next_reconcile_at BIGINT NOT NULL DEFAULT 0;
CREATE INDEX payment_recovery_due ON payment_intents(provider_mode,next_reconcile_at,updated_at,id)
 WHERE status IN ('pending','refund_submitting','refund_pending','refund_review');
CREATE INDEX payment_customer_recent ON payment_intents(customer_id,created_at DESC,id DESC);
-- Keep only signed event references, never payment instrument data or raw webhook bodies.
CREATE TABLE payment_webhook_inbox (
 event_id TEXT PRIMARY KEY,
 provider_mode TEXT NOT NULL CHECK(provider_mode IN ('test','live')),
 kind TEXT NOT NULL,
 gateway_order_id TEXT,
 gateway_payment_id TEXT,
 refund_id TEXT,
 received_at BIGINT NOT NULL,
 available_at BIGINT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','done','dead')),
 lease_until BIGINT NOT NULL DEFAULT 0,
 lease_token TEXT,
 last_error TEXT
);
CREATE INDEX payment_inbox_due ON payment_webhook_inbox(provider_mode,available_at,event_id)
 WHERE status IN ('pending','running');
CREATE INDEX payment_inbox_oldest ON payment_webhook_inbox(received_at) WHERE status IN ('pending','running');
CREATE INDEX payment_inbox_mode_status ON payment_webhook_inbox(provider_mode,status);
ALTER TABLE payment_intents ADD COLUMN mobile_ticket_digest TEXT UNIQUE;
ALTER TABLE payment_intents ADD COLUMN mobile_ticket_until BIGINT;
-- Retries from a new tab may reuse the same provider order; preserve that mapping.
CREATE TABLE payment_checkout_aliases (
 customer_id BIGINT NOT NULL REFERENCES users(id),
 idempotency TEXT NOT NULL,
 payment_id TEXT NOT NULL REFERENCES payment_intents(id),
 PRIMARY KEY(customer_id,idempotency)
);
