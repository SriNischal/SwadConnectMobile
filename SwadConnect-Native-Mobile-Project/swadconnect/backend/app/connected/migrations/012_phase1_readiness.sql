-- Additive, preserves all existing zones, orders and provider state.
CREATE TABLE delivery_zone_boundaries (
 zone_id BIGINT PRIMARY KEY REFERENCES delivery_zones(id) ON DELETE CASCADE,
 points JSONB NOT NULL,
 boundary POLYGON NOT NULL,
 updated_at BIGINT NOT NULL,
 updated_by BIGINT NOT NULL REFERENCES users(id)
);
CREATE TRIGGER swad_boundary_changed AFTER INSERT OR UPDATE OR DELETE ON delivery_zone_boundaries
 FOR EACH STATEMENT EXECUTE FUNCTION swad_catalogue_signal();

CREATE INDEX phase1_dish_preview ON dishes(restaurant_id,id) WHERE deleted=0 AND data::jsonb->>'on'='true';
CREATE INDEX phase1_dish_keywords ON dishes USING GIN(to_tsvector('simple',coalesce(data::jsonb->>'n','')||' '||coalesce(data::jsonb->>'desc','')||' '||coalesce(data::jsonb->>'sec',''))) WHERE deleted=0;
CREATE INDEX phase1_rest_latitude ON restaurants(swad_city(profile::jsonb->>'city'),((profile::jsonb#>>'{coordinates,lat}')::double precision)) WHERE status='approved' AND accepting=1;
CREATE INDEX phase1_rest_keywords ON restaurants USING GIN(to_tsvector('simple',coalesce(profile::jsonb->>'name','')||' '||coalesce(profile::jsonb->>'cuisines',''))) WHERE status='approved';

-- Provider observations are evidence, not mutations of accounting/order state.
CREATE TABLE payment_reconciliation_observations (
 payment_id TEXT PRIMARY KEY REFERENCES payment_intents(id) ON DELETE CASCADE,
 checked_at BIGINT NOT NULL, next_check_at BIGINT NOT NULL,
 outcome TEXT NOT NULL CHECK(outcome IN ('creation_uncertain','no_capture','single_capture','multiple_captures','mismatch','provider_unavailable','already_associated','refund_review')),
 captured_count INTEGER NOT NULL DEFAULT 0 CHECK(captured_count>=0),
 gateway_payment_id TEXT,
 observed_status TEXT NOT NULL
);
CREATE INDEX phase1_reconciliation_due ON payment_reconciliation_observations(next_check_at,payment_id);
CREATE INDEX phase1_reconciliation_queue ON payment_reconciliation_observations(checked_at DESC,payment_id DESC);

-- Exact precomputed public rating count/sum, backfilled transactionally.
-- Existing FK prevents deleting rated orders; restaurant assignment is immutable
-- for live orders. Keep summary correct even if a rating changes order in SQL.
CREATE TABLE restaurant_rating_summary (
 restaurant_id BIGINT PRIMARY KEY REFERENCES restaurants(id) ON DELETE CASCADE,
 rating_count BIGINT NOT NULL CHECK(rating_count>=0),
 food_sum BIGINT NOT NULL CHECK(food_sum>=0)
);
LOCK TABLE ratings IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO restaurant_rating_summary
 SELECT o.restaurant_id,count(*),sum(a.food) FROM ratings a JOIN orders o ON o.id=a.order_id GROUP BY o.restaurant_id;
CREATE FUNCTION swad_rating_summary_update() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_rest bigint; new_rest bigint;
BEGIN
 IF TG_OP='UPDATE' AND OLD.order_id=NEW.order_id AND OLD.food=NEW.food THEN RETURN NEW; END IF;
 IF TG_OP IN ('DELETE','UPDATE') THEN
   SELECT restaurant_id INTO old_rest FROM orders WHERE id=OLD.order_id;
   UPDATE restaurant_rating_summary SET rating_count=rating_count-1,food_sum=food_sum-OLD.food WHERE restaurant_id=old_rest;
 END IF;
 IF TG_OP IN ('INSERT','UPDATE') THEN
   SELECT restaurant_id INTO new_rest FROM orders WHERE id=NEW.order_id;
   INSERT INTO restaurant_rating_summary VALUES(new_rest,1,NEW.food)
    ON CONFLICT(restaurant_id) DO UPDATE SET rating_count=restaurant_rating_summary.rating_count+1,food_sum=restaurant_rating_summary.food_sum+NEW.food;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER swad_rating_rollup AFTER INSERT OR UPDATE OR DELETE ON ratings FOR EACH ROW EXECUTE FUNCTION swad_rating_summary_update();
-- Direct maintenance reassignment of a rated order would invalidate summaries
-- and settlement evidence. Business workflows never move an order to another restaurant.
CREATE FUNCTION swad_rated_order_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.restaurant_id<>NEW.restaurant_id AND EXISTS(SELECT 1 FROM ratings WHERE order_id=OLD.id) THEN
   RAISE EXCEPTION 'Cannot reassign a rated order';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER swad_rated_order_immutable BEFORE UPDATE OF restaurant_id ON orders FOR EACH ROW EXECUTE FUNCTION swad_rated_order_immutable();
