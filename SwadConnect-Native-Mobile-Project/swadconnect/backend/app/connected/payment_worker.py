"""Gateway GET-only recovery. No automatic capture calls or refund submissions.

Durable signed-reference inbox, leased work and authoritative DB state changes
only after authenticated provider evidence. Separate from read-only observations.
"""
import logging
import uuid
import time

from fastapi import HTTPException
from . import providers
from .db import now, one
from .task_worker import job_transaction
from .payments import (provider_id, finalize_capture, attach_gateway_order,
                       reconcile_capture, reconcile_refund, update_refund, require_mode)

log=logging.getLogger("swad.payment_worker")
LEASE=120_000
MAX_ATTEMPTS=12
MINUTE=60_000

def claim(t=None):
    t=now() if t is None else t
    mode=providers.razorpay_mode()
    if not mode:return None
    with job_transaction() as db:
        db.execute("""UPDATE payment_webhook_inbox SET status='dead',lease_token=NULL,last_error='lease_expired'
            WHERE provider_mode=? AND status='running' AND lease_until<=? AND attempts>=?""",(mode,t,MAX_ATTEMPTS))
        return one(db,"""WITH candidate AS (
          SELECT event_id FROM payment_webhook_inbox WHERE provider_mode=? AND
            ((status='pending' AND available_at<=?) OR (status='running' AND lease_until<=? AND attempts<?))
          ORDER BY available_at,event_id LIMIT 1 FOR UPDATE SKIP LOCKED)
          UPDATE payment_webhook_inbox w SET status='running',attempts=w.attempts+1,lease_token=?,lease_until=?
          FROM candidate c WHERE w.event_id=c.event_id RETURNING w.*""",(mode,t,t,MAX_ATTEMPTS,uuid.uuid4().hex,t+LEASE))

def finish(job,error=None,t=None):
    t=now() if t is None else t
    status="done" if error is None else "dead" if job["attempts"]>=MAX_ATTEMPTS else "pending"
    with job_transaction() as db:
        db.execute("""UPDATE payment_webhook_inbox SET status=?,available_at=?,last_error=?,lease_token=NULL,lease_until=0
            WHERE event_id=? AND status='running' AND lease_token=?""",
            (status,t+min(60*MINUTE,MINUTE*2**min(job["attempts"]-1,6)),error,job["event_id"],job["lease_token"]))

def handle(job):
    if job["provider_mode"]!=providers.razorpay_mode():raise HTTPException(409,"Gateway mode changed")
    payid=provider_id(job["gateway_payment_id"],"pay")
    if job["refund_id"]:
        with job_transaction() as db:
            p=one(db,"SELECT * FROM payment_intents WHERE gateway_payment_id=?",(payid,))
        if not p:
            # A refund might arrive before the capture is associated. Is it our order?
            payment=providers.razorpay("/payments/"+payid)
            gid=payment.get("order_id")
            if gid:
                with job_transaction() as db:
                    p=one(db,"SELECT * FROM payment_intents WHERE gateway_order_id=?",(gid,))
                if p:raise HTTPException(409,"Awaiting capture association")
            return
        require_mode(p)
        rid=provider_id(job["refund_id"],"rfnd")
        ref=providers.razorpay("/payments/"+payid+"/refunds/"+rid)
        if ref.get("id")!=rid:raise HTTPException(502,"Refund reference mismatch")
        from .order_resolution import handle_partial_webhook
        if not handle_partial_webhook(p,ref):update_refund(p,ref)
        return

    gid=provider_id(job["gateway_order_id"],"order")
    with job_transaction() as db:
        p=one(db,"SELECT * FROM payment_intents WHERE gateway_order_id=?",(gid,))
    if not p:
        # Map an event which arrived after an uncertain provider order creation.
        order=providers.razorpay("/orders/"+gid)
        receipt=order.get("receipt")
        if not isinstance(receipt,str) or len(receipt)>100:return
        with job_transaction() as db:
            p=one(db,"SELECT * FROM payment_intents WHERE id=?",(receipt,))
        if not p:return  # shared merchant account: unrelated event
        p=attach_gateway_order(p,gid)
    require_mode(p)
    payment=providers.razorpay("/payments/"+payid)
    if payment.get("id")!=payid or payment.get("order_id")!=gid:raise HTTPException(502,"Payment reference mismatch")
    # A failed attempt is not a failed order. A late captured event may supersede it.
    if payment.get("status")=="captured":
        finalize_capture(p["id"],payment)
    elif job["kind"] in ("payment.captured","order.paid"):
        # Provider may be eventually consistent or a refund happened outside SwadConnect.
        # Retain the evidence rather than treating an unexpected state as success.
        raise HTTPException(409,"Captured payment unavailable")

def run_once(t=None):
    job=claim(t)
    if not job:return False
    try:handle(job)
    except Exception as exc:
        log.warning("Payment event reconciliation requires retry (%s)",type(exc).__name__)
        finish(job,type(exc).__name__,t)
    else:finish(job,t=t)
    return True

def reconcile_due(t=None):
    """Claim one due intent, with a per-record cooldown across replicas.
    The separate evidence worker remains read-only. No new orders are charged here."""
    t=now() if t is None else t
    mode=providers.razorpay_mode()
    if not mode:return False
    modes=[mode]+(["legacy"] if mode=="test" else [])
    with job_transaction() as db:
        p=one(db,"""WITH candidate AS (
            SELECT id FROM payment_intents WHERE provider_mode=ANY(?) AND next_reconcile_at<=?
            AND updated_at<=? AND ((status='pending' AND gateway_order_id IS NOT NULL)
             OR (status IN ('refund_submitting','refund_pending','refund_review') AND gateway_payment_id IS NOT NULL))
            ORDER BY next_reconcile_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
            UPDATE payment_intents p SET next_reconcile_at=?
             FROM candidate c WHERE p.id=c.id RETURNING p.*""",(modes,t,t-MINUTE,t+5*MINUTE))
    if not p:return False
    try:
        if p["status"]=="pending":reconcile_capture(p)
        else:reconcile_refund(p)
    except Exception as exc:
        log.warning("Payment status recovery requires review (%s)",type(exc).__name__)
    if t-p["created_at"]>7*24*60*MINUTE:
        with job_transaction() as db:
            db.execute("UPDATE payment_intents SET next_reconcile_at=? WHERE id=? AND next_reconcile_at=?",(t+24*60*MINUTE,p["id"],t+5*MINUTE))
    return True


def loop(stop):
    # Provider network waits must not delay normal dispatch, stock, or maintenance.
    last_due=0
    while not stop.is_set():
        try:
            worked=run_once()
            if not stop.is_set() and time.monotonic()-last_due>=15:
                reconcile_due()
                from .order_resolution import reconcile_partial_due
                reconcile_partial_due()
                last_due=time.monotonic()
            stop.wait(.2 if worked else 2)
        except Exception as exc:
            log.warning("Payment worker temporarily unavailable (%s)",type(exc).__name__)
            stop.wait(5)
