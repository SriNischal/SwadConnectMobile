"""Admin fraud investigations and role-scoped safety reports / temporary holds.
Risk scores are review priorities, not probabilities. No rule auto-imposes holds.
"""
import os
import uuid
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from . import fraud_rules as r
from .db import transaction,one,rows,insert,now,load,audit,notify
from .security import actor
from .api import throttle
from .pagination import page_result,decode,MAX_BIGINT,Cursor
from .validation import fail,text

router=APIRouter(tags=["Fraud detection and safety"],dependencies=[Depends(HTTPBearer(auto_error=False))])
A="/admin/fraud"
Id=Annotated[int,Field(ge=1,le=2**53-1,strict=True)]
Limit=Annotated[int,Query(ge=1,le=50)]
Role=Literal["customer","partner","rider"]
Category=Literal["account_security","order_payment","delivery","promotion","payout","other"]
State=Literal["open","investigating","cleared","confirmed"]
Scope=Literal["checkout","promotion","rating","new_delivery","payout","discretionary_refund"]
SCOPES={"customer":("checkout","promotion","rating","discretionary_refund"),"rider":("new_delivery","payout"),"restaurant":("checkout","payout"),"partner":(),"admin":()}
SCOPE_LABELS={"checkout":"New orders","promotion":"Coupon and reward use","rating":"New ratings","new_delivery":"New delivery assignments","payout":"New payout submissions","discretionary_refund":"Discretionary partial refund submissions"}
class Report(BaseModel):
    category:Category
    order_id:Id|None=None
    message:str=Field(min_length=10,max_length=500)
    request_key:str=Field(min_length=16,max_length=100,pattern=r"^[A-Za-z0-9._:-]+$")
class Manual(BaseModel):
    subject_type:Literal["user","restaurant"]
    subject_id:Id
    note:str=Field(min_length=10,max_length=500)
    request_key:str=Field(min_length=16,max_length=100,pattern=r"^[A-Za-z0-9._:-]+$")
class Review(BaseModel):
    decision:Literal["investigating","cleared","confirmed"]
    expected_version:Id
    note:str=Field(min_length=10,max_length=500)
class Hold(BaseModel):
    scope:Scope
    hours:int=Field(ge=1,le=72,strict=True)
    expected_version:Id
    reason:str=Field(min_length=10,max_length=500)
    confirmation:Literal["TEMPORARY SAFETY HOLD"]
class Release(BaseModel):
    expected_version:Id
    reason:str=Field(min_length=10,max_length=500)

def get_case(db,cid,lock=False):
    c=one(db,"SELECT * FROM fraud_cases WHERE id=?"+(" FOR UPDATE" if lock else ""),(cid,))
    if not c:fail("Investigation not found",404)
    return c
def subject(db,kind,pid):
    if kind=="restaurant":
        x=one(db,"SELECT owner_id,profile::jsonb->>'name' name FROM restaurants WHERE id=?",(pid,))
        if not x:fail("Restaurant not found",404)
        return "restaurant",x["owner_id"],x["name"]
    x=one(db,"SELECT id,role,name FROM users WHERE id=?",(pid,))
    if not x:fail("User not found",404)
    return x["role"],x["id"],x["name"]
def hold_view(h,admin=False):
    value=dict(id=h["id"],scope=h["scope"],label=SCOPE_LABELS[h["scope"]],createdAt=h["created_at"],expiresAt=h["expires_at"],
        active=h["released_at"] is None and h["expires_at"]>now(),releasedAt=h["released_at"])
    if admin:value.update(caseId=h["case_id"],subjectType=h["subject_type"],subjectId=h["subject_id"],reason=h["reason"],releaseNote=h["release_note"])
    return value

def view(db,c,detail=False):
    v=dict(id=c["id"],subjectType=c["subject_type"],subjectId=c["subject_id"],subjectRole=c["subject_role"],rule=c["rule"],
        title=r.RULES.get(c["rule"],("",0,c["rule"]))[2],category=c["category"],score=c["score"],status=c["status"],evidenceCount=c["evidence_count"],
        firstAt=c["first_at"],lastAt=c["last_at"],version=c["version"],reviewedAt=c["reviewed_at"])
    v["subjectName"]=subject(db,c["subject_type"],c["subject_id"])[2]
    if detail:
        v["reviewNote"]=c["review_note"]
        v["signals"]=[dict(id=x["id"],source=x["source_ref"],at=x["at"],evidence=load(x["evidence"])) for x in rows(db,"SELECT * FROM fraud_signals WHERE case_id=? ORDER BY id DESC LIMIT 50",(c["id"],))]
        v["events"]=rows(db,"SELECT id,action,actor_id,note,at FROM fraud_case_events WHERE case_id=? ORDER BY id DESC LIMIT 50",(c["id"],))
        v["holds"]=[hold_view(h,True) for h in rows(db,"SELECT * FROM fraud_holds WHERE case_id=? ORDER BY id DESC LIMIT 50",(c["id"],))]
        v["allowedScopes"]=[] if c["rule"]=="user_report" else list(SCOPES[c["subject_role"]])
        rep=one(db,"SELECT category,order_id,message,created_at FROM fraud_reports WHERE case_id=?",(c["id"],))
        v["report"]=rep
    return v
def report_view(db,x):
    c=get_case(db,x["case_id"])
    return dict(id=x["id"],category=x["category"],orderId=x["order_id"],message=x["message"],createdAt=x["created_at"],
                status={"open":"submitted","investigating":"under_review","cleared":"reviewed","confirmed":"reviewed"}[c["status"]])
def note(value):
    s=text(value,500,True)
    if len(s)<10:fail("Provide a meaningful investigation note")
    return s
def version(c,v):
    if c["version"]!=v:fail("Investigation changed. Refresh before updating.",409)
def new_bucket():return -(uuid.uuid4().int%(2**62-1)+1)

@router.get(A+"/dashboard")
def dashboard(request:Request,days:int=7):
    if days not in (7,30):fail("Choose a 7-day or 30-day reporting period")
    with transaction() as db:
        actor(db,request,"admin");t=now()
        counts=rows(db,"SELECT status,count(*)::bigint count FROM fraud_cases WHERE last_at>=? GROUP BY status",(t-days*r.DAY,))
        categories=rows(db,"SELECT category,count(*)::bigint count FROM fraud_cases WHERE last_at>=? GROUP BY category ORDER BY count DESC",(t-days*r.DAY,))
        urgent=one(db,"SELECT count(*)::bigint n FROM fraud_cases WHERE last_at>=? AND status IN ('open','investigating') AND score>=75",(t-days*r.DAY,))["n"]
        active=one(db,"SELECT count(*)::bigint n FROM fraud_holds WHERE released_at IS NULL AND expires_at>?",(t,))["n"]
        all_open=one(db,"SELECT count(*)::bigint n FROM fraud_cases WHERE status IN ('open','investigating')")["n"]
        return dict(days=days,counts={x["status"]:x["count"] for x in counts},categories=categories,priorityReview=urgent,activeHolds=active,openTotal=all_open,monitoringEnabled=r.enabled())

@router.get(A+"/cases")
def cases(request:Request,status:State|None=None,category:Annotated[str|None,Query(max_length=30)]=None,
          subject_type:Literal["user","restaurant"]|None=None,subject_id:Annotated[int|None,Query(ge=1,le=2**53-1)]=None,cursor:Cursor=None,limit:Limit=20):
    if category is not None and category not in {a[0] for a in r.RULES.values()}:fail("Unknown category")
    with transaction() as db:
        actor(db,request,"admin");sql="SELECT * FROM fraud_cases WHERE id<?";args=[decode(cursor) or MAX_BIGINT]
        for key,value in (("status",status),("category",category),("subject_type",subject_type),("subject_id",subject_id)):
            if value is not None:sql+=" AND "+key+"=?";args.append(value)
        rs=rows(db,sql+" ORDER BY id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda data:[view(db,c) for c in data],lambda c:str(c["id"]))

@router.get(A+"/cases/{cid}")
def detail(cid:int,request:Request):
    with transaction() as db:
        actor(db,request,"admin");return view(db,get_case(db,cid),True)

@router.post(A+"/cases",status_code=201)
def manual(body:Manual,request:Request):
    throttle(request,"fraud-manual-case",12);message=note(body.note)
    with transaction(True) as db:
        u=actor(db,request,"admin");role,_,_=subject(db,body.subject_type,body.subject_id)
        # Deterministic per-operator/key bucket, no raw UUID used as DB identifier.
        import hashlib
        bucket=-int(hashlib.sha256(f"{u['id']}:{body.request_key}".encode()).hexdigest()[:15],16)-1
        prior=one(db,"SELECT * FROM fraud_cases WHERE rule='manual_review' AND bucket=?",(bucket,))
        if prior:
            if (prior["subject_type"],prior["subject_id"])!=(body.subject_type,body.subject_id):fail("Request key already used",409)
            ev=one(db,"SELECT note FROM fraud_case_events WHERE case_id=? AND action='manual_created'",(prior["id"],))
            if not ev or ev["note"]!=message:fail("Request key already used",409)
            return view(db,prior,True)
        cid=r.record(db,body.subject_type,body.subject_id,role,"manual_review","manual",{"condition":"manual_investigation"},bucket=bucket,force=True)
        r.case_event(db,cid,"manual_created",u["id"],message);audit(db,u["id"],f"Safety investigation #{cid} opened")
        return view(db,get_case(db,cid),True)

@router.post(A+"/cases/{cid}/review")
def review(cid:int,body:Review,request:Request):
    throttle(request,"fraud-case-review",20);message=note(body.note)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=get_case(db,cid,True);version(c,body.expected_version)
        if c["status"] in ("cleared","confirmed") or c["status"]==body.decision:fail("Investigation already decided or unchanged; new evidence may reopen it",409)
        db.execute("UPDATE fraud_cases SET status=?,reviewer_id=?,reviewed_at=?,review_note=?,version=version+1 WHERE id=?",(body.decision,u["id"],now(),message,cid))
        r.case_event(db,cid,body.decision,u["id"],message);audit(db,u["id"],f"Safety investigation #{cid} {body.decision}")
        report=one(db,"SELECT reporter_id,id FROM fraud_reports WHERE case_id=?",(cid,))
        if report:notify(db,report["reporter_id"],"Safety report updated",f"Report #{report['id']} is "+("under review." if body.decision=="investigating" else "reviewed."),push=False)
        return view(db,get_case(db,cid),True)

@router.post(A+"/cases/{cid}/holds",status_code=201)
def hold(cid:int,body:Hold,request:Request):
    throttle(request,"fraud-hold",10);message=note(body.reason)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=get_case(db,cid,True);version(c,body.expected_version)
        if c["status"]!="confirmed" or c["rule"]=="user_report":fail("A confirmed investigation of the specific subject is required",409)
        role,owner,_=subject(db,c["subject_type"],c["subject_id"])
        if role!=c["subject_role"] or body.scope not in SCOPES[role]:fail("Restriction not valid for this subject",409)
        if os.getenv("SWAD_ENVIRONMENT") in ("staging","production") and c["reviewer_id"]==u["id"]:fail("A different administrator must authorise the temporary hold",409)
        t=now()
        previous=one(db,"SELECT * FROM fraud_holds WHERE subject_type=? AND subject_id=? AND scope=? AND released_at IS NULL FOR UPDATE",(c["subject_type"],c["subject_id"],body.scope))
        if previous:
            if previous["expires_at"]>t:fail("Scope is already under an active hold",409)
            db.execute("UPDATE fraud_holds SET released_at=?,release_note='Expired automatically' WHERE id=?",(t,previous["id"]))
            r.case_event(db,previous["case_id"],"hold_expired",note=body.scope)
        hid=insert(db,"""INSERT INTO fraud_holds(case_id,subject_type,subject_id,scope,created_by,created_at,expires_at,reason)
            VALUES(?,?,?,?,?,?,?,?)""",(cid,c["subject_type"],c["subject_id"],body.scope,u["id"],t,t+body.hours*r.HOUR,message))
        db.execute("UPDATE fraud_cases SET version=version+1 WHERE id=?",(cid,))
        r.case_event(db,cid,"hold_applied",u["id"],f"{body.scope}: {message}")
        audit(db,u["id"],f"Safety hold #{hid} applied")
        notify(db,owner,"Temporary safety review",f"{SCOPE_LABELS[body.scope]} temporarily under review. Contact SwadConnect support for assistance.",push=False)
        return view(db,get_case(db,cid),True)

@router.post(A+"/holds/{hid}/release")
def release(hid:int,body:Release,request:Request):
    throttle(request,"fraud-release",15);message=note(body.reason)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        h=one(db,"SELECT * FROM fraud_holds WHERE id=?",(hid,))
        if not h:fail("Hold not found",404)
        c=get_case(db,h["case_id"],True);version(c,body.expected_version)
        h=one(db,"SELECT * FROM fraud_holds WHERE id=? FOR UPDATE",(hid,))
        if h["released_at"] is not None:fail("Restriction already released",409)
        db.execute("UPDATE fraud_holds SET released_at=?,released_by=?,release_note=? WHERE id=?",(now(),u["id"],message,hid))
        db.execute("UPDATE fraud_cases SET version=version+1 WHERE id=?",(c["id"],))
        r.case_event(db,c["id"],"hold_released",u["id"],message);audit(db,u["id"],f"Safety hold #{hid} released")
        _,owner,_=subject(db,h["subject_type"],h["subject_id"])
        notify(db,owner,"Safety review updated",f"{SCOPE_LABELS[h['scope']]} restriction released. Other restrictions may still apply.",push=False)
        return view(db,get_case(db,c["id"]),True)

@router.get(A+"/holds")
def holds(request:Request,active:bool=True,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        actor(db,request,"admin");sql="SELECT * FROM fraud_holds WHERE id<?";args=[decode(cursor) or MAX_BIGINT]
        if active:sql+=" AND released_at IS NULL AND expires_at>?";args.append(now())
        rs=rows(db,sql+" ORDER BY id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda data:[hold_view(h,True) for h in data],lambda h:str(h["id"]))

def report_order(db,u,oid):
    if oid is None:return
    if u["role"]=="customer":o=one(db,"SELECT id FROM orders WHERE id=? AND customer_id=?",(oid,u["id"]))
    elif u["role"]=="rider":o=one(db,"SELECT id FROM orders WHERE id=? AND rider_id=? AND rider_stage NOT IN ('','req')",(oid,u["id"]))
    else:o=one(db,"SELECT o.id FROM orders o JOIN restaurants r ON r.id=o.restaurant_id WHERE o.id=? AND r.owner_id=?",(oid,u["id"]))
    if not o:fail("Order not found",404)

@router.get("/{role}/fraud/reports")
def own_reports(role:Role,request:Request,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        u=actor(db,request,role)
        rs=rows(db,"SELECT * FROM fraud_reports WHERE reporter_id=? AND id<? ORDER BY id DESC LIMIT ?",(u["id"],decode(cursor) or MAX_BIGINT,limit+1))
        return page_result(rs,limit,lambda data:[report_view(db,x) for x in data],lambda x:str(x["id"]))

@router.post("/{role}/fraud/reports",status_code=201)
def submit_report(role:Role,body:Report,request:Request):
    throttle(request,"fraud-report",10);message=note(body.message)
    with transaction(True) as db:
        u=actor(db,request,role)
        prior=one(db,"SELECT * FROM fraud_reports WHERE reporter_id=? AND request_key=?",(u["id"],body.request_key))
        if prior:
            if (prior["category"],prior["order_id"],prior["message"])!=(body.category,body.order_id,message):fail("Request key already used",409)
            return report_view(db,prior)
        report_order(db,u,body.order_id)
        if r.count_at_least(db,"SELECT 1 FROM fraud_reports WHERE reporter_id=? AND created_at>=?",(u["id"],now()-r.DAY),5):fail("Safety report limit reached. Use Help & Support for urgent issues.",429)
        cid=r.record(db,"user",u["id"],u["role"],"user_report","report",{"category":body.category,"orderId":body.order_id},bucket=new_bucket(),force=True)
        rid=insert(db,"INSERT INTO fraud_reports(case_id,reporter_id,reporter_role,category,order_id,message,request_key,created_at) VALUES(?,?,?,?,?,?,?,?)",(cid,u["id"],role,body.category,body.order_id,message,body.request_key,now()))
        r.case_event(db,cid,"report_submitted",u["id"])
        return report_view(db,one(db,"SELECT * FROM fraud_reports WHERE id=?",(rid,)))

@router.get("/{role}/fraud/status")
def own_status(role:Role,request:Request):
    with transaction() as db:
        u=actor(db,request,role);t=now()
        if role=="partner":
            rs=rows(db,"""SELECT h.*,r.profile::jsonb->>'name' restaurant_name FROM fraud_holds h JOIN restaurants r ON r.id=h.subject_id
               WHERE h.subject_type='restaurant' AND r.owner_id=? AND h.released_at IS NULL AND h.expires_at>? ORDER BY h.id DESC LIMIT 50""",(u["id"],t))
            return {"holds":[{**hold_view(h),"restaurantId":h["subject_id"],"restaurantName":h["restaurant_name"]} for h in rs]}
        rs=rows(db,"SELECT * FROM fraud_holds WHERE subject_type='user' AND subject_id=? AND released_at IS NULL AND expires_at>? ORDER BY id DESC LIMIT 50",(u["id"],t))
        return {"holds":[hold_view(h) for h in rs]}
