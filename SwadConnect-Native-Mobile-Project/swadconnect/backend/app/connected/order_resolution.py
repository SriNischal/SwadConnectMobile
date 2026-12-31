"""Reviewed post-acceptance cancellations and item-level remedies.

Claims do not create money movements. A distinct, explicitly approved and
submitted partial-refund record uses provider-verified evidence; ambiguous
submissions are GET-only reconciliation, never automatic retry.
"""
import uuid
from typing import Literal, Annotated
from fastapi import APIRouter, Depends, Query, Request, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .db import transaction, one, rows, insert, now, load, audit, notify
from .domain import order_by_id, event
from .security import actor
from .api import throttle
from .validation import fail, text, money
from .pagination import decode, page_result, MAX_BIGINT
from . import providers
from .payments import intent, require_mode, provider_id, provider_amount, provider_items

router=APIRouter(tags=["Advanced order resolution"],dependencies=[Depends(HTTPBearer(auto_error=False))])
CLAIM_WINDOW_MS=48*60*60*1000
P="/customer/operations"
A="/admin/order-resolution"
Kind=Literal["cancellation","missing_item","wrong_item","damaged_item","food_quality"]
CaseState=Literal["pending","rejected","cancelled","approved","closed_no_refund"]

class Claim(BaseModel):
    kind:Kind
    reason:str=Field(min_length=5,max_length=1000)
    request_key:str=Field(min_length=16,max_length=100)
    line_index:int|None=Field(default=None,ge=0,le=99,strict=True)
    quantity:int|None=Field(default=None,ge=1,le=99,strict=True)

class Decision(BaseModel):
    decision:Literal["reject","cancel","approve_partial","close_no_refund"]
    note:str=Field(min_length=5,max_length=1000)
    amount_paise:int|None=Field(default=None,gt=0,strict=True)
    no_pickup_confirmed:bool=False

class SubmitRefund(BaseModel):
    confirmation:Literal["SUBMIT PARTIAL REFUND"]

def case(db,cid,uid=None,lock=False):
    c=one(db,"SELECT * FROM customer_order_cases WHERE id=?"+(" FOR UPDATE" if lock else ""),(cid,))
    if not c or uid is not None and uid!=c["customer_id"]:fail("Order case not found",404)
    return c

def case_event(db,cid,state):
    db.execute("INSERT INTO customer_order_case_events(case_id,state,at) VALUES(?,?,?)",(cid,state,now()))

def public_case(db,c):
    r=one(db,"SELECT * FROM customer_partial_refunds WHERE case_id=?",(c["id"],))
    return dict(id=c["id"],orderId=c["order_id"],ticketId=c["ticket_id"],kind=c["kind"],reason=c["reason"],lineIndex=c["line_index"],
        quantity=c["quantity"],maximumPaise=c["maximum_paise"],status=c["status"],createdAt=c["created_at"],
        reviewNote=c["review_note"],reviewedAt=c["reviewed_at"],timeline=rows(db,"SELECT state,at FROM customer_order_case_events WHERE case_id=? ORDER BY id LIMIT 50",(c["id"],)),refund=(
            dict(id=r["id"],amountPaise=r["amount_paise"],status=r["status"],providerMode=r["provider_mode"],
                 providerRefundId=r["gateway_refund_id"],createdAt=r["created_at"],updatedAt=r["updated_at"]) if r else None))

def can_request_cancel(o):
    return o["status"] in ("accepted","ready") and o["rider_stage"] not in ("picked","atCust","done") and not o["pickup_confirmed_at"]

def item_cap(p,idx,qty):
    lines=p["lines"]
    if idx is None or qty is None or idx>=len(lines) or qty>lines[idx]["qty"]:fail("Select a valid ordered item and quantity")
    # Conservative item remedy: paid food subtotal net of allocated discounts;
    # excluding delivery fees, tax and tips. Integer floor avoids over-refunding.
    items=money(p["bill"]["items"])
    net=max(0,items-money(p["bill"]["discount"]))
    return money(lines[idx]["unit"])*qty*net//items if items>0 else 0

@router.post(P+"/orders/{order_id}/cases",status_code=201)
def open_case(order_id:int,body:Claim,request:Request):
    throttle(request,"order-resolution-open",12)
    reason=text(body.reason,1000,True)
    if len(reason)<5:fail("Describe the issue in at least five characters")
    with transaction(True) as db:
        u=actor(db,request,"customer");o=order_by_id(db,order_id,u,"customer")
        # Serialize concurrent claims for a particular order.
        db.execute("SELECT id FROM orders WHERE id=? FOR UPDATE",(o["id"],))
        old=one(db,"SELECT * FROM customer_order_cases WHERE customer_id=? AND request_key=?",(u["id"],body.request_key))
        if old:
            if (old["order_id"],old["kind"],old["reason"],old["line_index"],old["quantity"])!=(order_id,body.kind,reason,body.line_index,body.quantity):
                fail("Request reference already used for another case",409)
            return public_case(db,old)
        maximum=0
        if body.kind=="cancellation":
            if body.line_index is not None or body.quantity is not None:fail("Cancellation is for the order, not an item")
            if not can_request_cancel(o):fail("Cancellation review is only available before collection. Contact support.",409)
            if one(db,"SELECT 1 FROM customer_order_cases WHERE order_id=? AND kind='cancellation' AND status='pending'",(order_id,)):
                fail("A cancellation request is already under review",409)
        else:
            if o["status"]!="delivered" or not o["delivered_at"] or now()-o["delivered_at"]>CLAIM_WINDOW_MS:
                fail("Item claims require delivery within the last 48 hours. Contact support for exceptions.",409)
            p=load(o["payload"]);maximum=item_cap(p,body.line_index,body.quantity)
            used=one(db,"SELECT coalesce(sum(quantity),0) n FROM customer_order_cases WHERE order_id=? AND line_index=? AND status<>'rejected'",(order_id,body.line_index))["n"]
            if used+body.quantity>p["lines"][body.line_index]["qty"]:fail("Quantity already claimed for this item",409)
        tid=insert(db,"INSERT INTO tickets(user_id,order_id,subject,message,at) VALUES(?,?,?,?,?)",
            (u["id"],order_id,"Order cancellation review" if body.kind=="cancellation" else "Order item claim",reason,now()))
        cid=insert(db,"""INSERT INTO customer_order_cases(order_id,customer_id,ticket_id,kind,request_key,line_index,quantity,maximum_paise,reason,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",(order_id,u["id"],tid,body.kind,body.request_key,body.line_index,body.quantity,maximum,reason,now()))
        from .fraud_rules import claim_created
        claim_created(db,u["id"],cid)
        case_event(db,cid,"request_received")
        audit(db,u["id"],f"Opened order resolution case #{cid}")
        return public_case(db,case(db,cid))

def list_cases(db,uid,order_id,status,limit,cursor):
    where=["id<?"];args=[decode(cursor) or MAX_BIGINT]
    if uid is not None:where.append("customer_id=?");args.append(uid)
    if order_id is not None:where.append("order_id=?");args.append(order_id)
    if status:where.append("status=?");args.append(status)
    records=rows(db,"SELECT * FROM customer_order_cases WHERE "+" AND ".join(where)+" ORDER BY id DESC LIMIT ?",(*args,limit+1))
    return page_result(records,limit,lambda records:[public_case(db,r) for r in records],lambda r:str(r["id"]))

@router.get(P+"/cases")
def own_cases(request:Request,order_id:int|None=None,status:CaseState|None=None,limit:Annotated[int,Query(ge=1,le=25)]=15,cursor:Annotated[str|None,Query(max_length=19)]=None):
    with transaction() as db:
        u=actor(db,request,"customer")
        if order_id is not None:order_by_id(db,order_id,u,"customer")
        return list_cases(db,u["id"],order_id,status,limit,cursor)

@router.get(P+"/cases/{case_id}")
def own_case(case_id:int,request:Request):
    with transaction() as db:
        u=actor(db,request,"customer");return public_case(db,case(db,case_id,u["id"]))

@router.get(A+"/cases")
def admin_cases(request:Request,order_id:int|None=None,status:CaseState|None=None,limit:Annotated[int,Query(ge=1,le=25)]=15,cursor:Annotated[str|None,Query(max_length=19)]=None):
    with transaction() as db:
        actor(db,request,"admin");return list_cases(db,None,order_id,status,limit,cursor)

@router.post(A+"/cases/{case_id}/review")
def review(case_id:int,body:Decision,request:Request):
    throttle(request,"order-resolution-review",15)
    note=text(body.note,1000,True)
    if len(note)<5:fail("Enter a review note")
    with transaction(True) as db:
        u=actor(db,request,"admin");c=case(db,case_id,lock=True)
        if c["status"]!="pending":fail("Case already reviewed. Refresh the list.",409)
        o=one(db,"SELECT * FROM orders WHERE id=? FOR UPDATE",(c["order_id"],))
        if body.decision!="approve_partial" and body.amount_paise is not None:fail("Refund amount is only for partial approval")
        if body.decision=="reject":status="rejected"
        elif body.decision=="close_no_refund":status="closed_no_refund"
        elif body.decision=="cancel":
            if c["kind"]!="cancellation" or not can_request_cancel(o) or not body.no_pickup_confirmed:
                fail("Cannot cancel: verify restaurant/rider have not handed over food",409)
            db.execute("UPDATE orders SET reason=? WHERE id=?",("Approved customer cancellation request",o["id"]))
            event(db,o,"cancelled",u)
            owner=one(db,"SELECT owner_id FROM restaurants WHERE id=?",(o["restaurant_id"],))
            if owner:notify(db,owner["owner_id"],"Order cancelled",f"Order #{o['id']} cancellation approved.")
            if o["rider_id"]:notify(db,o["rider_id"],"Delivery cancelled",f"Order #{o['id']} cancellation approved.")
            status="cancelled"
        else:
            amount=body.amount_paise
            if c["kind"]=="cancellation" or o["status"]!="delivered" or not amount or amount>c["maximum_paise"]:fail("Amount exceeds the eligible item remedy",409)
            p=one(db,"SELECT * FROM payment_intents WHERE order_id=? AND customer_id=? FOR UPDATE",(o["id"],c["customer_id"]))
            if not p or p["status"]!="completed" or not p["gateway_payment_id"] or p["refund_id"] or p["provider_mode"] not in ("test","live"):
                fail("No eligible captured online payment. COD and legacy payments need separate support review.",409)
            reserved=one(db,"SELECT coalesce(sum(amount_paise),0) n FROM customer_partial_refunds WHERE payment_id=? AND status<>'withdrawn'",(p["id"],))["n"]
            if reserved+amount>=p["amount"]:fail("Combined remedies must remain below the original payment total",409)
            db.execute("""INSERT INTO customer_partial_refunds(id,case_id,payment_id,amount_paise,provider_mode,created_at,updated_at)
                 VALUES(?,?,?,?,?,?,?)""",(uuid.uuid4().hex,c["id"],p["id"],amount,p["provider_mode"],now(),now()))
            status="approved"
        db.execute("UPDATE customer_order_cases SET status=?,review_note=?,reviewed_by=?,reviewed_at=? WHERE id=?",(status,note,u["id"],now(),c["id"]))
        # Keep approved refund ticket open until provider confirms processed.
        db.execute("UPDATE tickets SET status=?,reply=? WHERE id=?",("open" if status=="approved" else "resolved",note,c["ticket_id"]))
        notify(db,c["customer_id"],"Order case update",f"Your case #{c['id']} is {status.replace('_',' ')}. Check order support.")
        case_event(db,case_id,status)
        audit(db,u["id"],f"Order resolution case #{c['id']} reviewed: {status}")
        return public_case(db,case(db,case_id))

def partial_result(db,rid):
    r=one(db,"SELECT * FROM customer_partial_refunds WHERE id=?",(rid,))
    if not r:fail("Partial refund not found",404)
    return public_case(db,case(db,r["case_id"]))

def check_partial_reference(p,r,ref):
    require_mode(p)
    rid=provider_id(ref.get("id"),"rfnd")
    if r["provider_mode"]!=p["provider_mode"] or ref.get("payment_id")!=p["gateway_payment_id"] or not provider_amount(ref,r["amount_paise"],p["currency"]) or ref.get("receipt")!=r["id"]:
        fail("Refund reference, amount or receipt mismatch; manual review required",409)
    if r["gateway_refund_id"] and r["gateway_refund_id"]!=rid:fail("Refund reference changed",409)
    if ref.get("status") not in ("processed","pending","failed"):fail("Unrecognized provider refund status",502)
    return rid

def update_partial(p,r,ref):
    rid=check_partial_reference(p,r,ref);state=ref["status"]
    with transaction(True) as db:
        latest=one(db,"SELECT * FROM customer_partial_refunds WHERE id=? FOR UPDATE",(r["id"],))
        if not latest or latest["status"] in ("approved","withdrawn"):fail("No authorized refund submission",409)
        check_partial_reference(p,latest,ref)
        if latest["status"]=="processed" or latest["status"]=="failed" and state=="pending":return partial_result(db,r["id"])
        changed=latest["status"]!=state
        db.execute("UPDATE customer_partial_refunds SET status=?,gateway_refund_id=?,updated_at=?,next_check_at=? WHERE id=?",(state,rid,now(),now()+300000,r["id"]))
        if changed:
            case_event(db,r["case_id"],"refund_"+state)
            c=case(db,r["case_id"])
            if state=="processed":
                db.execute("UPDATE tickets SET status='resolved',reply=? WHERE id=?",("Provider confirmed partial refund.",c["ticket_id"]))
                from .growth import reverse_rewards
                reverse_rewards(db,c["order_id"],"Confirmed partial refund",restore=False)
            notify(db,c["customer_id"],"Partial refund update",f"Refund for case #{c['id']}: {state}. Check order support.")
        return partial_result(db,r["id"])

def reconcile_partial(p,r):
    require_mode(p)
    payid=provider_id(p["gateway_payment_id"],"pay")
    if r["gateway_refund_id"]:
        ref=providers.razorpay("/payments/"+payid+"/refunds/"+provider_id(r["gateway_refund_id"],"rfnd"))
        return update_partial(p,r,ref)
    matches=[v for v in provider_items(providers.razorpay("/payments/"+payid+"/refunds?count=100")) if v.get("receipt")==r["id"]]
    if len(matches)==1:return update_partial(p,r,matches[0])
    if len(matches)>1:fail("Multiple provider matches; manual investigation required",409)
    with transaction() as db:return partial_result(db,r["id"])

@router.post(A+"/cases/{case_id}/refund/submit")
def submit_partial(case_id:int,body:SubmitRefund,request:Request):
    throttle(request,"partial-refund-submit",6)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=case(db,case_id,lock=True)
        r=one(db,"SELECT * FROM customer_partial_refunds WHERE case_id=? FOR UPDATE",(case_id,))
        if not r or r["status"]!="approved":fail("Only an approved, unsubmitted refund can be sent; reconcile existing submissions",409)
        p=intent(db,r["payment_id"],lock=True);require_mode(p)
        if p["provider_mode"]!=r["provider_mode"] or p["status"]!="completed" or p["refund_id"]:fail("Payment no longer eligible",409)
        if one(db,"SELECT 1 FROM customer_partial_refunds WHERE payment_id=? AND status IN ('submitting','pending','review','failed')",(p["id"],)):
            fail("Resolve earlier refund submissions first",409)
        from .fraud_rules import guard
        guard(db,"user",c["customer_id"],"discretionary_refund")
        prior=rows(db,"SELECT * FROM customer_partial_refunds WHERE payment_id=? AND status='processed'",(p["id"],))
        db.execute("UPDATE customer_partial_refunds SET status='submitting',updated_at=?,next_check_at=? WHERE id=?",(now(),now()+120000,r["id"]))
        case_event(db,case_id,"refund_submitting")
        audit(db,u["id"],f"Submitted reviewed partial refund for case #{case_id}")
    try:
        payid=provider_id(p["gateway_payment_id"],"pay")
        payment=providers.razorpay("/payments/"+payid)
        existing=provider_items(providers.razorpay("/payments/"+payid+"/refunds?count=100"))
        expected={v["gateway_refund_id"]:v for v in prior}
        if len(existing)!=len(prior) or {v.get("id") for v in existing}!=set(expected):fail("Unrecognized provider refunds; review required",409)
        for ref in existing:
            check_partial_reference(p,expected[ref["id"]],ref)
            if ref["status"]!="processed":fail("Previous refund not confirmed",409)
        total=sum(v["amount_paise"] for v in prior)
        if payment.get("id")!=payid or payment.get("order_id")!=p["gateway_order_id"] or payment.get("status")!="captured" or not provider_amount(payment,p["amount"],p["currency"]) or payment.get("amount_refunded")!=total or total+r["amount_paise"]>=p["amount"]:
            fail("Provider payment cannot safely be partially refunded",409)
        ref=providers.razorpay("/payments/"+payid+"/refund",{"amount":r["amount_paise"],"receipt":r["id"],"notes":{"swad_case":str(case_id)}})
        return update_partial(p,r,ref)
    except Exception:
        with transaction(True) as db:
            if db.execute("UPDATE customer_partial_refunds SET status='review',updated_at=? WHERE id=? AND status='submitting'",(now(),r["id"])).rowcount:
                case_event(db,case_id,"refund_review")
        # A transport failure may mean the refund succeeded. Never resend.
        raise

class WithdrawRefund(BaseModel):
    note:str=Field(min_length=5,max_length=1000)

@router.post(A+"/cases/{case_id}/refund/withdraw")
def withdraw_unsubmitted(case_id:int,body:WithdrawRefund,request:Request):
    throttle(request,"partial-refund-withdraw",10)
    note=text(body.note,1000,True)
    if len(note)<5:fail("Enter a withdrawal note")
    with transaction(True) as db:
        u=actor(db,request,"admin");c=case(db,case_id,lock=True)
        r=one(db,"SELECT * FROM customer_partial_refunds WHERE case_id=? FOR UPDATE",(case_id,))
        if not r or r["status"]!="approved":fail("Only an unsubmitted refund can be withdrawn",409)
        db.execute("UPDATE customer_partial_refunds SET status='withdrawn',updated_at=? WHERE id=?",(now(),r["id"]))
        db.execute("UPDATE customer_order_cases SET status='closed_no_refund',review_note=?,reviewed_by=?,reviewed_at=? WHERE id=?",(note,u["id"],now(),case_id))
        db.execute("UPDATE tickets SET status='resolved',reply=? WHERE id=?",(note,c["ticket_id"]))
        case_event(db,case_id,"refund_withdrawn")
        notify(db,c["customer_id"],"Order case update",f"Refund approval for case #{case_id} was withdrawn before submission. Check order support.")
        audit(db,u["id"],f"Withdrew unsubmitted partial refund for case #{case_id}")
        return public_case(db,case(db,case_id))

@router.post(A+"/cases/{case_id}/refund/reconcile")
def reconcile_route(case_id:int,request:Request):
    throttle(request,"partial-refund-reconcile",15)
    with transaction() as db:
        actor(db,request,"admin")
        r=one(db,"SELECT * FROM customer_partial_refunds WHERE case_id=?",(case_id,))
        if not r or r["status"] in ("approved","withdrawn"):fail("No submitted refund to reconcile",409)
        p=intent(db,r["payment_id"])
    return reconcile_partial(p,r)

def handle_partial_webhook(p,ref):
    """True only for a matching, locally submitted partial refund."""
    with transaction() as db:
        r=one(db,"SELECT * FROM customer_partial_refunds WHERE payment_id=? AND (id=? OR gateway_refund_id=?)",(p["id"],ref.get("receipt"),ref.get("id")))
    if not r:return False
    update_partial(p,r,ref)
    return True

def reconcile_partial_due(t=None):
    from .task_worker import job_transaction
    t=now() if t is None else t
    mode=providers.razorpay_mode()
    if not mode:return False
    with job_transaction() as db:
        r=one(db,"""WITH candidate AS (SELECT id FROM customer_partial_refunds WHERE provider_mode=? AND status IN ('submitting','pending','review') AND next_check_at<=? ORDER BY next_check_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
          UPDATE customer_partial_refunds r SET next_check_at=? FROM candidate c WHERE r.id=c.id RETURNING r.*""",(mode,t,t+300000))
        p=intent(db,r["payment_id"]) if r else None
    if not r:return False
    try:reconcile_partial(p,r)
    except Exception:
        # Never retry money movement in background. Preserve state and retry GET evidence later.
        return True
    return True
