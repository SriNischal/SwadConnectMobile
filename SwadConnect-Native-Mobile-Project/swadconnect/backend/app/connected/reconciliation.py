"""Read-only provider evidence collection. Never submits a capture, refund or order."""
from .db import transaction, rows, one, now
from . import providers
from .payments import provider_id
from fastapi import HTTPException

MINUTE=60_000
HOUR=60*MINUTE
REVIEW_STATES=("creating","creation_review","pending","captured_review","refund_required","refund_submitting","refund_pending","refund_review")

def observe(p):
    if p["status"].startswith("refund") or p["status"]=="captured_review":
        # An operator must resolve refund ambiguity or captured-but-invalid checkout.
        return ("refund_review" if p["status"].startswith("refund") else "already_associated",0,None,24*HOUR)
    if not p["gateway_order_id"]:return "creation_uncertain",0,None,24*HOUR
    if p["gateway_payment_id"]:return "already_associated",0,None,24*HOUR
    if not providers.razorpay_enabled():return "provider_unavailable",0,None,HOUR
    if p["provider_mode"]!= "legacy" and not providers.payment_mode_matches(p["provider_mode"]):return "provider_mode_mismatch",0,None,24*HOUR
    if p["provider_mode"]=="legacy" and providers.razorpay_mode()=="live":return "provider_mode_mismatch",0,None,24*HOUR
    try:
        gid=provider_id(p["gateway_order_id"],"order")
        result=providers.razorpay("/orders/"+gid+"/payments")
        items=result.get("items")
        if not isinstance(items,list) or any(not isinstance(x,dict) for x in items):
            return "mismatch",0,None,HOUR
        captures=[x for x in items if x.get("status")=="captured"]
        if len(captures)>1:return "multiple_captures",len(captures),None,HOUR
        if not captures or result.get("count",len(items))!=len(items):
            # An incomplete list is not proof that no funds were captured.
            return ("no_capture" if not captures and result.get("count",len(items))==len(items) else "mismatch"),0,None,HOUR
        x=captures[0];pid=provider_id(x.get("id"),"pay")
        if x.get("order_id")!=gid or x.get("amount")!=p["amount"] or x.get("currency")!=p["currency"]:
            return "mismatch",1,None,HOUR
        return "single_capture",1,pid,HOUR
    except (HTTPException,ValueError,TypeError,AttributeError):
        return "provider_unavailable",0,None,HOUR

def collect_batch(t=None,batch=5):
    """Bounded work per minute; no DB transaction during network requests.

    Concurrent observations are harmless reads; conditional update rejects stale intent
    snapshots and stale worker writes. No raw provider data or secrets are persisted.
    """
    t=now() if t is None else t
    with transaction() as db:
        candidates=rows(db,"""SELECT p.* FROM payment_intents p LEFT JOIN payment_reconciliation_observations q ON q.payment_id=p.id
          WHERE p.status=ANY(?) AND p.updated_at<=? AND
          (q.payment_id IS NULL OR q.next_check_at<=? OR q.observed_status<>p.status)
          ORDER BY coalesce(q.next_check_at,p.updated_at),p.id LIMIT ?""",(list(REVIEW_STATES),t-5*MINUTE,t,min(5,max(1,batch))))
    for p in candidates:
        outcome,count,gateway,delay=observe(p)
        if t-p["created_at"]>7*24*HOUR:delay=max(delay,24*HOUR)
        with transaction(True) as db:
            # Do not let a response from a previous payment state replace fresh evidence.
            latest=one(db,"SELECT * FROM payment_intents WHERE id=? FOR UPDATE",(p["id"],))
            if not latest or any(latest[k]!=p[k] for k in ("status","updated_at","gateway_order_id","gateway_payment_id","refund_id")):continue
            db.execute("""INSERT INTO payment_reconciliation_observations(payment_id,checked_at,next_check_at,outcome,captured_count,gateway_payment_id,observed_status)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(payment_id) DO UPDATE SET checked_at=excluded.checked_at,
                next_check_at=excluded.next_check_at,outcome=excluded.outcome,captured_count=excluded.captured_count,
                gateway_payment_id=excluded.gateway_payment_id,observed_status=excluded.observed_status
                WHERE payment_reconciliation_observations.checked_at<=excluded.checked_at""",
                (p["id"],t,t+delay,outcome,count,gateway,p["status"]))
    return len(candidates)
