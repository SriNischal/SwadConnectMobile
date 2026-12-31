"""Conservative, explainable fraud indicators, not a fraud verdict.

Only server-observed facts from authenticated and committed workflows. No raw
location, credentials, phone, address, bank/card numbers or user agent in evidence.
No automated account bans or cancellation of existing orders.
"""
import hashlib
import hmac
import os
from .db import now,one,rows,insert,dump,audit,notify
from .validation import fail,money

DAY=86_400_000
HOUR=3_600_000
MIN=60_000
# Deliberately private rule configuration; numeric scores are ordinal triage, not probabilities.
RULES={
 "signup_cluster":("account",45,"Registration cluster"),
 "failed_sign_in":("account",55,"Repeated sign-in failures"),
 "unusual_sign_in":("account",40,"Unusual sign-in"),
 "refresh_reuse":("account",85,"Session reuse detected"),
 "checkout_velocity":("order",55,"Repeated order creation"),
 "high_cod":("order",50,"Large cash-on-delivery order"),
 "customer_cancellations":("order",55,"Repeated customer cancellations"),
 "restaurant_rejections":("restaurant",55,"Repeated restaurant rejections"),
 "payment_velocity":("payment",65,"Repeated payment intent creation"),
 "provider_exception":("payment",80,"Payment provider requires reconciliation"),
 "promotion_velocity":("promotion",55,"Repeated discount redemption"),
 "referral_cluster":("promotion",60,"Referral registration cluster"),
 "refund_velocity":("refund",65,"Repeated refund or item claims"),
 "review_cluster":("restaurant",50,"Repeated reviews for the same restaurant"),
 "handover_failures":("delivery",80,"Repeated invalid delivery code"),
 "gps_jump":("delivery",65,"Inconsistent delivery location"),
 "cash_reference_reuse":("payout",80,"Repeated COD receipt reference"),
 "payout_velocity":("payout",65,"Repeated payout batch creation"),
 "large_payout":("payout",60,"Large payout batch"),
 "payout_exception":("payout",85,"Payout provider exception"),
 "manual_review":("manual",50,"Manual investigation"),
 "user_report":("report",0,"Safety report (reporter, not accused)"),
}
def enabled():
    return os.getenv("SWAD_FRAUD_MONITORING","true").lower() not in ("false","0","no")

def case_event(db,cid,action,actor=None,note=""):
    db.execute("INSERT INTO fraud_case_events(case_id,action,actor_id,note,at) VALUES(?,?,?,?,?)",(cid,action,actor,note,now()))

def record(db,kind,pid,role,rule,source,evidence,*,bucket=None,force=False):
    """Stable source identity avoids duplicate evidence on idempotent actions.
    New evidence reopens a closed assessment; its earlier decision remains in the timeline.
    """
    if not force and not enabled():return None
    t=now();cat,score,_=RULES[rule];bucket=t//DAY if bucket is None else bucket
    created=one(db,"""INSERT INTO fraud_cases(subject_type,subject_id,subject_role,rule,category,score,bucket,first_at,last_at)
        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(subject_type,subject_id,rule,bucket) DO NOTHING RETURNING id""",
        (kind,pid,role,rule,cat,score,bucket,t,t))
    c=one(db,"SELECT * FROM fraud_cases WHERE subject_type=? AND subject_id=? AND rule=? AND bucket=? FOR UPDATE",(kind,pid,rule,bucket))
    if not c:return None
    signal=one(db,"""INSERT INTO fraud_signals(case_id,source_ref,at,evidence) VALUES(?,?,?,?)
        ON CONFLICT(case_id,source_ref) DO NOTHING RETURNING id""",(c["id"],source,t,dump(evidence)))
    if signal:
        reopened=c["status"] in ("cleared","confirmed")
        db.execute("""UPDATE fraud_cases SET evidence_count=evidence_count+1,last_at=?,version=version+1,
                  status=?,reviewer_id=?,reviewed_at=?,review_note=? WHERE id=?""",
                  (t,"open" if reopened else c["status"],None if reopened else c["reviewer_id"],
                   None if reopened else c["reviewed_at"],"" if reopened else c["review_note"],c["id"]))
        if created:case_event(db,c["id"],"opened")
        elif reopened:case_event(db,c["id"],"reopened_new_evidence")
    return c["id"]

def user_signal(db,uid,rule,source,evidence):
    if not enabled():return
    u=one(db,"SELECT role FROM users WHERE id=?",(uid,))
    if u:return record(db,"user",uid,u["role"],rule,source,evidence)

def restaurant_signal(db,rid,rule,source,evidence):
    return record(db,"restaurant",rid,"restaurant",rule,source,evidence)

def held(db,kind,pid,scope,t=None):
    return bool(one(db,"SELECT 1 FROM fraud_holds WHERE subject_type=? AND subject_id=? AND scope=? AND released_at IS NULL AND expires_at>? LIMIT 1",(kind,pid,scope,now() if t is None else t)))

def guard(db,kind,pid,scope):
    # Explicit restrictions remain effective even when observation is disabled.
    if held(db,kind,pid,scope):fail("This action is temporarily under safety review. Contact SwadConnect support.",409)

def checkout_guard(db,uid,rid,body):
    guard(db,"user",uid,"checkout")
    guard(db,"restaurant",rid,"checkout")
    if body.get("coupon") or body.get("reward_points"):guard(db,"user",uid,"promotion")

def payout_held(db,kind,pid):
    return held(db,"restaurant" if kind=="restaurant" else "user",pid,"payout")

def payout_guard(db,kind,pid):
    if payout_held(db,kind,pid):fail("Payout is temporarily under safety review. Contact finance.",409)

def count_at_least(db,sql,args,n):
    # SQL text is selected only from application-owned constant queries.
    return len(rows(db,sql+" LIMIT ?",(*args,n)))>=n

def signup(db,u,request):
    if not enabled() or not request.client:return
    from .domain import handover_key
    import ipaddress
    try:peer=ipaddress.ip_address(request.client.host).compressed
    except ValueError:return # no trust in forwarded headers
    t=now();day=t//DAY
    digest=hmac.new(handover_key(),f"fraud-signup-v1:{day}:{peer}".encode(),hashlib.sha256).hexdigest()
    db.execute("INSERT INTO fraud_signup_buckets(user_id,peer_digest,day_bucket,created_at) VALUES(?,?,?,?) ON CONFLICT(user_id) DO NOTHING",(u["id"],digest,day,t))
    # Shared IP addresses can be legitimate; cluster is review-only.
    candidates=rows(db,"SELECT user_id FROM fraud_signup_buckets WHERE day_bucket=? AND peer_digest=? ORDER BY user_id LIMIT 5",(day,digest))
    if len(candidates)>=5:
        record(db,"user",u["id"],u["role"],"signup_cluster",f"signup:{u['id']}",{"minimumAccounts":5,"window":"same_day"})

def auth_event(db,uid,kind,sid):
    if not enabled():return
    if kind in ("sign_in_failed","mfa_failed") and count_at_least(db,"SELECT 1 FROM security_events WHERE user_id=? AND event IN ('sign_in_failed','mfa_failed') AND at>=?",(uid,now()-15*MIN),5):
        user_signal(db,uid,"failed_sign_in",f"security:{sid}",{"minimumFailures":5,"windowMinutes":15})
    elif kind=="unusual_sign_in":user_signal(db,uid,"unusual_sign_in",f"security:{sid}",{"signal":"unusual_sign_in"})
    elif kind=="refresh_reuse_revoked":user_signal(db,uid,"refresh_reuse",f"security:{sid}",{"signal":"refresh_token_reuse_revoked"})

def new_order(db,o,bill,discounted):
    if not enabled():return
    uid=o["customer_id"];oid=o["id"];rid=o["restaurant_id"];t=now()
    if count_at_least(db,"SELECT 1 FROM orders WHERE customer_id=? AND created_at>=?",(uid,t-30*MIN),5):
        user_signal(db,uid,"checkout_velocity",f"order:{oid}",{"minimumOrders":5,"windowMinutes":30})
    if bill.get("total") is not None and money(bill["total"])>=500_000 and o["payment"]=="cod":
        user_signal(db,uid,"high_cod",f"order:{oid}",{"amountPaise":money(bill["total"])})
    if discounted and count_at_least(db,"""SELECT 1 FROM orders WHERE customer_id=? AND created_at>=? AND status NOT IN ('cancelled','rejected')
            AND ((payload::jsonb->>'campaignCode') IS NOT NULL OR coalesce((payload::jsonb#>>'{bill,rewardPoints}')::numeric,0)>0)""",(uid,t-DAY),4):
        user_signal(db,uid,"promotion_velocity",f"order:{oid}",{"minimumRedemptions":4,"windowHours":24,"restaurantId":rid})

def transition(db,o,status,actor_role):
    if not enabled() or status==o["status"]:return
    oid=o["id"];t=now()
    if status=="cancelled" and actor_role=="customer" and count_at_least(db,"""SELECT 1 FROM orders q JOIN order_events e ON e.order_id=q.id
       WHERE q.customer_id=? AND q.status='cancelled' AND e.status='cancelled' AND e.actor_id=q.customer_id AND e.at>=?""",(o["customer_id"],t-DAY),4):
        user_signal(db,o["customer_id"],"customer_cancellations",f"order:{oid}",{"minimumCancellations":4,"windowHours":24})
    if status=="rejected" and actor_role=="partner" and count_at_least(db,"""SELECT 1 FROM orders WHERE restaurant_id=? AND status='rejected' AND created_at>=?""",(o["restaurant_id"],t-DAY),5):
        restaurant_signal(db,o["restaurant_id"],"restaurant_rejections",f"order:{oid}",{"minimumRejections":5,"windowHours":24})

def payment_created(db,uid,pid):
    if enabled() and count_at_least(db,"SELECT 1 FROM payment_intents WHERE customer_id=? AND created_at>=?",(uid,now()-15*MIN),5):
        user_signal(db,uid,"payment_velocity",f"payment:{pid}",{"minimumIntents":5,"windowMinutes":15})

def payment_issue(db,uid,pid,issue):
    user_signal(db,uid,"provider_exception",f"payment:{pid}:{issue}",{"condition":issue})

def claim_created(db,uid,cid):
    if enabled() and count_at_least(db,"SELECT 1 FROM customer_order_cases WHERE customer_id=? AND created_at>=?",(uid,now()-7*DAY),3):
        user_signal(db,uid,"refund_velocity",f"claim:{cid}",{"minimumClaims":3,"windowDays":7})

def referral_created(db,inviter,invitee):
    if enabled() and count_at_least(db,"SELECT 1 FROM reward_referrals WHERE inviter_id=? AND created_at>=?",(inviter,now()-DAY),5):
        user_signal(db,inviter,"referral_cluster",f"referral:{invitee}",{"minimumLinks":5,"windowHours":24})

def rating_created(db,o):
    if not enabled():return
    # Authentic delivered-order ratings are permitted; clusters are only context for review.
    if count_at_least(db,"""SELECT 1 FROM orders q JOIN ratings r ON r.order_id=q.id WHERE q.customer_id=? AND q.restaurant_id=? AND q.delivered_at>=?""",
       (o["customer_id"],o["restaurant_id"],now()-7*DAY),4):
        restaurant_signal(db,o["restaurant_id"],"review_cluster",f"rating:{o['id']}",{"minimumRatingsFromOneCustomer":4,"windowDays":7})

def handover_failed(db,o,uid,count):
    if count>=5:user_signal(db,uid,"handover_failures",f"handover:{o['id']}:{now()//(5*MIN)}",{"orderId":o["id"],"lockoutTriggered":True})

def location_sample(db,body,o,last,t,observed):
    if not enabled() or not last or last["rider_id"]!=o["rider_id"] or max(body.accuracy,last["accuracy"])>100:return
    dt=min(t-last["recorded_at"],observed-last["observed_at"])
    if not 2000<=dt<=120000:return
    from .domain import distance
    km=distance({"lat":last["lat"],"lng":last["lng"]},{"lat":body.lat,"lng":body.lng})
    if km is None:return
    # Conservative bound using reported accuracy and both elapsed clocks; no coordinate storage.
    adjusted=max(0,km-(body.accuracy+last["accuracy"])/1000)
    if adjusted>=1 and adjusted/(dt/3600000)>180:
        user_signal(db,o["rider_id"],"gps_jump",f"gps:{o['id']}:{t//MIN}",{"orderId":o["id"],"condition":"implausible_displacement","accuracyQualified":True})

def cash_receipt(db,uid,did,ref):
    if enabled() and one(db,"SELECT 1 FROM cash_deposits WHERE id<>? AND upper(trim(reference))=upper(trim(?)) LIMIT 1",(did,ref)):
        user_signal(db,uid,"cash_reference_reuse",f"cash:{did}",{"receiptId":did,"condition":"duplicate_reference"})

def batch_created(db,bid,kind,pid,amount):
    if not enabled():return
    typ="restaurant" if kind=="restaurant" else "user";role="restaurant" if kind=="restaurant" else "rider"
    if amount>=2_500_000:record(db,typ,pid,role,"large_payout",f"batch:{bid}",{"amountPaise":amount})
    if count_at_least(db,"SELECT 1 FROM finance_batches WHERE payee_type=? AND payee_id=? AND created_at>=?",(kind,pid,now()-DAY),4):
        record(db,typ,pid,role,"payout_velocity",f"batch:{bid}",{"minimumBatches":4,"windowHours":24})

def payout_issue(db,a,issue):
    if not enabled():return
    b=one(db,"SELECT payee_type,payee_id FROM finance_batches WHERE id=?",(a["batch_id"],))
    if b:
        kind=b["payee_type"];record(db,"restaurant" if kind=="restaurant" else "user",b["payee_id"],"restaurant" if kind=="restaurant" else "rider","payout_exception",f"attempt:{a['id']}:{issue}",{"batchId":a["batch_id"],"condition":issue})

def expire():
    # Derived expiry is authoritative even if the worker is down. Bounded housekeeping.
    from .db import transaction
    with transaction(True) as db:
        t=now()
        for h in rows(db,"SELECT * FROM fraud_holds WHERE released_at IS NULL AND expires_at<=? ORDER BY expires_at,id LIMIT 100 FOR UPDATE SKIP LOCKED",(t,)):
            db.execute("UPDATE fraud_holds SET released_at=?,release_note='Expired automatically' WHERE id=?",(t,h["id"]))
            db.execute("UPDATE fraud_cases SET version=version+1 WHERE id=?",(h["case_id"],))
            case_event(db,h["case_id"],"hold_expired",note=h["scope"])
        db.execute("DELETE FROM fraud_signup_buckets WHERE user_id IN (SELECT user_id FROM fraud_signup_buckets WHERE created_at<? ORDER BY created_at LIMIT 500)",(t-2*DAY,))
