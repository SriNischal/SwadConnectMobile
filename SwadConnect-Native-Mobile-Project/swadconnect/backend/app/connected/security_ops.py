"""Role-scoped account security, authenticator enrollment and privacy controls."""
import secrets
from uuid import UUID
from fastapi import APIRouter, Request, HTTPException, Query, Depends
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from .db import transaction,one,rows,now,load,dump,audit
from .security import actor,token_hash,verify_password,password_hash,event,public_email
from .api import throttle
from .customer_ops import revoke_sessions
from . import mfa,field_crypto,staff_policy
from .validation import fail

router=APIRouter(tags=["Phase 6 security"],dependencies=[Depends(HTTPBearer(auto_error=False))])

class Password(BaseModel):
    password:str=Field(min_length=1,max_length=128)
class Code(BaseModel):
    code:str=Field(pattern=r"^[0-9]{6}$")
class Revoke(Password):
    session_id:UUID|None=None
class PrivacyDecision(Password):
    confirmation: str=Field(max_length=100)
    note: str=Field(min_length=5,max_length=500)

def password_ok(u,body):
    if not verify_password(body.password,u["password"]):fail("Current password is incorrect",403)

@router.get("/auth/security")
def status(request:Request):
    with transaction() as db:
        u=actor(db,request)
        current=token_hash(request.headers["Authorization"][7:])
        # Do not expose session digests (even hashed), user agents, raw addresses or tokens.
        sessions=rows(db,"SELECT session_id,created_at,expires,refresh_until,device,auth_method,digest FROM sessions WHERE user_id=? AND (expires>? OR refresh_until>?) ORDER BY created_at DESC LIMIT 100",(u["id"],now(),now()))
        total=one(db,"SELECT count(*) n FROM sessions WHERE user_id=? AND (expires>? OR refresh_until>?)",(u["id"],now(),now()))["n"]
        staff=staff_policy.managed(db,u["id"]) if u["role"] in ("admin","partner") else None
        rec=mfa.factor(db,u["id"]) if u["role"]=="admin" or staff else None
        return dict(sessions=[dict(id=str(s["session_id"]),createdAt=s["created_at"],expiresAt=s["expires"],renewableUntil=s["refresh_until"] or None,device=s["device"],
                       method=s["auth_method"],current=s["digest"]==current) for s in sessions],
                    activeCount=total,events=rows(db,"SELECT id,event,at FROM security_events WHERE user_id=? ORDER BY id DESC LIMIT 25",(u["id"],)),
                    mfaEnabled=bool(rec and rec["enabled"]),mfaRequired=bool(staff or (u["role"]=="admin" and mfa.required())),managedStaff=bool(staff),
                    encryptionConfigured=field_crypto.key() is not None)

@router.post("/auth/security/revoke")
def revoke(body:Revoke,request:Request):
    throttle(request,"security-revoke",8)
    with transaction(True) as db:
        u=actor(db,request);password_ok(u,body)
        current=token_hash(request.headers["Authorization"][7:])
        if body.session_id is None:
            revoke_sessions(db,u["id"],current)
        else:
            rec=one(db,"SELECT digest FROM sessions WHERE session_id=? AND user_id=?",(body.session_id,u["id"]))
            if not rec:fail("Session not found",404)
            if rec["digest"]==current:fail("Use Sign out for this device",409)
            db.execute("DELETE FROM push_devices WHERE session_digest=?",(rec["digest"],))
            db.execute("DELETE FROM sessions WHERE digest=?",(rec["digest"],))
        event(db,u["id"],"sessions_revoked");audit(db,u["id"],"Account owner revoked sessions")
        return {"ok":True}

@router.post("/auth/security/mfa/start")
def mfa_start(body:Password,request:Request):
    throttle(request,"mfa-enroll",5)
    with transaction(True) as db:
        u=actor(db,request);
        if u["role"]!="admin" and not staff_policy.managed(db,u["id"]):fail("Authenticator enrollment not available",403)
        password_ok(u,body)
        rec=mfa.factor(db,u["id"])
        if rec and rec["enabled"]:fail("Authenticator already enabled. Contact the administrator for recovery.",409)
        secret=mfa.store_pending(db,u["id"])
        return {"secret":secret,"expiresIn":600}

@router.post("/auth/security/mfa/confirm")
def mfa_confirm(body:Code,request:Request):
    throttle(request,"mfa-confirm",8)
    success=False
    with transaction(True) as db:
        u=actor(db,request)
        if u["role"]!="admin" and not staff_policy.managed(db,u["id"]):fail("Authenticator enrollment not available",403)
        success=mfa.check(db,mfa.factor(db,u["id"]),body.code,confirm=True)
        if success:
            revoke_sessions(db,u["id"])
            event(db,u["id"],"mfa_enabled");audit(db,u["id"],"Administrator enabled authenticator MFA")
        else:event(db,u["id"],"mfa_enrollment_failed")
    if not success:fail("Invalid or expired authenticator setup",400)
    return {"enabled":True,"signInRequired":True}

@router.get("/admin/security/events")
def security_events(request:Request,limit:int=Query(ge=1,le=100,default=25),before:int|None=Query(default=None,ge=1)):
    with transaction() as db:
        actor(db,request,"admin")
        items=rows(db,"SELECT id,user_id,event,at FROM security_events WHERE id<? ORDER BY id DESC LIMIT ?",(before or 2**63-1,limit+1))
        return {"items":items[:limit],"nextCursor":items[limit-1]["id"] if len(items)>limit else None}

@router.get("/customer/privacy/profile-export")
def profile_export(request:Request):
    throttle(request,"profile-export",5)
    with transaction() as db:
        u=actor(db,request,"customer")
        uid=u["id"];phone=one(db,"SELECT phone FROM verified_phones WHERE user_id=?",(uid,))
        p=one(db,"SELECT preferences FROM customer_profiles WHERE user_id=?",(uid,))
        return {"profile":{"name":u["name"],"email":public_email(u),"verifiedPhone":phone["phone"] if phone else None},
                "addresses":[load(r["data"]) for r in rows(db,"SELECT data FROM addresses WHERE customer_id=? ORDER BY added_seq",(uid,))],
                "favourites":rows(db,"SELECT restaurant_id,dish_id FROM favourites WHERE customer_id=?",(uid,)),
                "preferences":load(p["preferences"]) if p else {},
                "scope":"Profile data only; order summaries are available separately."}

@router.post("/admin/privacy/{request_id}/process")
def process_privacy(request_id:int,body:PrivacyDecision,request:Request):
    """Explicitly deactivate and erase mutable profile data; retain business evidence.
    Never imply that retained order/support/financial records have been erased.
    """
    throttle(request,"privacy-process",6)
    if body.confirmation!="DEACTIVATE AND ERASE PROFILE":fail("Confirm the exact account deactivation phrase")
    if len(body.note.strip())<5:fail("Enter a review note")
    with transaction(True) as db:
        admin=actor(db,request,"admin");password_ok(admin,body)
        rec=one(db,"SELECT * FROM customer_privacy_requests WHERE id=?",(request_id,))
        if not rec or rec["status"]!="pending":fail("Pending privacy request not found",404)
        uid=rec["user_id"]
        u=one(db,"SELECT id,role,deactivated_at FROM users WHERE id=?",(uid,))
        if not u or u["role"]!="customer" or u["deactivated_at"]:fail("Account unavailable",409)
        if one(db,"SELECT id FROM orders WHERE customer_id=? AND status NOT IN ('delivered','rejected','cancelled') LIMIT 1",(uid,)):
            fail("Resolve active orders before processing",409)
        if one(db,"SELECT id FROM scheduled_orders WHERE customer_id=? AND status='pending' LIMIT 1",(uid,)):
            fail("Resolve scheduled orders before processing",409)
        if one(db,"SELECT g.id FROM group_orders g WHERE g.status='open' AND (g.host_id=? OR EXISTS(SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.customer_id=?)) LIMIT 1",(uid,uid)):
            fail("Resolve open group orders before processing",409)
        if one(db,"SELECT id FROM payment_intents WHERE customer_id=? AND status NOT IN ('completed','refunded') LIMIT 1",(uid,)):
            fail("Resolve outstanding payment/refund reviews before processing",409)
        if one(db,"SELECT 1 FROM customer_order_cases c LEFT JOIN customer_partial_refunds r ON r.case_id=c.id WHERE c.customer_id=? AND (c.status='pending' OR r.status IN ('approved','submitting','pending','review','failed')) LIMIT 1",(uid,)):fail("Resolve order cases and partial refunds before processing",409)
        if one(db,"SELECT id FROM tickets WHERE user_id=? AND id<>? AND status='open' LIMIT 1",(uid,rec["ticket_id"])):
            fail("Resolve other open support cases before processing",409)
        # Preserve historical transactional snapshots, reviews and support/financial records.
        # Erase mutable profile, address, favourite, phone, device and preference records.
        revoke_sessions(db,uid)
        db.execute("DELETE FROM otp_challenges WHERE user_id=?",(uid,))
        for table,column in (("addresses","customer_id"),("favourites","customer_id"),("verified_phones","user_id"),("feature_preferences","user_id"),("reward_codes","user_id")):
            db.execute(f"DELETE FROM {table} WHERE {column}=?",(uid,))
        db.execute("DELETE FROM push_queue WHERE notification_id IN (SELECT id FROM notifications WHERE user_id=?)",(uid,))
        db.execute("DELETE FROM notifications WHERE user_id=?",(uid,))
        db.execute("UPDATE customer_profiles SET preferences='{}' WHERE user_id=?",(uid,))
        db.execute("UPDATE users SET blocked=1,deactivated_at=?,name='Deactivated customer',email=?,password=? WHERE id=?",
                   (now(),"deleted-"+secrets.token_hex(16)+"@invalid.invalid",password_hash(secrets.token_urlsafe(32)),uid))
        db.execute("UPDATE customer_privacy_requests SET status='processed',processed_at=?,processed_by=?,resolution=? WHERE id=?",
                   (now(),admin["id"],body.note.strip(),request_id))
        db.execute("UPDATE tickets SET status='resolved',reply='Account deactivated and mutable profile cleared. Historical business records retained for authorized retention review.' WHERE id=?",(rec["ticket_id"],))
        event(db,uid,"profile_deactivated");audit(db,admin["id"],f"Processed privacy request #{request_id}; retained business records")
        return {"status":"processed","historicalRecordsRetained":True}
