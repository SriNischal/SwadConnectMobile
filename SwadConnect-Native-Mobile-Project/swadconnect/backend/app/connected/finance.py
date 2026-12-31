"""Auditable, integer-paise payout accounting. No endpoint sends funds.

Delivered order snapshots are the authoritative base accruals. Independent
approved adjustments/credits and exclusive source reservations produce bounded,
immutable batch statements. External transfers are recorded only after review.
"""
import hashlib
import json
import os
import re
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field, StrictBool
from .db import transaction, rows, one, insert, load, dump, now, audit, notify
from .security import actor
from .api import throttle
from .domain import settlement_for, own_restaurant, restaurant
from .pagination import page_result, decode, MAX_BIGINT, Cursor
from .validation import money, text, fail

router=APIRouter(tags=["Earnings and payout accounting"],dependencies=[Depends(HTTPBearer(auto_error=False))])
A="/admin/finance"
Payee=Literal["restaurant","rider"]
QueryId=Annotated[int,Query(ge=1,le=2**53-1)]
Id=Annotated[int,Field(ge=1,le=2**53-1,strict=True)]
Paise=Annotated[int,Field(ge=1,le=100_000_000,strict=True)]
BATCH_MAX=200
HOLD_MS=48*3600000

def environment():
    return "production" if os.getenv("SWAD_ENVIRONMENT")=="production" else "qa"

def recipient(db,kind,pid):
    if kind=="restaurant":
        r=restaurant(db,pid)
        eligible=r["status"]=="approved" and not one(db,"SELECT blocked FROM users WHERE id=?",(r["owner_id"],))["blocked"]
        if eligible:
            from .partner_ops import enforce_document_review
            try:enforce_document_review(db,r)
            except HTTPException:eligible=False
        return {"name":load(r["profile"])["name"],"userId":r["owner_id"],"eligible":eligible}
    r=one(db,"SELECT u.id,u.name,u.blocked,r.* FROM users u JOIN rider_profiles r ON r.user_id=u.id WHERE u.id=? AND u.role='rider'",(pid,))
    if not r:fail("Rider not found",404)
    eligible=r["kyc"]=="verified" and not r["blocked"]
    if eligible:
        from .kyc import require_approved
        try:require_approved(db,r)
        except HTTPException:eligible=False
    return {"name":r["name"],"userId":pid,"eligible":eligible}

def base_line(o,kind):
    p=load(o["payload"])
    if kind=="restaurant":
        s=settlement_for(o)
        detail={k+"Paise":money(s[k]) for k in ("gross","commission","gst","net")}
        amount=detail["netPaise"];key=f"r:{o['id']}"
        detail["commissionRate"]=p["commission"];detail["commissionTaxRate"]=p["commissionGst"]
    else:
        pay=p["riderPay"]
        detail={k+"Paise":money(pay[v]) for k,v in (("base","b"),("distance","d"),("peak","p"),("tip","tip"),("total","t"))}
        amount=detail["totalPaise"];key=f"d:{o['id']}"
    detail.update({"payment":p["payment"],"deliveredAt":o["delivered_at"]})
    return dict(key=key,kind="order",orderId=o["id"],amountPaise=amount,detail=detail)

# Eligibility predicates are kept server-side and applied before LIMIT.
# A verified COD receipt must be allocated to the specific order. Customer
# claims hold restaurant accruals only; a rider's pay is not a food-quality debit.
def eligible_sql(kind,ignore_batch=None):
    prefix="r:" if kind=="restaurant" else "d:"
    column="restaurant_id" if kind=="restaurant" else "rider_id"
    env=environment()
    claim_clause=f""" AND NOT EXISTS(SELECT 1 FROM customer_order_cases c LEFT JOIN customer_partial_refunds f ON f.case_id=c.id
        LEFT JOIN finance_refund_allocations a ON a.refund_id=f.id AND a.environment='{env}'
        WHERE c.order_id=o.id AND (c.status='pending' OR f.status IN ('approved','submitting','pending','review','failed') OR (f.status='processed' AND a.refund_id IS NULL)))""" if kind=="restaurant" else ""
    mode="live" if environment()=="production" else "test"
    reservation="(x.batch_id IS NULL OR x.batch_id<>?)" if ignore_batch is not None else "TRUE"
    return f"""SELECT o.* FROM orders o WHERE o.{column}=? AND o.status='delivered' AND o.delivered_at>0 AND o.delivered_at<=?
      AND NOT EXISTS(SELECT 1 FROM settlements s WHERE s.key='{prefix}'||o.id::text)
      AND NOT EXISTS(SELECT 1 FROM finance_source_reservations x WHERE x.source_key='{prefix}'||o.id::text AND {reservation})
      AND ((o.payload::jsonb->>'payment'='online' AND EXISTS(SELECT 1 FROM payment_intents p WHERE p.order_id=o.id AND p.status='completed'
           AND p.gateway_payment_id IS NOT NULL AND p.provider_mode='{mode}'))
        OR (o.payload::jsonb->>'payment'='cod' AND coalesce((SELECT sum(a.amount_paise) FROM finance_cod_allocations a WHERE a.order_id=o.id AND a.environment='{env}'),0)
                              =round((o.payload::jsonb#>>'{{bill,total}}')::numeric*100)))"""+claim_clause

def adjust_lines(db,kind,pid,cutoff,ignore_batch=None):
    reserved="(x.batch_id IS NULL OR x.batch_id<>?)" if ignore_batch is not None else "TRUE"
    args=(pid,cutoff,*((ignore_batch,) if ignore_batch is not None else ()),BATCH_MAX+1)
    if kind=="restaurant":
        recs=rows(db,f"""SELECT a.* FROM finance_refund_allocations a WHERE a.restaurant_id=? AND a.allocated_at<=? AND a.environment='{environment()}' AND a.merchant_paise>0
        AND NOT EXISTS(SELECT 1 FROM finance_source_reservations x WHERE x.source_key='a:'||a.refund_id AND {reserved})
        ORDER BY a.allocated_at,a.refund_id LIMIT ?""",args)
        return [dict(key="a:"+r["refund_id"],kind="refund_adjustment",orderId=r["order_id"],amountPaise=-r["merchant_paise"],
          detail={"refundPaise":r["refund_paise"],"merchantPaise":r["merchant_paise"],"platformPaise":r["refund_paise"]-r["merchant_paise"],"note":r["note"],"allocatedAt":r["allocated_at"]}) for r in recs]
    recs=rows(db,f"""SELECT i.* FROM finance_incentive_credits i WHERE i.rider_id=? AND i.created_at<=? AND i.environment='{environment()}'
      AND NOT EXISTS(SELECT 1 FROM finance_source_reservations x WHERE x.source_key='i:'||i.id::text AND {reserved})
      ORDER BY i.id LIMIT ?""",args)
    return [dict(key=f"i:{r['id']}",kind="incentive",orderId=None,amountPaise=r["amount_paise"],detail={"reference":r["reference"],"note":r["note"],"createdAt":r["created_at"]}) for r in recs]

def selection(db,kind,pid,cutoff,ignore_batch=None):
    payee=recipient(db,kind,pid)
    if cutoff>now():fail("Cutoff cannot be in the future")
    adjustments=adjust_lines(db,kind,pid,now() if kind=="restaurant" else cutoff,ignore_batch)
    if kind=="restaurant" and len(adjustments)>BATCH_MAX:
        # Never leave outstanding negative adjustments outside a positive payout.
        fail("Too many unbatched refund deductions. Finance reconciliation is required.",409)
    remaining=max(0,BATCH_MAX-min(len(adjustments),BATCH_MAX))
    recs=rows(db,eligible_sql(kind,ignore_batch)+" ORDER BY o.delivered_at,o.id LIMIT ?",
              (pid,cutoff-HOLD_MS,*((ignore_batch,) if ignore_batch is not None else ()),remaining+1))
    lines=adjustments[:BATCH_MAX]+[base_line(o,kind) for o in recs[:remaining]]
    lines=[l for l in lines if l["amountPaise"]]
    amount=sum(l["amountPaise"] for l in lines)
    fingerprint=hashlib.sha256(json.dumps(lines,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"payeeType":kind,"payeeId":pid,"payeeName":payee["name"],"recipientEligible":payee["eligible"],"environment":environment(),
            "cutoffAt":cutoff,"holdHours":48,"amountPaise":amount,"fingerprint":fingerprint,"lines":lines,"moreAvailable":len(recs)>remaining or len(adjustments)>BATCH_MAX}

def batch_row(db,bid,lock=False):
    b=one(db,"SELECT * FROM finance_batches WHERE id=?"+(" FOR UPDATE" if lock else ""),(bid,))
    if not b or b["environment"]!=environment():fail("Payout batch not found",404)
    return b

def batch_view(db,b,include_lines=False):
    p=recipient(db,b["payee_type"],b["payee_id"])
    result={k:b[v] for k,v in (("id","id"),("payeeType","payee_type"),("payeeId","payee_id"),("status","status"),("environment","environment"),("amountPaise","amount_paise"),("cutoffAt","cutoff_at"),("createdAt","created_at"),("reviewedAt","reviewed_at"),("reviewNote","review_note"),("paidAt","paid_at"),("transferReference","transfer_reference"))}
    result["payeeName"]=p["name"]
    a=one(db,"SELECT state,mode,provider_status,utr,issue,updated_at FROM payout_attempts WHERE batch_id=? ORDER BY id DESC LIMIT 1",(b["id"],))
    if a:result["payout"]={"state":a["state"],"mode":a["mode"],"providerStatus":a["provider_status"],"reference":a["utr"],"requiresReview":bool(a["issue"]),"updatedAt":a["updated_at"]}

    if include_lines:
        result["lines"]=[dict(key=x["source_key"],kind=x["kind"],orderId=x["order_id"],amountPaise=x["amount_paise"],detail=load(x["detail"])) for x in rows(db,"SELECT * FROM finance_batch_lines WHERE batch_id=? ORDER BY source_key",(b["id"],))]
        if b["status"]=="approved":
            try:
                fresh=selection(db,b["payee_type"],b["payee_id"],b["cutoff_at"],b["id"])
                result["reviewRequired"]=not fresh["recipientEligible"] or {l["key"]:l["amountPaise"] for l in result["lines"]}!={l["key"]:l["amountPaise"] for l in fresh["lines"]}
            except HTTPException:result["reviewRequired"]=True
    return result

class BatchCreate(BaseModel):
    payee_type:Payee
    payee_id:Id
    cutoff_at:Id
    expected_paise:Paise
    fingerprint:str=Field(pattern=r"^[a-f0-9]{64}$")
    request_key:str=Field(min_length=16,max_length=100)
class Review(BaseModel):
    decision:Literal["approve","cancel"]
    note:str=Field(min_length=5,max_length=500)
    no_transfer_sent:StrictBool=False
class Paid(BaseModel):
    amount_paise:Paise
    transfer_reference:str=Field(min_length=5,max_length=100)
    confirmation:Literal["VERIFIED EXTERNAL TRANSFER"]
    transferred_despite_change:StrictBool=False
class RefundAllocation(BaseModel):
    merchant_paise:int=Field(ge=0,le=100_000_000,strict=True)
    note:str=Field(min_length=5,max_length=500)
class Incentive(BaseModel):
    rider_id:Id
    reference:str=Field(min_length=5,max_length=100)
    amount_paise:Paise
    note:str=Field(min_length=5,max_length=500)
class CodAllocation(BaseModel):
    order_id:Id
    deposit_id:Id
    amount_paise:Paise

@router.get(A+"/payees")
def payees(request:Request,payee_type:Payee,q:Annotated[str|None,Query(max_length=80)]=None,cursor:Cursor=None,limit:Annotated[int,Query(ge=1,le=50)]=20):
    with transaction() as db:
        actor(db,request,"admin")
        if payee_type=="restaurant":
            sql="SELECT id,profile::jsonb->>'name' name,status state FROM restaurants WHERE id>?"
            search="position(? IN lower(profile::jsonb->>'name'))>0 OR id::text=?"
        else:
            sql="SELECT u.id,u.name,r.kyc state FROM users u JOIN rider_profiles r ON r.user_id=u.id WHERE u.role='rider' AND u.id>?"
            search="position(? IN lower(u.name))>0 OR u.id::text=?"
        args=[decode(cursor) or 0]
        if q and q.strip():sql+=" AND ("+search+")";args.extend([q.strip().lower(),q.strip()])
        rs=rows(db,sql+" ORDER BY id LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda rs:rs,lambda r:str(r["id"]))

@router.get(A+"/preview")
def preview(request:Request,payee_type:Payee,payee_id:QueryId,cutoff_at:QueryId|None=None):
    with transaction() as db:
        actor(db,request,"admin")
        return selection(db,payee_type,payee_id,cutoff_at if cutoff_at is not None else now())

@router.post(A+"/batches",status_code=201)
def create_batch(body:BatchCreate,request:Request):
    throttle(request,"finance-batch-create",12)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        old=one(db,"SELECT * FROM finance_batches WHERE request_key=?",(body.request_key,))
        if old:
            if (old["payee_type"],old["payee_id"],old["cutoff_at"],old["amount_paise"],old["fingerprint"],old["environment"])!=(body.payee_type,body.payee_id,body.cutoff_at,body.expected_paise,body.fingerprint,environment()):fail("Request key already used",409)
            return batch_view(db,old,True)
        x=selection(db,body.payee_type,body.payee_id,body.cutoff_at)
        if not x["recipientEligible"]:fail("Recipient is not eligible for payout",409)
        if x["amountPaise"]<=0 or x["amountPaise"]!=body.expected_paise or x["fingerprint"]!=body.fingerprint:fail("Settlement changed; refresh preview",409)
        bid=reserve_batch(db,x,body.request_key,u["id"])
        return batch_view(db,batch_row(db,bid),True)

def reserve_batch(db,x,request_key,uid):
    if not x["recipientEligible"] or not 0<x["amountPaise"]<=100_000_000:fail("No eligible amount within payout limit",409)
    bid=insert(db,"""INSERT INTO finance_batches(payee_type,payee_id,request_key,fingerprint,environment,amount_paise,cutoff_at,created_at,created_by)
        VALUES(?,?,?,?,?,?,?,?,?)""",(x["payeeType"],x["payeeId"],request_key,x["fingerprint"],x["environment"],x["amountPaise"],x["cutoffAt"],now(),uid))
    for l in x["lines"]:
        db.execute("INSERT INTO finance_source_reservations(source_key,batch_id) VALUES(?,?)",(l["key"],bid))
        db.execute("INSERT INTO finance_batch_lines VALUES(?,?,?,?,?,?)",(bid,l["key"],l["kind"],l["orderId"],l["amountPaise"],dump(l["detail"])))
    from .fraud_rules import batch_created
    batch_created(db,bid,x["payeeType"],x["payeeId"],x["amountPaise"])
    audit(db,uid,f"Finance batch #{bid} created")
    return bid

def list_batches(db,kind=None,pid=None,status=None,cursor=None,limit=20):
    sql="SELECT * FROM finance_batches WHERE id<? AND environment=?";args=[decode(cursor) or MAX_BIGINT,environment()]
    if kind is not None:sql+=" AND payee_type=?";args.append(kind)
    if pid is not None:sql+=" AND payee_id=?";args.append(pid)
    if status is not None:sql+=" AND status=?";args.append(status)
    rs=rows(db,sql+" ORDER BY id DESC LIMIT ?",(*args,limit+1))
    return page_result(rs,limit,lambda rs:[batch_view(db,b) for b in rs],lambda b:str(b["id"]))

@router.get(A+"/batches")
def admin_batches(request:Request,payee_type:Payee|None=None,payee_id:QueryId|None=None,status:Literal["draft","approved","paid","cancelled"]|None=None,cursor:Cursor=None,limit:Annotated[int,Query(ge=1,le=40)]=20):
    with transaction() as db:
        actor(db,request,"admin");return list_batches(db,payee_type,payee_id,status,cursor,limit)

@router.get(A+"/batches/{bid}")
def admin_detail(bid:int,request:Request):
    with transaction() as db:
        actor(db,request,"admin");return batch_view(db,batch_row(db,bid),True)

@router.post(A+"/batches/{bid}/review")
def review_batch(bid:int,body:Review,request:Request):
    throttle(request,"finance-batch-review",15)
    note=text(body.note,500,True)
    if len(note)<5:fail("Enter review note")
    with transaction(True) as db:
        u=actor(db,request,"admin");b=batch_row(db,bid,True)
        if b["status"] not in ("draft","approved"):fail("Batch already closed",409)
        if b["environment"]!=environment():fail("Batch is from another environment",409)
        if body.decision=="cancel":
            attempt=one(db,"SELECT state,lease_until FROM payout_attempts WHERE batch_id=? ORDER BY id DESC LIMIT 1",(bid,))
            if attempt and (attempt["lease_until"]>now() or attempt["state"] not in ("failed","reversed","cancelled","rejected","blocked")):fail("Provider attempt must be definitively closed before cancelling",409)
            if not body.no_transfer_sent:fail("Confirm that no external transfer was initiated",409)
            db.execute("DELETE FROM finance_source_reservations WHERE batch_id=?",(bid,))
            status="cancelled"
        else:
            if b["status"]!="draft":fail("Batch is already approved",409)
            from .fraud_rules import payout_guard
            payout_guard(db,b["payee_type"],b["payee_id"])
            if environment()=="production" and b["created_by"]==u["id"]:fail("A different administrator must approve production payouts",409)
            # Re-evaluate all original lines against the original cutoff. New
            # negative adjustments since cutoff must not be silently left behind:
            # require all currently unreserved restaurant deductions before approval.
            fresh=selection(db,b["payee_type"],b["payee_id"],b["cutoff_at"],bid)
            original={r["source_key"]:r["amount_paise"] for r in rows(db,"SELECT source_key,amount_paise FROM finance_batch_lines WHERE batch_id=?",(bid,))}
            revised={l["key"]:l["amountPaise"] for l in fresh["lines"]}
            late=adjust_lines(db,b["payee_type"],b["payee_id"],now(),bid) if b["payee_type"]=="restaurant" else []
            if not fresh["recipientEligible"] or original!=revised or any(l["key"] not in original for l in late):fail("Eligibility or refund deductions changed. Cancel without transfer and recreate.",409)
            status="approved"
        db.execute("UPDATE finance_batches SET status=?,reviewed_at=?,reviewed_by=?,review_note=? WHERE id=?",(status,now(),u["id"],note,bid))
        audit(db,u["id"],f"Finance batch #{bid} {status}")
        return batch_view(db,batch_row(db,bid),True)

@router.post(A+"/batches/{bid}/record-transfer")
def record_transfer(bid:int,body:Paid,request:Request):
    throttle(request,"finance-transfer-record",10)
    # References are normalized to prevent case/whitespace duplicates.
    ref=text(body.transfer_reference,100,True).upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{4,99}",ref):fail("Use an external verified transfer reference")
    with transaction(True) as db:
        u=actor(db,request,"admin");b=batch_row(db,bid,True)
        if b["environment"]!=environment():fail("Batch is from a different environment",409)
        if one(db,"SELECT 1 FROM payout_attempts WHERE batch_id=?",(bid,)):fail("This batch is managed by the payout provider; use payout reconciliation",409)
        if b["status"]=="paid":
            if b["transfer_reference"]==ref and b["amount_paise"]==body.amount_paise:return batch_view(db,b,True)
            fail("Batch already reconciled",409)
        if b["status"]!="approved" or b["amount_paise"]!=body.amount_paise:fail("Approve batch and match exact verified amount",409)
        if batch_view(db,b,True).get("reviewRequired") and not body.transferred_despite_change:fail("Eligibility changed. Do not transfer; cancel and recreate unless funds already left the bank.",409)
        settle_verified(db,b,ref,u["id"],body.transferred_despite_change)
        return batch_view(db,batch_row(db,bid),True)

def settle_verified(db,b,ref,uid,changed=False):
    """Shared accounting close. Call only with locked approved batch and verified receipt."""
    bid=b["id"]
    if b["status"]!="approved":fail("Batch is not approved",409)
    if one(db,"SELECT 1 FROM finance_batches WHERE transfer_reference=?",(ref,)) or one(db,"SELECT 1 FROM settlements WHERE upper(trim(reference))=?",(ref,)):fail("Transfer reference already recorded",409)
    lines=rows(db,"SELECT * FROM finance_batch_lines WHERE batch_id=?",(bid,))
    if sum(l["amount_paise"] for l in lines)!=b["amount_paise"]:fail("Batch total mismatch",409)
    for l in lines:
        reservation=one(db,"SELECT batch_id FROM finance_source_reservations WHERE source_key=?",(l["source_key"],))
        if not reservation or reservation["batch_id"]!=bid:fail("Settlement reservation missing",409)
        if l["kind"]=="order":
            if one(db,"SELECT 1 FROM settlements WHERE key=?",(l["source_key"],)):fail("Order already has an external settlement",409)
            db.execute("INSERT INTO settlements(key,paid_at,actor_id,reference) VALUES(?,?,?,?)",(l["source_key"],now(),uid,ref))
    # Do not refuse recording an already-completed external transfer merely
    # because a later claim arose. Any later merchant debit remains a separate
    # carry-forward entry. This endpoint never calls a payout provider.
    db.execute("UPDATE finance_batches SET status='paid',paid_at=?,paid_by=?,transfer_reference=? WHERE id=?",(now(),uid,ref,bid))
    p=recipient(db,b["payee_type"],b["payee_id"])
    notify(db,p["userId"],"Payout recorded",f"Batch #{bid} transfer recorded ({b['environment']}). Review your statement.",push=False)
    audit(db,uid,f"Finance batch #{bid} external transfer recorded"+(" after eligibility changed" if changed else ""))

Limit=Annotated[int,Query(ge=1,le=50)]

def remaining_refund_cap(db,o,refund_paise):
    total=one(db,"SELECT coalesce(sum(merchant_paise),0)::bigint AS n FROM finance_refund_allocations WHERE order_id=?",(o["id"],))["n"]
    return max(0,min(refund_paise,base_line(o,"restaurant")["amountPaise"]-total))

@router.get(A+"/refunds")
def refunds(request:Request,allocation:Literal["pending","allocated"]="pending",cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        actor(db,request,"admin")
        rs=rows(db,"""SELECT f.id refund_id,f.amount_paise,c.id case_id,o.id order_id,o.restaurant_id,o.payload,
            a.merchant_paise,a.note,a.allocated_at FROM customer_partial_refunds f JOIN customer_order_cases c ON c.id=f.case_id
            JOIN orders o ON o.id=c.order_id LEFT JOIN finance_refund_allocations a ON a.refund_id=f.id
            WHERE f.status='processed' AND f.provider_mode=? AND o.status='delivered' AND c.id<? AND a.refund_id IS """+
            ("NULL" if allocation=="pending" else "NOT NULL")+" ORDER BY c.id DESC LIMIT ?",
            ("live" if environment()=="production" else "test",decode(cursor) or MAX_BIGINT,limit+1))
        def project(kept):
            return [dict(refundId=r["refund_id"],caseId=r["case_id"],orderId=r["order_id"],restaurantId=r["restaurant_id"],
                         refundPaise=r["amount_paise"],merchantPaise=r["merchant_paise"],note=r["note"],allocatedAt=r["allocated_at"],
                         maximumMerchantPaise=remaining_refund_cap(db,{"id":r["order_id"],"payload":r["payload"],"delivered_at":0},r["amount_paise"]) if r["merchant_paise"] is None else r["merchant_paise"]) for r in kept]
        return page_result(rs,limit,project,lambda r:str(r["case_id"]))

@router.post(A+"/refunds/{refund_id}/allocate")
def allocate_refund(refund_id:str,body:RefundAllocation,request:Request):
    throttle(request,"finance-refund-allocation",15)
    note=text(body.note,500,True)
    if len(note)<5:fail("Provide a refund allocation reason")
    with transaction(True) as db:
        u=actor(db,request,"admin")
        f=one(db,"""SELECT f.*,c.order_id FROM customer_partial_refunds f JOIN customer_order_cases c ON c.id=f.case_id
                    WHERE f.id=? FOR UPDATE OF f""",(refund_id,))
        if not f or f["status"]!="processed" or f["provider_mode"]!=("live" if environment()=="production" else "test"):fail("Processed refund not found",404)
        o=one(db,"SELECT * FROM orders WHERE id=? FOR UPDATE",(f["order_id"],))
        if o["status"]!="delivered":fail("Only delivered-order refund liability is allocated here",409)
        prior=one(db,"SELECT * FROM finance_refund_allocations WHERE refund_id=?",(refund_id,))
        if prior:
            if prior["merchant_paise"]!=body.merchant_paise or prior["note"]!=note:fail("Refund already allocated",409)
        else:
            if body.merchant_paise>remaining_refund_cap(db,o,f["amount_paise"]):fail("Merchant deduction exceeds remaining order entitlement",409)
            db.execute("""INSERT INTO finance_refund_allocations(environment,refund_id,restaurant_id,order_id,refund_paise,merchant_paise,note,allocated_at,allocated_by)
                       VALUES(?,?,?,?,?,?,?,?,?)""",(environment(),refund_id,o["restaurant_id"],o["id"],f["amount_paise"],body.merchant_paise,note,now(),u["id"]))
            audit(db,u["id"],f"Refund liability allocated for order #{o['id']}")
        return {"refundId":refund_id,"merchantPaise":body.merchant_paise,"platformPaise":f["amount_paise"]-body.merchant_paise}

@router.get(A+"/cod-deposits")
def cod_deposits(request:Request,rider_id:QueryId|None=None,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        actor(db,request,"admin")
        args=[decode(cursor) or MAX_BIGINT]
        where="d.id<? AND d.status='confirmed' AND d.cash_record_id IS NOT NULL"
        if rider_id is not None:where+=" AND d.rider_id=?";args.append(rider_id)
        rs=rows(db,f"""SELECT d.id,d.rider_id,d.reference,d.amount_paise,
              d.amount_paise-coalesce((SELECT sum(a.amount_paise)::bigint FROM finance_cod_allocations a WHERE a.deposit_id=d.id),0) remaining
              FROM cash_deposits d WHERE {where} ORDER BY d.id DESC LIMIT ?""",(*args,limit+1))
        return page_result(rs,limit,lambda kept:[dict(id=r["id"],riderId=r["rider_id"],reference=r["reference"],amountPaise=r["amount_paise"],remainingPaise=r["remaining"]) for r in kept],lambda r:str(r["id"]))

@router.get(A+"/cod-orders")
def cod_orders(request:Request,rider_id:QueryId|None=None,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        actor(db,request,"admin")
        args=[decode(cursor) or MAX_BIGINT]
        where="o.id<? AND o.status='delivered' AND o.rider_id IS NOT NULL AND o.payload::jsonb->>'payment'='cod'"
        if rider_id is not None:where+=" AND o.rider_id=?";args.append(rider_id)
        rs=rows(db,f"""SELECT o.id,o.rider_id,round((o.payload::jsonb#>>'{{bill,total}}')::numeric*100)::bigint amount,
             coalesce((SELECT sum(a.amount_paise)::bigint FROM finance_cod_allocations a WHERE a.order_id=o.id),0) allocated
             FROM orders o WHERE {where} ORDER BY o.id DESC LIMIT ?""",(*args,limit+1))
        return page_result(rs,limit,lambda kept:[dict(id=r["id"],riderId=r["rider_id"],amountPaise=r["amount"],remainingPaise=r["amount"]-r["allocated"]) for r in kept],lambda r:str(r["id"]))

@router.post(A+"/cod-allocations")
def allocate_cod(body:CodAllocation,request:Request):
    throttle(request,"finance-cod-allocation",20)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        o=one(db,"SELECT * FROM orders WHERE id=? FOR UPDATE",(body.order_id,))
        d=one(db,"SELECT * FROM cash_deposits WHERE id=? FOR UPDATE",(body.deposit_id,))
        if not o or not d:fail("Order or receipt not found",404)
        p=load(o["payload"])
        if o["status"]!="delivered" or p["payment"]!="cod" or o["rider_id"]!=d["rider_id"] or d["status"]!="confirmed" or not d["cash_record_id"]:fail("Match a delivered COD order with a confirmed receipt belonging to its rider",409)
        if one(db,"SELECT 1 FROM cash_deposits WHERE id<>? AND status='confirmed' AND upper(trim(reference))=upper(trim(?))",(d["id"],d["reference"])):fail("Duplicate confirmed receipt reference; reconcile independently",409)
        prior=one(db,"SELECT * FROM finance_cod_allocations WHERE order_id=? AND deposit_id=?",(body.order_id,body.deposit_id))
        if prior:
            if prior["amount_paise"]!=body.amount_paise or prior["environment"]!=environment():fail("Receipt already allocated to this order",409)
        else:
            order_sum=one(db,"SELECT coalesce(sum(amount_paise),0)::bigint n FROM finance_cod_allocations WHERE order_id=?",(body.order_id,))["n"]
            deposit_sum=one(db,"SELECT coalesce(sum(amount_paise),0)::bigint n FROM finance_cod_allocations WHERE deposit_id=?",(body.deposit_id,))["n"]
            if order_sum+body.amount_paise>money(p["bill"]["total"]) or deposit_sum+body.amount_paise>d["amount_paise"]:fail("Allocation exceeds outstanding order or receipt amount",409)
            db.execute("INSERT INTO finance_cod_allocations(environment,order_id,deposit_id,amount_paise,allocated_at,allocated_by) VALUES(?,?,?,?,?,?)",(environment(),body.order_id,body.deposit_id,body.amount_paise,now(),u["id"]))
            audit(db,u["id"],f"COD receipt #{body.deposit_id} allocated to order #{body.order_id}")
        return {"orderId":body.order_id,"depositId":body.deposit_id,"allocatedPaise":body.amount_paise}

@router.post(A+"/incentives",status_code=201)
def add_incentive(body:Incentive,request:Request):
    throttle(request,"finance-incentive",12)
    ref=text(body.reference,100,True).upper();note=text(body.note,500,True)
    if len(note)<5 or not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{4,99}",ref):fail("Enter a unique incentive reference and reason")
    with transaction(True) as db:
        u=actor(db,request,"admin")
        p=recipient(db,"rider",body.rider_id)
        if not p["eligible"]:fail("Rider must be verified and active",409)
        prior=one(db,"SELECT * FROM finance_incentive_credits WHERE rider_id=? AND reference=?",(body.rider_id,ref))
        if prior:
            if (prior["amount_paise"],prior["note"],prior["environment"])!=(body.amount_paise,note,environment()):fail("Incentive reference already used",409)
            iid=prior["id"]
        else:
            iid=insert(db,"INSERT INTO finance_incentive_credits(environment,rider_id,reference,amount_paise,note,created_at,approved_by) VALUES(?,?,?,?,?,?,?)",(environment(),body.rider_id,ref,body.amount_paise,note,now(),u["id"]))
            notify(db,body.rider_id,"Incentive approved","An incentive credit is available in your payout statement.",push=False)
            audit(db,u["id"],f"Rider incentive #{iid} approved")
        return {"id":iid,"riderId":body.rider_id,"amountPaise":body.amount_paise}

def incentive_page(db,pid,cursor,limit):
    sql="""SELECT i.*,b.status batch_status,b.id batch_id FROM finance_incentive_credits i LEFT JOIN finance_source_reservations x ON x.source_key='i:'||i.id::text
           LEFT JOIN finance_batches b ON b.id=x.batch_id WHERE i.environment=? AND i.id<?"""
    args=[environment(),decode(cursor) or MAX_BIGINT]
    if pid is not None:sql+=" AND i.rider_id=?";args.append(pid)
    rs=rows(db,sql+" ORDER BY i.id DESC LIMIT ?",(*args,limit+1))
    return page_result(rs,limit,lambda kept:[dict(id=r["id"],riderId=r["rider_id"],reference=r["reference"],amountPaise=r["amount_paise"],note=r["note"],createdAt=r["created_at"],status=r["batch_status"] or "available",batchId=r["batch_id"]) for r in kept],lambda r:str(r["id"]))

@router.get(A+"/incentives")
def admin_incentives(request:Request,rider_id:QueryId|None=None,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        actor(db,request,"admin");return incentive_page(db,rider_id,cursor,limit)

def statement_summary(db,kind,pid):
    try:x=selection(db,kind,pid,now())
    except HTTPException as exc:
        if exc.status_code!=409:raise
        x={"amountPaise":0,"moreAvailable":True,"recipientEligible":False,"manualReview":True}
    totals=one(db,"""SELECT coalesce(sum(amount_paise) FILTER(WHERE status='paid'),0)::bigint paid,
           coalesce(sum(amount_paise) FILTER(WHERE status IN ('draft','approved')),0)::bigint pending
           FROM finance_batches WHERE payee_type=? AND payee_id=? AND environment=?""",(kind,pid,environment()))
    return dict(nextBatchPaise=x["amountPaise"],moreAvailable=x["moreAvailable"],recipientEligible=x["recipientEligible"],holdHours=48,paidBatchPaise=totals["paid"],openBatchPaise=totals["pending"],environment=environment(),manualReview=x.get("manualReview",False))

def owner_detail(db,kind,pid,bid):
    b=batch_row(db,bid)
    if b["payee_type"]!=kind or b["payee_id"]!=pid:fail("Payout batch not found",404)
    return batch_view(db,b,True)

@router.get("/partner/finance/{rid}/summary")
def partner_summary(rid:int,request:Request):
    with transaction() as db:
        own_restaurant(db,actor(db,request,"partner"),rid);return statement_summary(db,"restaurant",rid)

@router.get("/partner/finance/{rid}/batches")
def partner_batches(rid:int,request:Request,cursor:Cursor=None,limit:Limit=20,status:Literal["draft","approved","paid","cancelled"]|None=None):
    with transaction() as db:
        own_restaurant(db,actor(db,request,"partner"),rid);return list_batches(db,"restaurant",rid,status,cursor,limit)

@router.get("/partner/finance/{rid}/batches/{bid}")
def partner_detail(rid:int,bid:int,request:Request):
    with transaction() as db:
        own_restaurant(db,actor(db,request,"partner"),rid);return owner_detail(db,"restaurant",rid,bid)

@router.get("/rider/finance/summary")
def rider_summary(request:Request):
    with transaction() as db:
        u=actor(db,request,"rider");return statement_summary(db,"rider",u["id"])

@router.get("/rider/finance/batches")
def rider_batches(request:Request,cursor:Cursor=None,limit:Limit=20,status:Literal["draft","approved","paid","cancelled"]|None=None):
    with transaction() as db:
        u=actor(db,request,"rider");return list_batches(db,"rider",u["id"],status,cursor,limit)

@router.get("/rider/finance/batches/{bid}")
def rider_detail(bid:int,request:Request):
    with transaction() as db:
        u=actor(db,request,"rider");return owner_detail(db,"rider",u["id"],bid)

@router.get("/rider/finance/incentives")
def rider_incentives(request:Request,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        u=actor(db,request,"rider");return incentive_page(db,u["id"],cursor,limit)
