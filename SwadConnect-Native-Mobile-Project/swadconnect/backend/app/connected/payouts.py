"""Test payout orchestration: durable worker claims, immutable transfer identities,
provider observations, explicit recovery and independent statement reconciliation.
No live transfers, no synthetic provider success in RazorpayX mode.
"""
import json
import re
import uuid
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field, StrictBool
from . import finance as f, payout_gateway as gateway, providers
from .db import transaction, rows, one, insert, now, audit, notify
from .security import actor
from .api import throttle
from .pagination import page_result, decode, MAX_BIGINT, Cursor
from .validation import fail

router=APIRouter(tags=["Automated test payouts"],dependencies=[Depends(HTTPBearer(auto_error=False))])
A="/admin/payouts"
Mode=Literal["simulator","razorpay_test"]
DAY=86_400_000
MIN=60_000
LEASE=90_000
FINAL_FAILURE=("failed","cancelled","rejected","reversed","blocked")
STATES=("queued","submitting","pending","processed","failed","reversed","cancelled","rejected","review","blocked")

def qa():
    if f.environment()!="qa":fail("Automated payout operations are test-only",403)

def event(db,a,state,action,uid=None):
    db.execute("INSERT INTO payout_events(attempt_id,state,action,at,actor_id) VALUES(?,?,?,?,?)",(a,state,action,now(),uid))

def latest(db,bid):
    return one(db,"SELECT * FROM payout_attempts WHERE batch_id=? ORDER BY id DESC LIMIT 1",(bid,))

def view(a):
    return {k:a[v] for k,v in (
        ("id","id"),("batchId","batch_id"),("attempt","attempt_no"),("mode","mode"),("state","state"),
        ("amountPaise","amount_paise"),("providerId","provider_id"),("requestReference","reference_id"),("providerStatus","provider_status"),
        ("reference","utr"),("feePaise","fee_paise"),("taxPaise","tax_paise"),("createdAt","created_at"),
        ("updatedAt","updated_at"),("nextAt","next_at"),("sendCount","send_count"),("issue","issue"))}

def beneficiary_view(b):
    return dict(id=b["id"],payeeType=b["payee_type"],payeeId=b["payee_id"],mode=b["mode"],lastFour=b["last_four"],
                active=b["active"],verifiedAt=b["verified_at"],fundAccountId=b["fund_account_id"])

def schedule_view(s):
    return dict(id=s["id"],beneficiaryId=s["beneficiary_id"],intervalDays=s["interval_days"],minimumPaise=s["minimum_paise"],
                maximumPaise=s["maximum_paise"],autoSubmit=s["auto_submit"],enabled=s["enabled"],nextAt=s["next_at"],lastOutcome=s["last_outcome"])

def fresh(db,b):
    return not f.batch_view(db,b,True).get("reviewRequired",True)

class Beneficiary(BaseModel):
    payee_type:f.Payee
    payee_id:f.Id
    fund_account_id:str=Field(pattern=r"^fa_[A-Za-z0-9]{1,80}$")
    evidence_reference:str=Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{4,99}$")
    confirmation:Literal["VERIFIED PAYEE BANK OWNERSHIP"]

class Active(BaseModel):
    active:StrictBool
    confirmation:Literal["CONFIRM BENEFICIARY STATUS"]

class Schedule(BaseModel):
    interval_days:Literal[1,7,30]
    minimum_paise:f.Paise
    maximum_paise:f.Paise
    enabled:StrictBool
    auto_submit:StrictBool=False
    confirmation:Literal["CONFIGURE TEST PAYOUT SCHEDULE"]

class Submit(BaseModel):
    confirmation:Literal["QUEUE TEST PAYOUT"]
    expected_paise:f.Paise
    # 0 for the initial attempt; exact last attempt ID for explicit failed retry.
    previous_attempt_id:int=Field(default=0,ge=0,le=2**53-1,strict=True)

class Recover(BaseModel):
    confirmation:Literal["RECHECK SAME PAYOUT"]
    provider_id:str|None=Field(default=None,pattern=r"^pout_[A-Za-z0-9]{1,80}$")

class StatementEntry(BaseModel):
    provider_id:str=Field(pattern=r"^pout_[A-Za-z0-9]{1,80}$")
    utr:str=Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{4,99}$")
    amount_paise:f.Paise
    fee_paise:int=Field(ge=0,le=100_000_000,strict=True)
    tax_paise:int=Field(ge=0,le=100_000_000,strict=True)
    statement_at:f.Id

class StatementImport(BaseModel):
    mode:Mode
    entries:list[StatementEntry]=Field(min_length=1,max_length=100)
    confirmation:Literal["VERIFIED TEST STATEMENT"]

@router.get(A+"/config")
def config(request:Request):
    with transaction() as db:actor(db,request,"admin")
    return dict(mode=gateway.config(),liveSupported=False,maximumPaise=100_000_000)

@router.post(A+"/beneficiaries",status_code=201)
def register(body:Beneficiary,request:Request):
    throttle(request,"payout-beneficiary",10);qa();mode=gateway.require()
    # Authenticate before provider lookup; never return full account details.
    with transaction() as db:
        u=actor(db,request,"admin")
        if not f.recipient(db,body.payee_type,body.payee_id)["eligible"]:fail("Payee must be eligible",409)
    last=gateway.fund_account(mode,body.fund_account_id)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        if gateway.config()!=mode or not f.recipient(db,body.payee_type,body.payee_id)["eligible"]:fail("Payee or provider changed",409)
        old=one(db,"SELECT * FROM payout_beneficiaries WHERE payee_type=? AND payee_id=? AND mode=? FOR UPDATE",(body.payee_type,body.payee_id,mode))
        if old:
            if old["fund_account_id"]!=body.fund_account_id:fail("Registered account cannot be replaced in this release; disable and contact finance",409)
            # Reverification does not silently reactivate a disabled recipient.
            db.execute("UPDATE payout_beneficiaries SET last_four=?,evidence_reference=?,verified_by=?,verified_at=? WHERE id=?",(last,body.evidence_reference,u["id"],now(),old["id"]))
            bid=old["id"]
        else:
            if one(db,"SELECT 1 FROM payout_beneficiaries WHERE mode=? AND fund_account_id=?",(mode,body.fund_account_id)):fail("Fund account already bound to another payee",409)
            bid=insert(db,"""INSERT INTO payout_beneficiaries(payee_type,payee_id,mode,fund_account_id,last_four,evidence_reference,verified_by,verified_at)
                 VALUES(?,?,?,?,?,?,?,?)""",(body.payee_type,body.payee_id,mode,body.fund_account_id,last,body.evidence_reference,u["id"],now()))
        audit(db,u["id"],f"Test payout beneficiary #{bid} verified")
        return beneficiary_view(one(db,"SELECT * FROM payout_beneficiaries WHERE id=?",(bid,)))

@router.get(A+"/beneficiaries")
def beneficiaries(request:Request,cursor:Cursor=None,limit:f.Limit=20):
    with transaction() as db:
        actor(db,request,"admin");qa()
        rs=rows(db,"SELECT * FROM payout_beneficiaries WHERE id<? ORDER BY id DESC LIMIT ?",(decode(cursor) or MAX_BIGINT,limit+1))
        return page_result(rs,limit,lambda items:[{**beneficiary_view(b),
            "schedule":schedule_view(s) if (s:=one(db,"SELECT * FROM payout_schedules WHERE beneficiary_id=?",(b["id"],))) else None} for b in items],lambda b:str(b["id"]))

@router.post(A+"/beneficiaries/{bid}/active")
def active(bid:int,body:Active,request:Request):
    throttle(request,"payout-beneficiary-active",10);qa()
    with transaction(True) as db:
        u=actor(db,request,"admin")
        b=one(db,"SELECT * FROM payout_beneficiaries WHERE id=? FOR UPDATE",(bid,))
        if not b:fail("Beneficiary not found",404)
        if body.active and (b["mode"]!=gateway.require() or not f.recipient(db,b["payee_type"],b["payee_id"])["eligible"] or now()-b["verified_at"]>30*DAY):fail("Reverify beneficiary before enabling",409)
        db.execute("UPDATE payout_beneficiaries SET active=? WHERE id=?",(body.active,bid))
        if not body.active:db.execute("UPDATE payout_schedules SET enabled=FALSE WHERE beneficiary_id=?",(bid,))
        audit(db,u["id"],f"Test payout beneficiary #{bid} {'enabled' if body.active else 'disabled'}")
        return beneficiary_view(one(db,"SELECT * FROM payout_beneficiaries WHERE id=?",(bid,)))

@router.post(A+"/beneficiaries/{bid}/schedule")
def schedule(bid:int,body:Schedule,request:Request):
    throttle(request,"payout-schedule",10);qa()
    if body.maximum_paise<body.minimum_paise:fail("Maximum must be at least minimum")
    with transaction(True) as db:
        u=actor(db,request,"admin")
        b=one(db,"SELECT * FROM payout_beneficiaries WHERE id=? FOR UPDATE",(bid,))
        if not b:fail("Beneficiary not found",404)
        if body.enabled and (b["mode"]!=gateway.require() or not b["active"] or not f.recipient(db,b["payee_type"],b["payee_id"])["eligible"]):fail("Enable a verified eligible beneficiary first",409)
        t=now()
        db.execute("""INSERT INTO payout_schedules(beneficiary_id,interval_days,minimum_paise,maximum_paise,auto_submit,enabled,next_at,configured_by,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(beneficiary_id) DO UPDATE SET interval_days=excluded.interval_days,minimum_paise=excluded.minimum_paise,
          maximum_paise=excluded.maximum_paise,auto_submit=excluded.auto_submit,enabled=excluded.enabled,next_at=excluded.next_at,
          configured_by=excluded.configured_by,updated_at=excluded.updated_at,last_outcome='configured'""",
          (bid,body.interval_days,body.minimum_paise,body.maximum_paise,body.auto_submit,body.enabled,t+body.interval_days*DAY,u["id"],t))
        audit(db,u["id"],f"Test payout schedule for beneficiary #{bid} configured")
        return schedule_view(one(db,"SELECT * FROM payout_schedules WHERE beneficiary_id=?",(bid,)))

def enqueue(db,b,beneficiary,uid,previous=0):
    if b["environment"]!="qa" or b["status"]!="approved" or not fresh(db,b):fail("Approved batch is no longer eligible",409)
    if not beneficiary or not beneficiary["active"] or now()-beneficiary["verified_at"]>30*DAY:fail("Active beneficiary verification is required (valid for 30 days)",409)
    mode=gateway.require()
    if (beneficiary["mode"],beneficiary["payee_type"],beneficiary["payee_id"])!=(mode,b["payee_type"],b["payee_id"]):fail("Beneficiary does not match payout",409)
    # Any unresolved reversal of a historical paid batch requires finance review.
    if one(db,"""SELECT 1 FROM payout_attempts a JOIN finance_batches b ON b.id=a.batch_id
       WHERE b.payee_type=? AND b.payee_id=? AND b.status='paid' AND a.state IN ('reversed','review') LIMIT 1""",(b["payee_type"],b["payee_id"])):
        fail("Past paid payout has an unresolved exception",409)
    prior=latest(db,b["id"])
    if prior:
        # Retries of the same HTTP command return its existing attempt.
        if prior["attempt_no"]==1 and previous==0:return prior
        if previous and (pre:=one(db,"SELECT * FROM payout_attempts WHERE id=? AND batch_id=?",(previous,b["id"]))) and prior["attempt_no"]==pre["attempt_no"]+1:return prior
        if previous!=prior["id"] or prior["lease_until"]>now() or prior["state"] not in FINAL_FAILURE or prior["attempt_no"]>=5 or prior["mode"]!=mode:fail("Only a definitive failed attempt can be retried; use its exact ID",409)
    elif previous:fail("Previous attempt not found",409)
    from .fraud_rules import payout_guard
    payout_guard(db,b["payee_type"],b["payee_id"])
    n=prior["attempt_no"]+1 if prior else 1
    key=str(uuid.uuid4());ref="swad"+key.replace("-","")
    t=now()
    aid=insert(db,"""INSERT INTO payout_attempts(batch_id,attempt_no,mode,beneficiary_id,fund_account_id,funding_fingerprint,
        amount_paise,request_key,reference_id,created_by,created_at,updated_at,next_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (b["id"],n,mode,beneficiary["id"],beneficiary["fund_account_id"],gateway.funding_fingerprint(mode),
         b["amount_paise"],key,ref,uid,t,t,t))
    event(db,aid,"queued","queued_for_test_provider",uid);audit(db,uid,f"Test payout attempt #{aid} queued")
    return one(db,"SELECT * FROM payout_attempts WHERE id=?",(aid,))

@router.post(A+"/batches/{bid}/submit",status_code=202)
def submit(bid:int,body:Submit,request:Request):
    throttle(request,"payout-submit",12);qa()
    with transaction(True) as db:
        u=actor(db,request,"admin");b=f.batch_row(db,bid,True)
        if b["amount_paise"]!=body.expected_paise:fail("Batch amount changed",409)
        mode=gateway.require()
        # Existing successful/processing requests remain idempotent even after settlement.
        p=latest(db,bid)
        if p and p["mode"]==mode:
            if p["attempt_no"]==1 and body.previous_attempt_id==0:return view(p)
            if body.previous_attempt_id and (pre:=one(db,"SELECT * FROM payout_attempts WHERE id=? AND batch_id=?",(body.previous_attempt_id,bid))) and p["attempt_no"]==pre["attempt_no"]+1:return view(p)
        beneficiary=one(db,"SELECT * FROM payout_beneficiaries WHERE payee_type=? AND payee_id=? AND mode=? FOR UPDATE",(b["payee_type"],b["payee_id"],mode))
        return view(enqueue(db,b,beneficiary,u["id"],body.previous_attempt_id))

def schedule_due(t=None,limit=5):
    mode=gateway.config()
    if not mode:return 0
    t=now() if t is None else t
    with transaction() as db:
        ids=rows(db,"""SELECT s.id FROM payout_schedules s JOIN payout_beneficiaries p ON p.id=s.beneficiary_id
           WHERE s.enabled AND p.mode=? AND s.next_at<=? ORDER BY s.next_at,s.id LIMIT ?""",(mode,t,min(5,limit)))
    for row in ids:
        with transaction(True) as db:
            s=one(db,"SELECT * FROM payout_schedules WHERE id=? FOR UPDATE",(row["id"],))
            if not s["enabled"] or s["next_at"]>t:continue
            p=one(db,"SELECT * FROM payout_beneficiaries WHERE id=? FOR UPDATE",(s["beneficiary_id"],))
            from .fraud_rules import payout_held
            outcome="no_eligible_amount"
            operator=one(db,"SELECT role,blocked FROM users WHERE id=?",(s["configured_by"],))
            if not operator or operator["role"]!="admin" or operator["blocked"]:outcome="schedule_owner_review"
            elif payout_held(db,p["payee_type"],p["payee_id"]):outcome="safety_review"
            elif not p["active"] or p["mode"]!=mode or now()-p["verified_at"]>30*DAY:outcome="beneficiary_review"
            elif one(db,"SELECT 1 FROM finance_batches WHERE payee_type=? AND payee_id=? AND status IN ('draft','approved')",(p["payee_type"],p["payee_id"])):outcome="open_batch"
            elif one(db,"""SELECT 1 FROM payout_attempts a JOIN finance_batches b ON b.id=a.batch_id
                    WHERE b.payee_type=? AND b.payee_id=? AND b.status='paid' AND a.state IN ('reversed','review') LIMIT 1""",(p["payee_type"],p["payee_id"])):outcome="prior_payout_review"
            else:
                try:x=f.selection(db,p["payee_type"],p["payee_id"],min(t,now()))
                except HTTPException as exc:
                    if exc.status_code not in (404,409):raise
                    x=None;outcome="eligibility_review"
                if x:
                    if not x["recipientEligible"]:outcome="eligibility_review"
                    elif x["amountPaise"]>s["maximum_paise"]:outcome="above_schedule_limit"
                    elif x["amountPaise"]>=s["minimum_paise"]:
                        bid=f.reserve_batch(db,x,"schedule:"+str(s["id"])+":"+str(s["next_at"]),s["configured_by"])
                        outcome="draft_created"
                        if s["auto_submit"]:
                            db.execute("UPDATE finance_batches SET status='approved',reviewed_at=?,reviewed_by=?,review_note='Authorized sandbox schedule' WHERE id=?",(now(),s["configured_by"],bid))
                            b=f.batch_row(db,bid,True)
                            enqueue(db,b,p,s["configured_by"]);outcome="test_payout_queued"
            db.execute("UPDATE payout_schedules SET next_at=?,last_outcome=? WHERE id=?",(t+s["interval_days"]*DAY,outcome,s["id"]))
            audit(db,s["configured_by"],f"Test payout schedule #{s['id']} {outcome}")
    return len(ids)

def attempt(db,aid,lock=False):
    a=one(db,"SELECT * FROM payout_attempts WHERE id=?"+(" FOR UPDATE" if lock else ""),(aid,))
    if not a:fail("Payout attempt not found",404)
    return a

@router.get(A+"/attempts")
def attempts(request:Request,mode:Mode|None=None,state:Literal["queued","submitting","pending","processed","failed","reversed","cancelled","rejected","review","blocked"]|None=None,batch_id:f.QueryId|None=None,cursor:Cursor=None,limit:f.Limit=20):
    with transaction() as db:
        actor(db,request,"admin");qa()
        sql="SELECT * FROM payout_attempts WHERE id<?";args=[decode(cursor) or MAX_BIGINT]
        for key,value in (("mode",mode),("state",state),("batch_id",batch_id)):
            if value is not None:sql+=" AND "+key+"=?";args.append(value)
        rs=rows(db,sql+" ORDER BY id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda items:[view(a) for a in items],lambda a:str(a["id"]))

@router.get(A+"/attempts/{aid}")
def detail(aid:int,request:Request):
    with transaction() as db:
        actor(db,request,"admin");qa();a=attempt(db,aid)
        return {**view(a),"events":rows(db,"SELECT state,action,at FROM payout_events WHERE attempt_id=? ORDER BY id DESC LIMIT 100",(aid,))}

def claim(t=None):
    mode=gateway.config()
    if not mode:return None
    t=now() if t is None else t
    with transaction(True) as db:
        a=one(db,"""SELECT * FROM payout_attempts WHERE mode=? AND state IN ('queued','submitting','pending','processed')
                  AND next_at<=? AND lease_until<=? ORDER BY next_at,id LIMIT 1 FOR UPDATE SKIP LOCKED""",(mode,t,t))
        if not a:return None
        b=f.batch_row(db,a["batch_id"],True)
        if a["funding_fingerprint"]!=gateway.funding_fingerprint(mode):
            set_review(db,a,"provider_configuration_changed");return None
        if not a["provider_id"]:
            p=one(db,"SELECT * FROM payout_beneficiaries WHERE id=? FOR UPDATE",(a["beneficiary_id"],))
            operator=one(db,"SELECT role,blocked FROM users WHERE id=?",(a["created_by"],))
            eligible=(operator and operator["role"]=="admin" and not operator["blocked"] and b["status"]=="approved" and fresh(db,b) and p["active"] and p["fund_account_id"]==a["fund_account_id"] and now()-p["verified_at"]<=30*DAY)
            from .fraud_rules import payout_held
            if payout_held(db,b["payee_type"],b["payee_id"]):
                if a["send_count"]==0:
                    db.execute("UPDATE payout_attempts SET state='blocked',issue='safety_review',updated_at=? WHERE id=?",(t,a["id"]))
                    event(db,a["id"],"blocked","safety_review")
                else:set_review(db,a,"safety_review_after_uncertain_send")
                return None
            if not eligible:
                if a["send_count"]==0:
                    db.execute("UPDATE payout_attempts SET state='blocked',issue='eligibility_changed',updated_at=? WHERE id=?",(t,a["id"]))
                    event(db,a["id"],"blocked","eligibility_changed")
                else:set_review(db,a,"eligibility_changed_after_uncertain_send")
                return None
            if a["send_count"]>=3 or (a["send_count"] and t-a["created_at"]>12*60*MIN):
                set_review(db,a,"uncertain_create_requires_provider_review");return None
        token=uuid.uuid4().hex
        state=a["state"] if a["provider_id"] else "submitting"
        db.execute("""UPDATE payout_attempts SET state=?,lease_token=?,lease_until=?,updated_at=?,
            send_count=send_count+? WHERE id=?""",(state,token,t+LEASE,t,0 if a["provider_id"] else 1,a["id"]))
        event(db,a["id"],state,"worker_claimed")
        return attempt(db,a["id"])

def set_review(db,a,reason):
    db.execute("UPDATE payout_attempts SET state='review',issue=?,lease_token=NULL,lease_until=0,updated_at=? WHERE id=?",(reason,now(),a["id"]))
    event(db,a["id"],"review",reason)
    from .fraud_rules import payout_issue
    payout_issue(db,a,reason)
    audit(db,a["created_by"],f"Test payout attempt #{a['id']} requires review: {reason}")
    notify(db,a["created_by"],"Test payout requires review",f"Attempt #{a['id']}: {reason}. No new payout should be created until resolved.",push=False)

def valid_receipt(a,x):
    return (isinstance(x,dict) and gateway.valid_id(x.get("id"),"pout")
       and (not a["provider_id"] or a["provider_id"]==x["id"]) and x.get("entity")=="payout"
       and x.get("fund_account_id")==a["fund_account_id"] and type(x.get("amount")) is int and x["amount"]==a["amount_paise"]
       and x.get("currency")=="INR" and x.get("reference_id")==a["reference_id"]
       and x.get("status") in ("queued","pending","processing","processed","failed","cancelled","rejected","reversed"))

def observe(a,x=None,error=False):
    with transaction(True) as db:
        current=attempt(db,a["id"],True)
        if current["lease_token"]!=a["lease_token"]:return
        b=f.batch_row(db,a["batch_id"],True)
        if latest(db,a["batch_id"])["id"]!=a["id"]:return
        t=now()
        if error:
            count=current["error_count"]+1
            if count>=5 or (not current["provider_id"] and current["send_count"]>=3):
                set_review(db,current,"provider_unavailable_or_uncertain")
            else:
                db.execute("UPDATE payout_attempts SET error_count=?,issue='provider_unavailable',next_at=?,updated_at=?,lease_token=NULL,lease_until=0 WHERE id=?",(count,t+min(30*MIN,MIN*2**count),t,a["id"]))
                event(db,a["id"],current["state"],"provider_unavailable")
            return
        if not valid_receipt(current,x):
            set_review(db,current,"provider_identity_or_amount_mismatch");return
        if one(db,"SELECT 1 FROM payout_attempts WHERE mode=? AND provider_id=? AND id<>?",(a["mode"],x["id"],a["id"])):
            set_review(db,current,"duplicate_provider_id");return
        status=x["status"]
        state="pending" if status in ("queued","pending","processing") else status
        utr=x.get("utr")
        if utr is not None:
            if not isinstance(utr,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{4,99}",utr):
                set_review(db,current,"invalid_provider_reference");return
            utr=utr.upper()
        fee=x.get("fees");tax=x.get("tax")
        if any(v is not None and (type(v) is not int or v<0 or v>100_000_000) for v in (fee,tax)):
            set_review(db,current,"invalid_provider_fees");return
        # Persist provider identity even when completion is awaiting UTR.
        if status=="processed" and not utr:
            state="pending"
        issue=""
        if b["status"]=="paid" and (state!="processed" or b["transfer_reference"]!=utr):
            # Preserve the historical ledger; never automatically issue a second payment.
            issue="paid_transfer_reversed" if state=="reversed" else "paid_transfer_status_changed"
            if state!="reversed":state="review"
        elif b["status"]!="approved" and b["status"]!="paid":
            set_review(db,current,"batch_not_open");return
        elif state=="processed" and b["status"]=="approved":
            # Record verified provider completion atomically with the original source ledger.
            # A later refund/eligibility change does not make an already completed payout disappear.
            f.settle_verified(db,b,utr,a["created_by"],not fresh(db,b))
        if state in FINAL_FAILURE and not issue:issue="provider_"+state
        delay=MIN if state=="pending" else DAY if state=="processed" else 30*DAY
        db.execute("""UPDATE payout_attempts SET state=?,provider_status=?,provider_id=?,utr=?,fee_paise=?,tax_paise=?,
                 issue=?,updated_at=?,next_at=?,error_count=0,lease_token=NULL,lease_until=0 WHERE id=?""",
                 (state,status,x["id"],utr,fee,tax,issue,t,t+delay,a["id"]))
        if current["state"]!=state or current["provider_status"]!=status:
            event(db,a["id"],state,"provider_observed_"+status)
            if issue:
                from .fraud_rules import payout_issue
                payout_issue(db,current,issue)
                p=f.recipient(db,b["payee_type"],b["payee_id"])
                notify(db,p["userId"],"Test payout needs review",f"Batch #{b['id']} status: {state}. Review your payout statement.",push=False)
                audit(db,a["created_by"],f"Test payout attempt #{a['id']} {issue}")
                notify(db,a["created_by"],"Test payout exception",f"Attempt #{a['id']}: {issue}. Review reconciliation.",push=False)

def process_once():
    a=claim()
    if not a:return False
    try:
        if not a["provider_id"]:gateway.fund_account(a["mode"],a["fund_account_id"])
        x=gateway.transfer(a)
    except (HTTPException,ValueError,TypeError):
        observe(a,error=True)
    else:
        try:observe(a,x)
        except HTTPException as exc:
            # Integrity mismatch is not permission to release funds; keep the attempt fenced.
            if exc.status_code!=409:raise
            with transaction(True) as db:
                current=attempt(db,a["id"],True)
                if current["lease_token"]==a["lease_token"]:set_review(db,current,"ledger_conflict_or_concurrent_update")
    return True

@router.post(A+"/attempts/{aid}/recover")
def recover(aid:int,body:Recover,request:Request):
    throttle(request,"payout-recover",12);qa()
    with transaction() as db:
        actor(db,request,"admin");a=attempt(db,aid)
        if a["mode"]!=gateway.require() or a["funding_fingerprint"]!=gateway.funding_fingerprint(a["mode"]):fail("Restore the original test provider configuration",409)
        if not a["send_count"]:fail("No transfer request has been attempted",409)
        candidate=body.provider_id or a["provider_id"]
    # A provider ID supplied by finance is evidence only after independently fetching and matching.
    if not candidate:fail("Unknown create outcome: find the payout by reference in the provider dashboard and enter its ID. Never create a second payout.",409)
    if a["provider_id"] and candidate!=a["provider_id"]:fail("Provider ID cannot be changed",409)
    if a["mode"]=="simulator":
        x=gateway.transfer({**a,"provider_id":candidate})
    else:x=gateway.request("/payouts/"+candidate)
    if not valid_receipt(a,x) or x["id"]!=candidate:fail("Verified provider receipt does not match attempt",409)
    with transaction(True) as db:
        u=actor(db,request,"admin");current=attempt(db,aid,True)
        if current["lease_until"]>now() or current["updated_at"]!=a["updated_at"]:fail("Worker is processing; retry shortly",409)
        if latest(db,a["batch_id"])["id"]!=aid:fail("Historical attempt cannot be restarted",409)
        # No POST: recover only via an independently verified GET result.
        token=uuid.uuid4().hex
        db.execute("UPDATE payout_attempts SET lease_token=?,lease_until=? WHERE id=?",(token,now()+LEASE,aid))
        event(db,aid,current["state"],"manual_provider_recheck",u["id"])
        claimed=attempt(db,aid)
    observe(claimed,x)
    with transaction() as db:return view(attempt(db,aid))

@router.post("/payouts/webhook")
async def webhook(request:Request):
    # Provider sends exact raw bytes. Webhook only schedules a read; never closes ledger.
    from starlette.concurrency import run_in_threadpool
    if gateway.config()!="razorpay_test":fail("Payout webhook not enabled",503)
    raw=await request.body()
    if len(raw)>128_000:fail("Payload too large",413)
    if not providers.sign_valid(raw,request.headers.get("X-Razorpay-Signature"),providers.env("RAZORPAYX_WEBHOOK_SECRET")):fail("Invalid webhook signature",401)
    try:
        data=json.loads(raw);entity=data["payload"]["payout"]["entity"]
        pid=entity["id"];ref=entity["reference_id"]
    except (ValueError,TypeError,KeyError):return {"accepted":True}
    if not isinstance(data,dict) or not str(data.get("event","")).startswith("payout.") or not gateway.valid_id(pid,"pout") or not isinstance(ref,str):return {"accepted":True}
    def wake():
        with transaction(True) as db:
            # No untrusted mutation of the payout ID or accounting state.
            db.execute("""UPDATE payout_attempts SET next_at=least(next_at,?) WHERE mode='razorpay_test' AND reference_id=? AND provider_id=?
                        AND state IN ('pending','processed')""",(now(),ref,pid))
    await run_in_threadpool(wake)
    return {"accepted":True}

# Reconciliation is independent evidence, not a transfer command.
@router.post(A+"/statements/import")
def import_statement(body:StatementImport,request:Request):
    throttle(request,"payout-statement-import",10);qa()
    with transaction(True) as db:
        u=actor(db,request,"admin");added=0
        for e in body.entries:
            if e.statement_at>now()+MIN:fail("Statement date cannot be in the future")
            ref=e.utr.upper()
            prior=one(db,"SELECT * FROM payout_statement_entries WHERE mode=? AND (provider_id=? OR utr=?)",(body.mode,e.provider_id,ref))
            values=(e.provider_id,ref,e.amount_paise,e.fee_paise,e.tax_paise,e.statement_at)
            if prior:
                if values!=tuple(prior[k] for k in ("provider_id","utr","amount_paise","fee_paise","tax_paise","statement_at")):fail("Conflicting statement identity; investigate without overwriting evidence",409)
                continue
            db.execute("""INSERT INTO payout_statement_entries(mode,provider_id,utr,amount_paise,fee_paise,tax_paise,statement_at,imported_at,imported_by)
              VALUES(?,?,?,?,?,?,?,?,?)""",(body.mode,*values,now(),u["id"]))
            added+=1
        audit(db,u["id"],f"Test payout statement import: {added} new entries")
        return {"added":added,"duplicates":len(body.entries)-added}

# Explicit qualification: both provider and statement must match exact identifiers and paise.
MATCH="""CASE WHEN a.state IS NULL THEN 'unmatched_statement'
 WHEN a.state='processed' AND s.id IS NULL THEN 'missing_statement'
 WHEN a.state='processed' AND a.utr=s.utr AND a.amount_paise=s.amount_paise AND a.fee_paise=s.fee_paise AND a.tax_paise=s.tax_paise THEN 'matched'
 WHEN s.id IS NOT NULL THEN 'mismatch'
 WHEN a.state IN ('review','reversed','failed','blocked','cancelled','rejected') THEN 'needs_review' ELSE 'awaiting_provider' END"""

@router.get(A+"/reconciliation")
def reconciliation(request:Request,mode:Mode,from_at:f.QueryId,to_at:f.QueryId,cursor:Cursor=None,limit:f.Limit=20):
    if to_at<from_at or to_at-from_at>31*DAY or to_at>now()+DAY:fail("Use a date range of no more than 31 days")
    with transaction() as db:
        actor(db,request,"admin");qa()
        # Separate identity spaces in a stable compound numeric key (odd attempts, even statement-only).
        # Include statement entries whose transfer was created before this report period.
        sql="""WITH report AS (
          SELECT coalesce(a.id*2+1,s.id*2) AS row_key,a.id attempt_id,a.batch_id,
          coalesce(a.provider_id,s.provider_id) provider_id,a.state,
          a.amount_paise expected_paise,s.amount_paise statement_paise,a.fee_paise,a.tax_paise,
          s.fee_paise statement_fee_paise,s.tax_paise statement_tax_paise,a.utr,s.utr statement_utr,
          coalesce(s.statement_at,a.created_at) at,"""+MATCH+""" outcome
          FROM (SELECT * FROM payout_attempts a0 WHERE mode=? AND (created_at BETWEEN ? AND ? OR EXISTS
                  (SELECT 1 FROM payout_statement_entries s0 WHERE s0.mode=a0.mode AND s0.provider_id=a0.provider_id AND s0.statement_at BETWEEN ? AND ?))) a
               FULL OUTER JOIN (SELECT * FROM payout_statement_entries WHERE mode=? AND statement_at BETWEEN ? AND ?) s ON a.provider_id=s.provider_id
          WHERE coalesce(s.statement_at,a.created_at) BETWEEN ? AND ?
            AND (s.id IS NOT NULL OR NOT EXISTS(SELECT 1 FROM payout_statement_entries s1 WHERE s1.mode=a.mode AND s1.provider_id=a.provider_id)))
        """
        args=(mode,from_at,to_at,from_at,to_at,mode,from_at,to_at,from_at,to_at)
        rs=rows(db,sql+"SELECT * FROM report WHERE row_key<? ORDER BY row_key DESC LIMIT ?",(*args,decode(cursor) or MAX_BIGINT,limit+1))
        totals=rows(db,sql+"""SELECT outcome,count(*)::bigint count,coalesce(sum(expected_paise),0)::bigint expected_paise,
             coalesce(sum(statement_paise),0)::bigint statement_paise,coalesce(sum(statement_fee_paise),0)::bigint fee_paise,
             coalesce(sum(statement_tax_paise),0)::bigint tax_paise FROM report GROUP BY outcome ORDER BY outcome""",args)
        return {**page_result(rs,limit,lambda items:items,lambda r:str(r["row_key"])),"totals":totals}

def owner_config(db,kind,pid):
    if f.environment()!="qa":return {"mode":None,"beneficiary":None,"schedule":None}
    m=gateway.config()
    b=one(db,"SELECT * FROM payout_beneficiaries WHERE payee_type=? AND payee_id=? AND mode=?",(kind,pid,m)) if m else None
    s=one(db,"SELECT * FROM payout_schedules WHERE beneficiary_id=?",(b["id"],)) if b else None
    return {"mode":m,"beneficiary":{"lastFour":b["last_four"],"active":b["active"],"verifiedAt":b["verified_at"]} if b else None,
            "schedule":{"enabled":s["enabled"],"intervalDays":s["interval_days"],"nextAt":s["next_at"],"autoSubmit":s["auto_submit"]} if s else None}

@router.get("/partner/finance/{rid}/payout-settings")
def partner_settings(rid:int,request:Request):
    with transaction() as db:
        f.own_restaurant(db,actor(db,request,"partner"),rid);return owner_config(db,"restaurant",rid)

@router.get("/rider/finance/payout-settings")
def rider_settings(request:Request):
    with transaction() as db:
        u=actor(db,request,"rider");return owner_config(db,"rider",u["id"])
