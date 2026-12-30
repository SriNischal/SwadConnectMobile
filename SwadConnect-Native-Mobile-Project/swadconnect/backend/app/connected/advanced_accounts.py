"""Customer-only rotating refresh, bounded public discovery and account preferences."""
import secrets
from datetime import datetime
from typing import Annotated
from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field, StrictBool
from .api import throttle
from .db import transaction, rows, one, now, load, dump, audit
from .domain import IST, restaurant_public_batch
from .security import actor, token_hash, SESSION_MS, event
from .customer_ops import privacy_record
from .validation import fail

router=APIRouter(tags=["Advanced customer accounts"])
auth=[Depends(HTTPBearer(auto_error=False))]

class Refresh(BaseModel):
    refresh_token: str=Field(pattern=r"^[A-Za-z0-9_-]{54}$")

@router.post("/auth/customer-session/refresh")
def refresh_customer(body:Refresh, request:Request):
    throttle(request,"customer-refresh",30)
    result=None
    with transaction(True) as db:
        s=one(db,"""SELECT s.*, t.used_at,u.blocked,u.role,u.deactivated_at FROM customer_refresh_tokens t
           JOIN sessions s ON s.session_id=t.session_id JOIN users u ON u.id=s.user_id
           WHERE t.digest=? FOR UPDATE OF s""",(token_hash(body.refresh_token),))
        t=now()
        if s and s["role"]=="customer" and s["refresh_until"]>t and not s["blocked"] and not s["deactivated_at"]:
            if s["used_at"] is not None:
                # A consumed refresh token means possible theft. Revoke that family,
                # not every device. Commit before returning 401.
                db.execute("DELETE FROM push_devices WHERE session_digest=?",(s["digest"],))
                db.execute("DELETE FROM sessions WHERE session_id=?",(s["session_id"],))
                event(db,s["user_id"],"refresh_reuse_revoked")
            elif db.execute("UPDATE customer_refresh_tokens SET used_at=? WHERE digest=? AND used_at IS NULL",(t,token_hash(body.refresh_token))).rowcount:
                access=secrets.token_urlsafe(40); refresh=secrets.token_urlsafe(40)
                expires=min(t+SESSION_MS,s["refresh_until"])
                db.execute("UPDATE sessions SET digest=?,expires=? WHERE session_id=?",(token_hash(access),expires,s["session_id"]))
                db.execute("UPDATE push_devices SET session_digest=? WHERE session_digest=?",(token_hash(access),s["digest"]))
                db.execute("INSERT INTO customer_refresh_tokens(digest,session_id,created_at) VALUES(?,?,?)",(token_hash(refresh),s["session_id"],t))
                result={"access_token":access,"refresh_token":refresh,"expires_at":expires,"refresh_expires_at":s["refresh_until"],"token_type":"bearer"}
    if result is None:fail("Session unavailable. Sign in again.",401)
    return result

@router.post("/auth/customer-session/revoke")
def revoke_customer_refresh(body:Refresh,request:Request):
    throttle(request,"customer-refresh-revoke",15)
    with transaction(True) as db:
        s=one(db,"SELECT s.* FROM customer_refresh_tokens t JOIN sessions s ON s.session_id=t.session_id WHERE t.digest=? FOR UPDATE OF s",(token_hash(body.refresh_token),))
        if s:
            db.execute("DELETE FROM push_devices WHERE session_digest=?",(s["digest"],))
            db.execute("DELETE FROM sessions WHERE session_id=?",(s["session_id"],))
            event(db,s["user_id"],"customer_session_revoked")
    return {"ok":True}

@router.get("/public/catalogue")
def guest_catalogue(request:Request, city:Annotated[str|None,Query(max_length=80)]=None,
                    q:Annotated[str|None,Query(max_length=80)]=None, after:Annotated[int,Query(ge=0,le=2**53-1)]=0,
                    limit:Annotated[int,Query(ge=1,le=20)]=12):
    # Public read only: bounded list and sample menu. No personal/customer data,
    # checkout, customer-address serviceability, or write routes are exposed.
    throttle(request,"guest-catalogue",40)
    clauses=["r.status='approved'","r.accepting=1","r.day_off IS DISTINCT FROM ?","r.id>?"]
    args=[datetime.now(IST).date().isoformat(),after]
    if city and city.strip():
        clauses.append("swad_city(r.profile::jsonb->>'city')=swad_city(?)");args.append(city.strip())
    if q and q.strip():
        clauses.append("position(? in lower(concat_ws(' ',r.profile::jsonb->>'name',r.profile::jsonb->>'cuisines')))>0");args.append(q.strip().lower())
    with transaction() as db:
        records=rows(db,"SELECT r.* FROM restaurants r WHERE "+" AND ".join(clauses)+" ORDER BY r.id LIMIT ?",(*args,limit+1))
        result=restaurant_public_batch(db,records[:limit],menu_limit=8)
        return {"items":[{k:r[k] for k in ("id","name","city","area","cuisines","rating","costForTwo","eta","img","menu","accepting")} for r in result],
                "nextCursor":records[limit-1]["id"] if len(records)>limit else None}

class Preferences(BaseModel):
    orders:StrictBool=True
    promotions:StrictBool=False
    security:StrictBool=True

def preferences(db,uid):
    r=one(db,"SELECT data FROM feature_preferences WHERE user_id=? AND scope='0' AND module='notifications'",(uid,))
    values=load(r["data"]) if r else {}
    return {"orders":values.get("orders",True),"promotions":values.get("promo",False),"security":True}

@router.get("/customer/account/preferences",dependencies=auth)
def get_preferences(request:Request):
    with transaction() as db:
        u=actor(db,request,"customer");return preferences(db,u["id"])

@router.post("/customer/account/preferences",dependencies=auth)
def set_preferences(body:Preferences,request:Request):
    with transaction(True) as db:
        u=actor(db,request,"customer")
        existing=one(db,"SELECT data FROM feature_preferences WHERE user_id=? AND scope='0' AND module='notifications'",(u["id"],))
        data=load(existing["data"]) if existing else {}
        data.update({"orders":body.orders,"promo":body.promotions,"security":True})
        db.execute("""INSERT INTO feature_preferences(user_id,scope,module,data,updated_at) VALUES(?,'0','notifications',?,?)
            ON CONFLICT(user_id,scope,module) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at""",(u["id"],dump(data),now()))
        audit(db,u["id"],"Updated notification preferences")
        return preferences(db,u["id"])

@router.get("/customer/account/privacy-status",dependencies=auth)
def privacy_status(request:Request):
    with transaction() as db:
        u=actor(db,request,"customer");uid=u["id"]
        record=privacy_record(db,uid)
        # Reasons match the existing admin processing guard. No self-erasure or
        # promise of historical record deletion.
        checks=[
            ("Active orders","SELECT 1 FROM orders WHERE customer_id=? AND status NOT IN ('delivered','rejected','cancelled') LIMIT 1",(uid,)),
            ("Scheduled orders","SELECT 1 FROM scheduled_orders WHERE customer_id=? AND status='pending' LIMIT 1",(uid,)),
            ("Open group orders","SELECT 1 FROM group_orders g WHERE g.status='open' AND (g.host_id=? OR EXISTS(SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.customer_id=?)) LIMIT 1",(uid,uid)),
            ("Outstanding payments/refunds","SELECT 1 FROM payment_intents WHERE customer_id=? AND status NOT IN ('completed','refunded') LIMIT 1",(uid,)),
            ("Unresolved item claims/refunds","SELECT 1 FROM customer_order_cases c LEFT JOIN customer_partial_refunds r ON r.case_id=c.id WHERE c.customer_id=? AND (c.status='pending' OR r.status IN ('approved','submitting','pending','review','failed')) LIMIT 1",(uid,)),
            ("Open support cases","SELECT 1 FROM tickets WHERE user_id=? AND id<>? AND status='open' LIMIT 1",(uid,record["ticketId"] if record else 0)),
        ]
        return {"request":record,"blockers":[label for label,sql,args in checks if one(db,sql,args)],
                "scope":"Profile deactivation and mutable profile erasure after authorized review; required transactional records may be retained."}
