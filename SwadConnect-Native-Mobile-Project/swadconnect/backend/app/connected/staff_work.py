"""Allowlisted operational tools for managed staff, with minimal response fields."""
import re
from typing import Annotated,Literal
from fastapi import APIRouter,Depends,Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel,Field
from .db import transaction,one,rows,now,load
from .security import actor
from .pagination import Cursor,Limit,decode,MAX_BIGINT,page_result
from .api import throttle
from .validation import fail
from .actions import partner_action
from . import staff_policy as p,support_ops,cache

router=APIRouter(tags=["Scoped staff workspace"],dependencies=[Depends(HTTPBearer(auto_error=False))])
ROOT="/staff/work"
Id=Annotated[int,Field(ge=1,le=2**53-1,strict=True)]
class Prepare(BaseModel):
    action:Literal["accept","ready"]
    eta:Annotated[int,Field(ge=1,le=240,strict=True)]=20
    expected_status:Literal["placed","accepted"]
class Available(BaseModel):
    available:bool
    expected_available:bool
class Reply(BaseModel):
    message:str=Field(min_length=1,max_length=3000)
    request_key:str=Field(min_length=16,max_length=100,pattern=r"^[A-Za-z0-9._:-]+$")

def mask(value):
    # Best-effort redaction of contact patterns in user-entered prose; not a
    # general-purpose PII detector. Structured private fields never selected.
    x=str(value or "")
    x=re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b","[email hidden]",x)
    x=re.sub(r"(?<!\d)(?:\+?\d[ -]?){9,19}(?!\d)","[number hidden]",x)
    return x

def work(db,request,perm):
    u=actor(db,request);a=p.access(db,request,u,perm);return u,a

def order_view(o):
    data=load(o["payload"])
    lines=[{"name":mask(l.get("name","")),"quantity":l.get("qty",0),"options":[mask(x) for x in l.get("options",[])][:20]} for l in data.get("lines",[])[:100]]
    return dict(id=o["id"],restaurantId=o["restaurant_id"],restaurantName=mask(o["restaurant_name"]),status=o["status"],createdAt=o["created_at"],
                lines=lines,prepMinutes=o["prep_minutes"],acceptDeadline=o["accept_deadline"])

@router.get(ROOT+"/orders")
def list_orders(request:Request,status:Literal["placed","accepted","ready","picked","delivered","rejected","cancelled"]|None=None,
                cursor:Cursor=None,limit:Limit=20):
    with transaction() as db:
        u,a=work(db,request,"orders.read");cond,args=p.scope(db,a)
        sql="""SELECT o.id,o.restaurant_id,o.status,o.created_at,o.payload,o.prep_minutes,o.accept_deadline,r.profile::jsonb->>'name' restaurant_name
               FROM orders o JOIN restaurants r ON r.id=o.restaurant_id WHERE o.id<? AND """+cond
        params=[decode(cursor) or MAX_BIGINT,*args]
        if status:sql+=" AND o.status=?";params.append(status)
        rs=rows(db,sql+" ORDER BY o.id DESC LIMIT ?",(*params,limit+1))
        return page_result(rs,limit,lambda xs:[order_view(x) for x in xs],lambda x:str(x["id"]))

@router.post(ROOT+"/orders/{oid}/prepare")
def prepare(oid:int,body:Prepare,request:Request):
    throttle(request,"security-staff-order",40)
    with transaction(True) as db:
        u,a=work(db,request,"orders.prepare");cond,args=p.scope(db,a)
        o=one(db,"SELECT o.id,o.restaurant_id,o.status FROM orders o JOIN restaurants r ON r.id=o.restaurant_id WHERE o.id=? AND "+cond+" FOR UPDATE OF o",(oid,*args))
        if not o:fail("Resource not found",404)
        if o["status"]!=body.expected_status:fail("Order state changed. Refresh before continuing.",409)
        r=p.restaurant(db,a,o["restaurant_id"],True)
        # Existing command contains acceptance/deadline/ready transition validation,
        # order events and notifications. Actual staff ID is the recorded actor.
        if body.action=="accept":partner_action(db,u,r,"acceptOrder",[oid,body.eta])
        else:partner_action(db,u,r,"moveOrder",[oid,"ready"])
        p.evt(db,u["id"],u["id"],"order_"+body.action,"order",oid)
        return {"id":oid,"status":one(db,"SELECT status FROM orders WHERE id=?",(oid,))["status"]}

@router.get(ROOT+"/menu")
def list_menu(request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u,a=work(db,request,"menu.read");cond,args=p.scope(db,a)
        rs=rows(db,"""SELECT d.id,d.restaurant_id,d.data,r.profile::jsonb->>'name' restaurant_name
          FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE d.deleted=0 AND d.id<? AND """+cond+" ORDER BY d.id DESC LIMIT ?",(decode(cursor) or MAX_BIGINT,*args,limit+1))
        def v(x):
            d=load(x["data"]);return dict(id=x["id"],restaurantId=x["restaurant_id"],restaurantName=mask(x["restaurant_name"]),name=mask(d.get("n")),available=bool(d.get("on")),section=mask(d.get("sec")))
        return page_result(rs,limit,lambda xs:[v(x) for x in xs],lambda x:str(x["id"]))

@router.post(ROOT+"/menu/{did}/availability")
def availability(did:int,body:Available,request:Request):
    throttle(request,"security-staff-menu",30)
    with transaction(True) as db:
        u,a=work(db,request,"menu.availability");cond,args=p.scope(db,a)
        d=one(db,"SELECT d.* FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE d.id=? AND d.deleted=0 AND "+cond+" FOR UPDATE OF d",(did,*args))
        if not d:fail("Resource not found",404)
        if bool(load(d["data"]).get("on"))!=body.expected_available:fail("Menu availability changed. Refresh before continuing.",409)
        r=p.restaurant(db,a,d["restaurant_id"],True)
        partner_action(db,u,r,"restockDish" if body.available else "snoozeDish",[did] if body.available else [did,""])
        p.evt(db,u["id"],u["id"],"menu_availability","dish",did)
    cache.invalidate_catalogue()
    return {"id":did,"available":body.available}

def support_sql(db,a):
    cond,args=p.scope(db,a)
    # Cases without a restaurant are available ONLY to globally scoped platform
    # support roles. Do not expose finance, privacy, onboarding or safety cases,
    # evidence objects, requester identities, or specialized linked workflows.
    base=""" FROM tickets t JOIN support_work w ON w.ticket_id=t.id
       LEFT JOIN support_triage st ON st.ticket_id=t.id LEFT JOIN orders o ON o.id=t.order_id
       LEFT JOIN restaurants r ON r.id=coalesce(o.restaurant_id,t.restaurant_id)
       WHERE coalesce(st.queue,swad_support_queue(t.subject)) IN ('customer_support','operations')
       AND w.kind IN ('general','order_dispute','delivery_dispute')
       AND NOT EXISTS(SELECT 1 FROM customer_order_cases c WHERE c.ticket_id=t.id)
       AND NOT EXISTS(SELECT 1 FROM customer_privacy_requests c WHERE c.ticket_id=t.id)
       AND NOT EXISTS(SELECT 1 FROM rider_release_requests c WHERE c.ticket_id=t.id)
       AND """+cond
    return base,args

@router.get(ROOT+"/support")
def support_list(request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u,a=work(db,request,"support.read");base,args=support_sql(db,a)
        rs=rows(db,"SELECT t.id,t.subject,t.status,t.at,w.priority,w.stage"+base+" AND t.id<? ORDER BY t.id DESC LIMIT ?",(*args,decode(cursor) or MAX_BIGINT,limit+1))
        return page_result(rs,limit,lambda xs:[dict(id=x["id"],topic=mask(x["subject"]),status=x["status"],at=x["at"],priority=x["priority"],stage=x["stage"]) for x in xs],lambda x:str(x["id"]))

def support_entry(db,a,tid,lock=False):
    base,args=support_sql(db,a)
    t=one(db,"SELECT t.id,t.subject,t.message,t.status,t.at,w.priority"+base+" AND t.id=?"+(" FOR UPDATE OF t,w" if lock else ""),(*args,tid))
    if not t:fail("Resource not found",404)
    return t

@router.get(ROOT+"/support/{tid}")
def support_detail(tid:int,request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u,a=work(db,request,"support.read");t=support_entry(db,a,tid)
        messages=rows(db,"SELECT id,sender_kind,body,at FROM support_messages WHERE ticket_id=? AND id<? ORDER BY id DESC LIMIT ?",(tid,decode(cursor) or MAX_BIGINT,limit+1))
        return {"id":tid,"topic":mask(t["subject"]),"message":mask(t["message"]),"status":t["status"],"priority":t["priority"],
           "thread":page_result(messages,limit,lambda xs:[dict(id=x["id"],sender=x["sender_kind"],message=mask(x["body"]),at=x["at"]) for x in xs],lambda x:str(x["id"]))}

@router.post(ROOT+"/support/{tid}/reply",status_code=201)
def support_reply(tid:int,body:Reply,request:Request):
    throttle(request,"security-staff-support",30)
    with transaction(True) as db:
        u,a=work(db,request,"support.reply")
        support_entry(db,a,tid,True)
        # Actual staff account is audit actor; only eligible non-financial,
        # non-safety support conversation, never generic closure/evidence.
        msg=support_ops.send(db,support_ops.entry(db,tid,u,True),u,body)
        p.evt(db,u["id"],u["id"],"support_reply","ticket",tid)
        return {**msg,"message":mask(msg["message"])}

@router.get(ROOT+"/finance")
def finance_list(request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u,a=work(db,request,"finance.read");cond,args=p.scope(db,a)
        # Regional scope does not infer the scope of a rider settlement from
        # individual orders. Only global platform finance can list rider totals.
        if a["scope_kind"]!="global" or a["owner_id"] is not None:cond="b.payee_type='restaurant' AND ("+cond+")"
        rs=rows(db,"""SELECT b.id,b.payee_type,b.status,b.amount_paise,b.environment,b.created_at,b.paid_at
            FROM finance_batches b LEFT JOIN restaurants r ON b.payee_type='restaurant' AND b.payee_id=r.id
            WHERE b.id<? AND """+cond+" ORDER BY b.id DESC LIMIT ?",(decode(cursor) or MAX_BIGINT,*args,limit+1))
        return page_result(rs,limit,lambda xs:xs,lambda x:str(x["id"]))

@router.get(ROOT+"/analytics")
def analytics(request:Request,days:int=7):
    if days not in (7,30):fail("Choose 7 or 30 days")
    with transaction() as db:
        u,a=work(db,request,"analytics.read");cond,args=p.scope(db,a)
        return dict(days=days,**one(db,"""SELECT count(*) orders,count(*) FILTER(WHERE o.status='delivered') delivered,
           count(*) FILTER(WHERE o.status IN ('cancelled','rejected')) cancelled,count(DISTINCT o.restaurant_id) restaurants
           FROM orders o JOIN restaurants r ON r.id=o.restaurant_id WHERE o.created_at>=? AND """+cond,(now()-days*86400000,*args)))

@router.get(ROOT+"/security")
def security(request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u,a=work(db,request,"security.read")
        # Global compliance sees managed access events; regional compliance
        # sees own events plus resource-linked events whose restaurant matches scope.
        args=[decode(cursor) or MAX_BIGINT]
        sql="SELECT e.id,e.action,e.resource_type,e.resource_id,e.at FROM staff_access_events e WHERE e.id<?"
        if a["scope_kind"]!="global" or a["owner_id"] is not None:
            cond,bind=p.scope(db,a)
            sql+=""" AND (e.staff_id=? OR EXISTS(SELECT 1 FROM restaurants r WHERE ("""+cond+""") AND r.id=CASE e.resource_type
                 WHEN 'order' THEN (SELECT restaurant_id FROM orders WHERE id=e.resource_id)
                 WHEN 'dish' THEN (SELECT restaurant_id FROM dishes WHERE id=e.resource_id)
                 WHEN 'ticket' THEN (SELECT coalesce(o.restaurant_id,t.restaurant_id) FROM tickets t LEFT JOIN orders o ON o.id=t.order_id WHERE t.id=e.resource_id)
                 ELSE NULL END))"""
            args.extend([u["id"],*bind])
        rs=rows(db,sql+" ORDER BY e.id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda xs:xs,lambda x:str(x["id"]))
