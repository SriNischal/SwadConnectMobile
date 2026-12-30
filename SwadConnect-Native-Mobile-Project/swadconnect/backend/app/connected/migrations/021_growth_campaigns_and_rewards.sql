-- Additive campaign rules; legacy coupons and earned points retain their original terms.
ALTER TABLE platform_coupons ADD COLUMN restaurant_id BIGINT REFERENCES restaurants(id);
ALTER TABLE platform_coupons ADD COLUMN city_key TEXT NOT NULL DEFAULT '';
ALTER TABLE platform_coupons ADD COLUMN area_key TEXT NOT NULL DEFAULT '';
ALTER TABLE platform_coupons ADD COLUMN per_customer_limit BIGINT CHECK(per_customer_limit>0);
ALTER TABLE platform_coupons ADD COLUMN cap_paise BIGINT CHECK(cap_paise>0);
ALTER TABLE platform_coupons ADD COLUMN budget_paise BIGINT CHECK(budget_paise>0);
ALTER TABLE platform_coupons ADD COLUMN created_by BIGINT REFERENCES users(id);
ALTER TABLE coupon_redemptions ADD COLUMN discount_paise BIGINT CHECK(discount_paise>=0);
CREATE INDEX growth_coupon_scope ON platform_coupons(restaurant_id,code);
CREATE INDEX growth_coupon_usage ON coupon_redemptions(code,order_id);
CREATE INDEX growth_referrer ON reward_referrals(inviter_id,invitee_id);
ALTER TABLE reward_ledger ADD COLUMN expires_at BIGINT;
ALTER TABLE reward_ledger ADD COLUMN reversed_at BIGINT;
ALTER TABLE reward_ledger ADD COLUMN reversal_reason TEXT;
CREATE TABLE growth_reward_policy (
 id INTEGER PRIMARY KEY CHECK(id=1), redemption_enabled BOOLEAN NOT NULL DEFAULT FALSE,
 delivery_points INTEGER NOT NULL DEFAULT 10 CHECK(delivery_points BETWEEN 0 AND 1000),
 referral_points INTEGER NOT NULL DEFAULT 25 CHECK(referral_points BETWEEN 0 AND 1000),
 expiry_days INTEGER NOT NULL DEFAULT 180 CHECK(expiry_days BETWEEN 1 AND 3650),
 referral_min_paise BIGINT NOT NULL DEFAULT 0 CHECK(referral_min_paise>=0),
 referral_cap INTEGER NOT NULL DEFAULT 25 CHECK(referral_cap BETWEEN 1 AND 1000),
 min_redeem INTEGER NOT NULL DEFAULT 10 CHECK(min_redeem>0),
 max_redeem INTEGER NOT NULL DEFAULT 100 CHECK(max_redeem>=min_redeem),
 paise_per_point INTEGER NOT NULL DEFAULT 100 CHECK(paise_per_point BETWEEN 1 AND 1000),
 min_cart_paise BIGINT NOT NULL DEFAULT 19900 CHECK(min_cart_paise>=0),
 max_discount_percent INTEGER NOT NULL DEFAULT 20 CHECK(max_discount_percent BETWEEN 1 AND 100),
 updated_at BIGINT NOT NULL DEFAULT 0, updated_by BIGINT REFERENCES users(id)
);
INSERT INTO growth_reward_policy(id) VALUES(1);
CREATE TABLE growth_reward_spends (
 order_id BIGINT PRIMARY KEY REFERENCES orders(id), user_id BIGINT NOT NULL REFERENCES users(id),
 points BIGINT NOT NULL CHECK(points>0), discount_paise BIGINT NOT NULL CHECK(discount_paise>0),
 created_at BIGINT NOT NULL, released_at BIGINT
);
CREATE INDEX growth_reward_spends_user ON growth_reward_spends(user_id,order_id DESC);
CREATE TABLE growth_reward_allocations (
 order_id BIGINT NOT NULL REFERENCES growth_reward_spends(order_id),
 ledger_id BIGINT NOT NULL REFERENCES reward_ledger(id),
 points BIGINT NOT NULL CHECK(points>0), PRIMARY KEY(order_id,ledger_id)
);
CREATE INDEX growth_reward_allocations_ledger ON growth_reward_allocations(ledger_id,order_id);
CREATE INDEX growth_reward_earned_time ON reward_ledger(created_at);
CREATE INDEX growth_reward_spent_time ON growth_reward_spends(created_at);
CREATE INDEX growth_referral_time ON reward_referrals(created_at);
