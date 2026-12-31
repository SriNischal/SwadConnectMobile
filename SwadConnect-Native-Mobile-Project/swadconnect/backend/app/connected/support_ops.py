"""Unified support workbench, owner-scoped conversations and governed disputes.
Financial records remain authoritative in order_resolution/finance/payouts.
No support decision directly refunds money or overrides delivery completion.
"""
import base64
import hashlib
import os
from typing import Annotated,Literal
from fastapi import APIRouter,Depends,Query,Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel,Field
from .db import transaction,one,rows,insert,now,audit,notify
from .security import actor
from .api import throttle
from .domain import own_restaurant
from .fraud import report_order,subject as fraud_subject
from .validation import fail,text
from .pagination import page_result,decode,MAX_BIGINT,Cursor
from .support_triage import Queue,QUEUE_SQL,DUE_SQL
from .field_crypto import seal,unseal,key as encryption_key
from .partner_ops import sanitized_image

router=APIRouter(tags=["Advanced support and disputes"],dependencies=[Depends(HTTPBearer(auto_error=False))])
owner_router=APIRouter()
ROOT="/{role}/support-center"
ADMIN="/admin/support-center"
Role=Literal["customer","partner","rider"]
Kind=Literal["general","order_dispute","payment_dispute","delivery_dispute","payout_dispute","fraud_appeal"]
Priority=Literal["normal","high","urgent"]
Stage=Literal["open","in_progress","waiting_for_user"]
Id=Annotated[int,Field(ge=1,le=2**53-1,strict=True)]
Key=Annotated[str,Field(min_length=16,max_length=100,pattern=r"^[A-Za-z0-9._:-]+$")]
Limit=Annotated[int,Query(ge=1,le=50)]
DAY=86400000
QUEUES=["finance","operations","safety_review","onboarding","privacy","customer_support"]
TOPICS=["Order issue","Payment or refund","Payout issue","Safety concern","Verification","Account or approval","Other"]
SUBJECTS={"order_dispute":"Order dispute","payment_dispute":"Payment dispute","delivery_dispute":"Delivery dispute","payout_dispute":"Payout dispute","fraud_appeal":"Safety restriction appeal"}
RESOLUTION_SQL=f"(t.at+greatest(coalesce(st.target_minutes,swad_support_target(swad_support_queue(t.subject)))*4,coalesce(st.target_minutes,swad_support_target(swad_support_queue(t.subject)))+60)*60000)"
SELECT=f"""SELECT t.*,w.kind,w.priority,w.stage,w.assignee_id,w.first_response_at,w.resolved_at,w.escalation_level,w.escalated_at,
 w.version,w.outcome,w.finance_batch_id,w.hold_id,w.updated_at,w.request_key,u.name requester_name,u.role requester_role,
 a.name assignee_name,{QUEUE_SQL} route_queue,{DUE_SQL} response_due,{RESOLUTION_SQL} resolution_due,
 coalesce(st.target_minutes,swad_support_target(swad_support_queue(t.subject))) target_minutes
 FROM tickets t JOIN support_work w ON w.ticket_id=t.id JOIN users u ON u.id=t.user_id
 LEFT JOIN users a ON a.id=w.assignee_id LEFT JOIN support_triage st ON st.ticket_id=t.id"""
class Create(BaseModel):
    kind:Kind="general"
    topic:Literal["Order issue","Payment or refund","Payout issue","Safety concern","Verification","Account or approval","Other"]="Other"
    message:str=Field(min_length=3,max_length=3000)
    order_id:Id|None=None
    restaurant_id:Id|None=None
    finance_batch_id:Id|None=None
    hold_id:Id|None=None
    request_key:Key
class Message(BaseModel):
    message:str=Field(min_length=1,max_length=3000)
    request_key:Key
class Evidence(BaseModel):
    image_base64:str=Field(min_length=4,max_length=4194304)
    caption:str=Field(default="",max_length=120)
    request_key:Key
class Feedback(BaseModel):
    score:int=Field(ge=1,le=5,strict=True)
    comment:str=Field(default="",max_length=500)
class Agent(BaseModel):
    user_id:Id
    queue:Literal["all","finance","operations","safety_review","onboarding","privacy","customer_support"]
    capacity:int=Field(ge=1,le=100,strict=True)
    available:bool
class Assign(BaseModel):
    agent_id:Id|None=None
    expected_version:Id
    note:str=Field(min_length=5,max_length=500)
class Route(BaseModel):
    queue:Queue
    priority:Priority
    stage:Stage
    target_minutes:int=Field(ge=5,le=10080,strict=True)
    note:str=Field(min_length=5,max_length=500)
    expected_version:Id
class Resolve(BaseModel):
    outcome:Literal["resolved","information_provided","referred_to_specialist"]
    note:str=Field(min_length=10,max_length=1000)
    expected_version:Id
class AppealDecision(BaseModel):
    decision:Literal["uphold","release"]
    note:str=Field(min_length=10,max_length=500)
    expected_version:Id
    expected_fraud_version:Id
    confirmation:Literal["INDEPENDENT APPEAL REVIEW"]

def evt(db,tid,action,uid=None,note=""):
    db.execute("INSERT INTO support_events(ticket_id,action,actor_id,note,at) VALUES(?,?,?,?,?)",(tid,action,uid,note,now()))

def entry(db,tid,u=None,lock=False):
    c=one(db,SELECT+" WHERE t.id=?"+(" FOR UPDATE OF t,w" if lock else ""),(tid,))
    if not c or (u and u["role"]!="admin" and c["user_id"]!=u["id"]):fail("Ticket not found",404)
    if u and u["role"]=="partner" and c["restaurant_id"] is not None:
        if not one(db,"SELECT 1 FROM restaurants WHERE id=? AND owner_id=?",(c["restaurant_id"],u["id"])):fail("Ticket not found",404)
    return c

def check_version(c,v):
    if c["version"]!=v:fail("Ticket changed. Refresh before making a decision.",409)

def must_open(c):
    if c["status"]!="open":fail("Ticket is already closed",409)

def required_note(value):
    value=text(value,1000,True)
    if len(value)<5:fail("Enter a meaningful note")
    return value

def protected(db,c):
    tid=c["id"]
    # These legacy cases retain their own decisions and state transitions.
    for table,name in (("customer_order_cases","order_resolution"),("rider_release_requests","rider_release"),("customer_privacy_requests","privacy")):
        if one(db,f"SELECT 1 FROM {table} WHERE ticket_id=?",(tid,)):return name
    return None

def hold_for(db,u,hid,lock=False):
    h=one(db,"SELECT * FROM fraud_holds WHERE id=?"+(" FOR UPDATE" if lock else ""),(hid,))
    if not h:fail("Safety restriction not found",404)
    if u["role"]=="partner":
        if h["subject_type"]!="restaurant" or not one(db,"SELECT 1 FROM restaurants WHERE id=? AND owner_id=?",(h["subject_id"],u["id"])):fail("Safety restriction not found",404)
    elif h["subject_type"]!="user" or h["subject_id"]!=u["id"]:fail("Safety restriction not found",404)
    return h

def batch_for(db,u,bid):
    b=one(db,"SELECT * FROM finance_batches WHERE id=?",(bid,))
    if not b:fail("Payout batch not found",404)
    ok=(u["role"]=="rider" and b["payee_type"]=="rider" and b["payee_id"]==u["id"]) or (u["role"]=="partner" and b["payee_type"]=="restaurant" and one(db,"SELECT 1 FROM restaurants WHERE id=? AND owner_id=?",(b["payee_id"],u["id"])))
    if not ok:fail("Payout batch not found",404)
    return b

def response_status(c,t):
    if c["status"]=="resolved":return "resolved"
    if c["first_response_at"] or c["reply"]:return "responded"
    return "overdue" if c["response_due"]<=t else "waiting"

def public(c,admin=False):
    t=now()
    v=dict(id=c["id"],kind=c["kind"],topic=c["subject"],message=c["message"],orderId=c["order_id"],restaurantId=c["restaurant_id"],batchId=c["finance_batch_id"],holdId=c["hold_id"],
           createdAt=c["at"],updatedAt=c["updated_at"],status="resolved" if c["status"]=="resolved" else c["stage"],priority=c["priority"],queue=c["route_queue"],
           responseDue=c["response_due"],resolutionDue=c["resolution_due"],firstResponseAt=c["first_response_at"],responseStatus=response_status(c,t),
           resolvedAt=c["resolved_at"],resolutionOverdue=c["status"]=="open" and c["resolution_due"]<=t,escalationLevel=c["escalation_level"],outcome=c["outcome"],version=c["version"])
    if admin:v.update(requesterId=c["user_id"],requesterName=c["requester_name"],requesterRole=c["requester_role"],assigneeId=c["assignee_id"],assigneeName=c["assignee_name"],targetMinutes=c["target_minutes"])
    return v

def msg_view(x):return dict(id=x["id"],sender=x["sender_kind"],message=x["body"],at=x["at"])
def evidence_view(x):return dict(id=x["id"],caption=x["caption"],bytes=x["bytes"],at=x["at"],uploadedBy=x["uploader_id"])
def details(db,c,admin=False):
    v=public(c,admin)
    v["protectedWorkflow"]=protected(db,c)
    v["evidenceEnabled"]=encryption_key() is not None
    v["evidence"]=[evidence_view(x) for x in rows(db,"SELECT id,caption,bytes,at,uploader_id FROM support_evidence WHERE ticket_id=? ORDER BY id",(c["id"],))]
    if not admin:
        for e in v["evidence"]:e.pop("uploadedBy",None)
    f=one(db,"SELECT score,comment,at FROM support_feedback WHERE ticket_id=?",(c["id"],))
    v["feedback"]=f
    if c["hold_id"]:
        h=one(db,"SELECT h.id,h.scope,h.expires_at,h.released_at,f.version fraud_version,h.case_id FROM fraud_holds h JOIN fraud_cases f ON f.id=h.case_id WHERE h.id=?",(c["hold_id"],))
        v["appeal"]=dict(holdId=h["id"],scope=h["scope"],expiresAt=h["expires_at"],active=h["released_at"] is None and h["expires_at"]>now())
        if admin:v["appeal"].update(fraudVersion=h["fraud_version"],caseId=h["case_id"])
    if admin:v["events"]=rows(db,"SELECT id,action,actor_id,note,at FROM support_events WHERE ticket_id=? ORDER BY id DESC LIMIT 50",(c["id"],))
    return v

def assignable(db,queue,candidate=None,exclude_ticket=0,lock=False):
    sql="""SELECT a.*,u.name,(SELECT count(*) FROM support_work x JOIN tickets t ON t.id=x.ticket_id
         WHERE x.assignee_id=a.user_id AND t.status='open' AND t.id<>?) workload
         FROM support_agents a JOIN users u ON u.id=a.user_id WHERE a.available AND u.role='admin' AND u.blocked=0
         AND NOT EXISTS(SELECT 1 FROM staff_accounts sf WHERE sf.user_id=u.id) AND (a.queue='all' OR a.queue=?)"""
    args=[exclude_ticket,queue]
    if candidate is not None:sql+=" AND a.user_id=?";args.append(candidate)
    sql+=" AND (SELECT count(*) FROM support_work x JOIN tickets t ON t.id=x.ticket_id WHERE x.assignee_id=a.user_id AND t.status='open' AND t.id<>?)<a.capacity"
    args.append(exclude_ticket)
    sql+=" ORDER BY workload,a.user_id LIMIT 1"+(" FOR UPDATE OF a" if lock else "")
    return one(db,sql,args)

def set_assignee(db,c,uid,by=None,note=""):
    db.execute("UPDATE support_work SET assignee_id=?,version=version+1,updated_at=? WHERE ticket_id=?",(uid,now(),c["id"]))
    evt(db,c["id"],"assigned" if uid else "unassigned",by,note)
    if uid:notify(db,uid,"Support assignment",f"Ticket #{c['id']} requires review.",push=False)

def auto_assign(db,c):
    a=assignable(db,c["route_queue"],exclude_ticket=c["id"],lock=True)
    db.execute("UPDATE support_work SET last_assignment_attempt=? WHERE ticket_id=?",(now(),c["id"]))
    if a:set_assignee(db,c,a["user_id"],note="Automatic queue and capacity routing")
    return bool(a)

@owner_router.get(ROOT+"/tickets")
def own_list(role:Role,request:Request,status:Literal["open","resolved"]|None=None,cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        u=actor(db,request,role);sql=SELECT+" WHERE t.user_id=? AND t.id<?";args=[u["id"],decode(cursor) or MAX_BIGINT]
        if role=="partner":sql+=" AND (t.restaurant_id IS NULL OR EXISTS(SELECT 1 FROM restaurants r WHERE r.id=t.restaurant_id AND r.owner_id=t.user_id))"
        if status:sql+=" AND t.status=?";args.append(status)
        rs=rows(db,sql+" ORDER BY t.id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda data:[public(c) for c in data],lambda c:str(c["id"]))

@owner_router.post(ROOT+"/tickets",status_code=201)
def create(role:Role,body:Create,request:Request):
    throttle(request,"advanced-support-create",12);message=text(body.message,3000,True)
    if len(message)<3:fail("Describe the issue")
    if body.kind in ("order_dispute","payment_dispute","delivery_dispute") and not body.order_id:fail("Select the relevant order")
    if body.kind=="payout_dispute" and (role=="customer" or not body.finance_batch_id):fail("Select your payout batch")
    if (body.kind=="fraud_appeal")!=(body.hold_id is not None) or (body.kind=="payout_dispute")!=(body.finance_batch_id is not None):fail("Reference does not match ticket type")
    if body.kind in ("fraud_appeal","payout_dispute") and body.order_id:fail("Use the restriction or batch reference, not an order")
    if role!="partner" and body.restaurant_id:fail("Restaurant selection is for restaurant partners")
    subj=SUBJECTS.get(body.kind,body.topic)
    with transaction(True) as db:
        u=actor(db,request,role);rid=None
        if body.order_id:
            report_order(db,u,body.order_id)
            if role=="partner":rid=one(db,"SELECT restaurant_id FROM orders WHERE id=?",(body.order_id,))["restaurant_id"]
        if body.finance_batch_id:
            batch=batch_for(db,u,body.finance_batch_id)
            if role=="partner":rid=batch["payee_id"]
        if body.hold_id:
            h=hold_for(db,u,body.hold_id)
            if role=="partner":rid=h["subject_id"]
        if role=="partner":
            if body.restaurant_id:
                own_restaurant(db,u,body.restaurant_id)
                if rid is not None and rid!=body.restaurant_id:fail("Reference belongs to a different restaurant",404)
                rid=body.restaurant_id
            elif rid is None:rid=own_restaurant(db,u)["id"]
        prior=one(db,"SELECT ticket_id FROM support_work WHERE requester_id=? AND request_key=?",(u["id"],body.request_key))
        if prior:
            c=entry(db,prior["ticket_id"],u)
            if (c["kind"],c["subject"],c["message"],c["order_id"],c["restaurant_id"],c["finance_batch_id"],c["hold_id"])!=(body.kind,subj,message,body.order_id,rid,body.finance_batch_id,body.hold_id):fail("Request reference already used",409)
            return details(db,c)
        if body.hold_id:
            if one(db,"SELECT 1 FROM support_work WHERE hold_id=?",(body.hold_id,)):fail("An appeal already exists for this restriction. Open your ticket history.",409)
            if h["released_at"] is not None or h["expires_at"]<=now():fail("This restriction is no longer active; use a general safety concern",409)
        if one(db,"SELECT count(*) n FROM tickets WHERE user_id=? AND at>=?",(u["id"],now()-DAY))["n"]>=30:fail("Daily support ticket limit reached; follow up on an existing ticket",429)
        tid=insert(db,"INSERT INTO tickets(user_id,order_id,restaurant_id,subject,message,at) VALUES(?,?,?,?,?,?)",(u["id"],body.order_id,rid,subj,message,now()))
        db.execute("UPDATE support_work SET kind=?,request_key=?,requester_id=?,finance_batch_id=?,hold_id=? WHERE ticket_id=?",(body.kind,body.request_key,u["id"],body.finance_batch_id,body.hold_id,tid))
        c=entry(db,tid,u);auto_assign(db,c)
        audit(db,u["id"],f"Support ticket #{tid} created")
        return details(db,entry(db,tid,u))

@owner_router.get(ROOT+"/tickets/{tid}")
def own_detail(role:Role,tid:int,request:Request):
    with transaction() as db:
        u=actor(db,request,role);return details(db,entry(db,tid,u))

def get_messages(db,c,cursor,limit):
    rs=rows(db,"SELECT * FROM support_messages WHERE ticket_id=? AND id<? ORDER BY id DESC LIMIT ?",(c["id"],decode(cursor) or MAX_BIGINT,limit+1))
    return page_result(rs,limit,lambda data:[msg_view(x) for x in data],lambda x:str(x["id"]))

def send(db,c,u,body):
    msg=text(body.message,3000,True)
    prior=one(db,"SELECT * FROM support_messages WHERE ticket_id=? AND sender_id=? AND request_key=?",(c["id"],u["id"],body.request_key))
    if prior:
        if prior["body"]!=msg:fail("Message reference already used",409)
        return msg_view(prior)
    must_open(c)
    if one(db,"SELECT count(*) n FROM support_messages WHERE ticket_id=?",(c["id"],))["n"]>=500:fail("Conversation limit reached; contact support for continuation",409)
    staff=u["role"]=="admin";at=now()
    mid=insert(db,"INSERT INTO support_messages(ticket_id,sender_id,sender_kind,body,at,request_key) VALUES(?,?,?,?,?,?)",(c["id"],u["id"],"agent" if staff else "requester",msg,at,body.request_key))
    if staff:
        db.execute("UPDATE support_work SET first_response_at=coalesce(first_response_at,?),version=version+1,updated_at=?,stage='in_progress' WHERE ticket_id=?",(at,at,c["id"]))
        db.execute("UPDATE tickets SET reply=? WHERE id=?",(msg,c["id"]))
        notify(db,c["user_id"],"Support reply",f"Ticket #{c['id']} has a new reply. Open Support centre.",push=False)
    else:
        db.execute("UPDATE support_work SET stage='in_progress',version=version+1,updated_at=? WHERE ticket_id=?",(at,c["id"]))
        if c["assignee_id"]:notify(db,c["assignee_id"],"Support follow-up",f"Ticket #{c['id']} has a new message.",push=False)
    evt(db,c["id"],"agent_reply" if staff else "requester_reply",u["id"])
    return msg_view(one(db,"SELECT * FROM support_messages WHERE id=?",(mid,)))

@owner_router.get(ROOT+"/tickets/{tid}/messages")
def own_messages(role:Role,tid:int,request:Request,cursor:Cursor=None,limit:Limit=30):
    with transaction() as db:
        u=actor(db,request,role);return get_messages(db,entry(db,tid,u),cursor,limit)

@owner_router.post(ROOT+"/tickets/{tid}/messages",status_code=201)
def own_send(role:Role,tid:int,body:Message,request:Request):
    throttle(request,"support-message",30)
    with transaction(True) as db:
        u=actor(db,request,role);return send(db,entry(db,tid,u,True),u,body)

def evidence_add(db,c,u,body):
    if not encryption_key():fail("Secure evidence storage is not configured",503)
    image=sanitized_image(body.image_base64);digest=hashlib.sha256(image).hexdigest();caption=text(body.caption,120)
    old=one(db,"SELECT id,caption,bytes,at,uploader_id,digest FROM support_evidence WHERE ticket_id=? AND uploader_id=? AND request_key=?",(c["id"],u["id"],body.request_key))
    if old:
        if old["digest"]!=digest or old["caption"]!=caption:fail("Evidence reference already used",409)
        return evidence_view(old)
    must_open(c)
    if one(db,"SELECT count(*) n FROM support_evidence WHERE ticket_id=?",(c["id"],))["n"]>=3:fail("Maximum three evidence images per ticket",409)
    encrypted=seal(image,f"swad:support-evidence:v1:{c['id']}:{u['id']}:{digest}")
    eid=insert(db,"INSERT INTO support_evidence(ticket_id,uploader_id,request_key,digest,caption,content,bytes,at) VALUES(?,?,?,?,?,?,?,?)",(c["id"],u["id"],body.request_key,digest,caption,encrypted,len(image),now()))
    db.execute("UPDATE support_work SET version=version+1,updated_at=? WHERE ticket_id=?",(now(),c["id"]))
    evt(db,c["id"],"evidence_added",u["id"]);audit(db,u["id"],f"Support evidence #{eid} added")
    return evidence_view(one(db,"SELECT id,caption,bytes,at,uploader_id FROM support_evidence WHERE id=?",(eid,)))

def evidence_get(db,c,eid):
    x=one(db,"SELECT * FROM support_evidence WHERE id=? AND ticket_id=?",(eid,c["id"]))
    if not x:fail("Evidence not found",404)
    raw=unseal(x["content"],f"swad:support-evidence:v1:{c['id']}:{x['uploader_id']}:{x['digest']}")
    return {"id":eid,"mimeType":"image/jpeg","imageBase64":base64.b64encode(raw).decode()}

@owner_router.post(ROOT+"/tickets/{tid}/evidence",status_code=201)
def own_evidence(role:Role,tid:int,body:Evidence,request:Request):
    throttle(request,"support-evidence",6)
    with transaction(True) as db:
        u=actor(db,request,role);v=evidence_add(db,entry(db,tid,u,True),u,body);v.pop("uploadedBy",None);return v

@owner_router.get(ROOT+"/tickets/{tid}/evidence/{eid}")
def own_evidence_get(role:Role,tid:int,eid:int,request:Request):
    throttle(request,"support-evidence-read",15)
    with transaction() as db:
        u=actor(db,request,role);return evidence_get(db,entry(db,tid,u),eid)

@owner_router.post(ROOT+"/tickets/{tid}/feedback",status_code=201)
def feedback(role:Role,tid:int,body:Feedback,request:Request):
    throttle(request,"support-feedback",12);comment=text(body.comment,500)
    with transaction(True) as db:
        u=actor(db,request,role);c=entry(db,tid,u,True)
        if c["status"]!="resolved":fail("Feedback is available after the ticket is resolved",409)
        old=one(db,"SELECT score,comment,at FROM support_feedback WHERE ticket_id=?",(tid,))
        if old:
            if (old["score"],old["comment"])!=(body.score,comment):fail("Feedback already submitted",409)
            return old
        db.execute("INSERT INTO support_feedback(ticket_id,user_id,score,comment,at) VALUES(?,?,?,?,?)",(tid,u["id"],body.score,comment,now()))
        return one(db,"SELECT score,comment,at FROM support_feedback WHERE ticket_id=?",(tid,))

@router.get(ADMIN+"/dashboard")
def dashboard(request:Request,days:int=7):
    if days not in (7,30):fail("Choose 7 or 30 days")
    with transaction() as db:
        actor(db,request,"admin");t=now()
        rs=rows(db,"SELECT "+QUEUE_SQL+" queue,count(*) n FROM tickets t JOIN support_work w ON w.ticket_id=t.id LEFT JOIN support_triage st ON st.ticket_id=t.id WHERE t.status='open' GROUP BY 1 ORDER BY 1")
        agg=one(db,"""SELECT count(*) FILTER(WHERE t.status='open') open,
          count(*) FILTER(WHERE t.status='open' AND w.assignee_id IS NULL) unassigned,
          count(*) FILTER(WHERE t.status='open' AND w.escalation_level>0) escalated,
          count(*) FILTER(WHERE t.status='open' AND coalesce(t.reply,'')='' AND w.first_response_at IS NULL AND """+DUE_SQL+"""<=?) overdue_response,
          count(*) FILTER(WHERE t.status='open' AND """+RESOLUTION_SQL+"""<=?) overdue_resolution,
          count(*) FILTER(WHERE w.resolved_at>=?) resolved_in_period,
          avg((w.first_response_at-t.at)/60000.0) FILTER(WHERE w.first_response_at>=?) avg_response_minutes
          FROM tickets t JOIN support_work w ON w.ticket_id=t.id LEFT JOIN support_triage st ON st.ticket_id=t.id""",(t,t,t-days*DAY,t-days*DAY))
        rating=one(db,"SELECT count(*) n,avg(score) average FROM support_feedback WHERE at>=?",(t-days*DAY,))
        return dict(days=days,open=agg["open"],unassigned=agg["unassigned"],escalated=agg["escalated"],overdueResponse=agg["overdue_response"],overdueResolution=agg["overdue_resolution"],
          resolvedInPeriod=agg["resolved_in_period"],averageResponseMinutes=float(agg["avg_response_minutes"]) if agg["avg_response_minutes"] is not None else None,
          feedbackCount=rating["n"],averageRating=float(rating["average"]) if rating["average"] is not None else None,queues=rs)

@router.get(ADMIN+"/tickets")
def admin_list(request:Request,status:Literal["open","resolved"]|None=None,queue:Queue|None=None,priority:Priority|None=None,kind:Kind|None=None,
               assigned:Literal["mine","unassigned"]|None=None,escalated:bool=False,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u=actor(db,request,"admin");sql=SELECT+" WHERE t.id<?";args=[decode(cursor) or MAX_BIGINT]
        for field,value in (("t.status",status),(QUEUE_SQL,queue),("w.priority",priority),("w.kind",kind)):
            if value is not None:sql+=" AND "+field+"=?";args.append(value)
        if assigned=="mine":sql+=" AND w.assignee_id=?";args.append(u["id"])
        if assigned=="unassigned":sql+=" AND w.assignee_id IS NULL"
        if escalated:sql+=" AND w.escalation_level>0 AND t.status='open'"
        rs=rows(db,sql+" ORDER BY t.id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda data:[public(c,True) for c in data],lambda c:str(c["id"]))

@router.get(ADMIN+"/tickets/{tid}")
def admin_detail(tid:int,request:Request):
    with transaction() as db:
        u=actor(db,request,"admin");return details(db,entry(db,tid,u),True)

@router.get(ADMIN+"/tickets/{tid}/messages")
def admin_messages(tid:int,request:Request,cursor:Cursor=None,limit:Limit=30):
    with transaction() as db:
        u=actor(db,request,"admin");return get_messages(db,entry(db,tid,u),cursor,limit)

@router.post(ADMIN+"/tickets/{tid}/messages",status_code=201)
def admin_send(tid:int,body:Message,request:Request):
    throttle(request,"support-staff-message",45)
    with transaction(True) as db:
        u=actor(db,request,"admin");return send(db,entry(db,tid,u,True),u,body)

@router.get(ADMIN+"/agents")
def agents(request:Request,cursor:Cursor=None,limit:Limit=30):
    with transaction() as db:
        actor(db,request,"admin")
        rs=rows(db,"""SELECT u.id,u.name,u.blocked,a.queue,a.available,a.capacity,
        (SELECT count(*) FROM support_work w JOIN tickets t ON t.id=w.ticket_id WHERE w.assignee_id=u.id AND t.status='open') workload
        FROM users u LEFT JOIN support_agents a ON a.user_id=u.id WHERE u.role='admin' AND NOT EXISTS(SELECT 1 FROM staff_accounts sf WHERE sf.user_id=u.id) AND u.id<? ORDER BY u.id DESC LIMIT ?""",(decode(cursor) or MAX_BIGINT,limit+1))
        return page_result(rs,limit,lambda data:[dict(id=x["id"],name=x["name"],blocked=bool(x["blocked"]),queue=x["queue"],available=bool(x["available"]),capacity=x["capacity"],workload=x["workload"]) for x in data],lambda x:str(x["id"]))

@router.post(ADMIN+"/agents")
def configure_agent(body:Agent,request:Request):
    throttle(request,"support-agent-config",15)
    with transaction(True) as db:
        u=actor(db,request,"admin")
        if not one(db,"SELECT 1 FROM users WHERE id=? AND role='admin' AND blocked=0 AND NOT EXISTS(SELECT 1 FROM staff_accounts sf WHERE sf.user_id=users.id)",(body.user_id,)):fail("Choose an active administrator",404)
        db.execute("""INSERT INTO support_agents(user_id,queue,capacity,available,updated_at,updated_by) VALUES(?,?,?,?,?,?)
         ON CONFLICT(user_id) DO UPDATE SET queue=excluded.queue,capacity=excluded.capacity,available=excluded.available,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
          (body.user_id,body.queue,body.capacity,body.available,now(),u["id"]))
        audit(db,u["id"],f"Support agent #{body.user_id} routing configuration updated")
        return {"ok":True}

@router.post(ADMIN+"/tickets/{tid}/assign")
def assign(tid:int,body:Assign,request:Request):
    throttle(request,"support-assign",30);note=required_note(body.note)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=entry(db,tid,u,True);check_version(c,body.expected_version);must_open(c)
        if body.agent_id is not None and not assignable(db,c["route_queue"],body.agent_id,tid,True):fail("Agent is unavailable, at capacity or not in the ticket queue",409)
        set_assignee(db,c,body.agent_id,u["id"],note);return details(db,entry(db,tid,u),True)

@router.post(ADMIN+"/tickets/{tid}/route")
def route(tid:int,body:Route,request:Request):
    throttle(request,"support-route-advanced",20);note=required_note(body.note)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=entry(db,tid,u,True);check_version(c,body.expected_version);must_open(c)
        if c["kind"]=="fraud_appeal" and body.queue!="safety_review":fail("Safety appeals remain in safety review",409)
        db.execute("""INSERT INTO support_triage VALUES(?,?,?,?,?,?) ON CONFLICT(ticket_id) DO UPDATE SET queue=excluded.queue,target_minutes=excluded.target_minutes,note=excluded.note,updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
          (tid,body.queue,body.target_minutes,note,u["id"],now()))
        db.execute("UPDATE support_work SET priority=?,stage=?,version=version+1,updated_at=? WHERE ticket_id=?",(body.priority,body.stage,now(),tid))
        if c["assignee_id"] and not assignable(db,body.queue,c["assignee_id"],tid,False):
            set_assignee(db,c,None,u["id"],"Queue changed; assignment returned to queue")
        evt(db,tid,"routed",u["id"],note);audit(db,u["id"],f"Support ticket #{tid} routed")
        return details(db,entry(db,tid,u),True)

@router.post(ADMIN+"/tickets/{tid}/resolve")
def resolve(tid:int,body:Resolve,request:Request):
    throttle(request,"support-resolve",20);note=required_note(body.note)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=entry(db,tid,u,True);check_version(c,body.expected_version);must_open(c)
        if c["kind"]=="fraud_appeal" or protected(db,c):fail("Complete the linked specialized workflow before resolving this ticket",409)
        db.execute("UPDATE support_work SET outcome=?,version=version+1,updated_at=? WHERE ticket_id=?",(body.outcome,now(),tid))
        db.execute("UPDATE tickets SET status='resolved',reply=? WHERE id=?",(note,tid))
        evt(db,tid,"resolved",u["id"],note);audit(db,u["id"],f"Support ticket #{tid} resolved")
        notify(db,c["user_id"],"Support case resolved",f"Ticket #{tid} has been resolved. Review the response and provide feedback.",push=False)
        return details(db,entry(db,tid,u),True)

@router.post(ADMIN+"/tickets/{tid}/appeal")
def decide_appeal(tid:int,body:AppealDecision,request:Request):
    throttle(request,"support-appeal",12);note=required_note(body.note)
    with transaction(True) as db:
        u=actor(db,request,"admin");c=entry(db,tid,u,True);check_version(c,body.expected_version);must_open(c)
        if c["kind"]!="fraud_appeal":fail("Ticket is not a safety appeal",409)
        h=one(db,"SELECT * FROM fraud_holds WHERE id=?",(c["hold_id"],))
        f=one(db,"SELECT * FROM fraud_cases WHERE id=? FOR UPDATE",(h["case_id"],))
        h=one(db,"SELECT * FROM fraud_holds WHERE id=? FOR UPDATE",(h["id"],))
        if f["version"]!=body.expected_fraud_version:fail("Fraud investigation changed. Refresh the appeal.",409)
        # Production/staging: adjudicator cannot be original hold author or confirming reviewer.
        if os.getenv("SWAD_ENVIRONMENT") in ("staging","production") and u["id"] in (h["created_by"],f["reviewer_id"]):
            fail("A different administrator must independently review this appeal",409)
        _,owner,_=fraud_subject(db,h["subject_type"],h["subject_id"])
        if owner!=c["user_id"]:fail("Restriction ownership changed; escalate for independent review",409)
        active=h["released_at"] is None and h["expires_at"]>now()
        if active and body.decision=="release":
            db.execute("UPDATE fraud_holds SET released_at=?,released_by=?,release_note=? WHERE id=?",(now(),u["id"],"Released following support appeal",h["id"]))
            db.execute("UPDATE fraud_cases SET version=version+1 WHERE id=?",(f["id"],))
            from .fraud_rules import case_event
            case_event(db,f["id"],"hold_released",u["id"],f"Support appeal #{tid} reviewed")
            audit(db,u["id"],f"Safety hold #{h['id']} released through appeal #{tid}")
        outcome="appeal_released" if active and body.decision=="release" else "appeal_upheld" if active else "appeal_already_inactive"
        db.execute("UPDATE support_work SET outcome=?,version=version+1,updated_at=? WHERE ticket_id=?",(outcome,now(),tid))
        # Owner receives generic disposition plus reviewer-supplied public note only.
        db.execute("UPDATE tickets SET reply=?,status='resolved' WHERE id=?",(note,tid))
        evt(db,tid,outcome,u["id"],note);audit(db,u["id"],f"Safety appeal #{tid} reviewed: {outcome}")
        notify(db,c["user_id"],"Safety appeal reviewed",f"Ticket #{tid}: {outcome.replace('_',' ')}. Review Support centre and Safety centre.",push=False)
        return details(db,entry(db,tid,u),True)

@router.post(ADMIN+"/tickets/{tid}/evidence",status_code=201)
def admin_evidence(tid:int,body:Evidence,request:Request):
    throttle(request,"support-staff-evidence",10)
    with transaction(True) as db:
        u=actor(db,request,"admin");return evidence_add(db,entry(db,tid,u,True),u,body)

@router.get(ADMIN+"/tickets/{tid}/evidence/{eid}")
def admin_evidence_get(tid:int,eid:int,request:Request):
    throttle(request,"support-evidence-read",20)
    with transaction() as db:
        u=actor(db,request,"admin");return evidence_get(db,entry(db,tid,u),eid)

def maintenance(t=None):
    """Bounded background work; no duplicate escalation notifications on retries."""
    t=now() if t is None else t
    with transaction(True) as db:
        # Deactivated agent assignments go back into the queue (never auto-resolve).
        stale=rows(db,SELECT+""" WHERE t.status='open' AND w.assignee_id IS NOT NULL AND NOT EXISTS
          (SELECT 1 FROM support_agents sa JOIN users au ON au.id=sa.user_id WHERE sa.user_id=w.assignee_id AND sa.available AND au.role='admin' AND au.blocked=0 AND NOT EXISTS(SELECT 1 FROM staff_accounts sf WHERE sf.user_id=au.id) AND (sa.queue='all' OR sa.queue="""+QUEUE_SQL+"""))
          ORDER BY t.id LIMIT 50 FOR UPDATE OF t,w SKIP LOCKED""")
        for c in stale:set_assignee(db,c,None,note="Agent no longer available for queue")
        pending=rows(db,SELECT+" WHERE t.status='open' AND w.assignee_id IS NULL AND w.last_assignment_attempt<=? ORDER BY w.last_assignment_attempt,CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 ELSE 2 END,t.id LIMIT 50 FOR UPDATE OF t,w SKIP LOCKED",(t-60000,))
        for c in pending:auto_assign(db,c)
        due=rows(db,SELECT+" WHERE t.status='open' AND ((w.escalation_level<1 AND w.first_response_at IS NULL AND coalesce(t.reply,'')='' AND "+DUE_SQL+"<=?) OR (w.escalation_level<2 AND "+RESOLUTION_SQL+"<=?)) ORDER BY t.id LIMIT 100 FOR UPDATE OF t,w SKIP LOCKED",(t,t))
        for c in due:
            level=2 if c["resolution_due"]<=t else 1
            db.execute("UPDATE support_work SET escalation_level=?,escalated_at=?,version=version+1,updated_at=? WHERE ticket_id=?",(level,t,t,c["id"]))
            evt(db,c["id"],"resolution_overdue" if level==2 else "response_overdue",note="SLA target missed; manual review required")
            if c["assignee_id"]:notify(db,c["assignee_id"],"Support escalation",f"Ticket #{c['id']} missed its internal target.",push=False)
        return len(due)

# Register specific admin paths before the dynamic role path.
router.include_router(owner_router)
