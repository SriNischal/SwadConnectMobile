"""Managed staff lifecycle, immutable permission roles and independent reviews."""
import os
from typing import Annotated,Literal
from fastapi import APIRouter,Depends,Request,Query
from fastapi.security import HTTPBearer
from pydantic import BaseModel,Field
from .db import transaction,one,rows,insert,now,dump,audit
from .security import actor,create_user,verify_password,password_hash,event
from .customer_ops import revoke_sessions
from .api import throttle
from .pagination import Cursor,Limit,decode,MAX_BIGINT,page_result
from .validation import fail,text
from . import staff_policy as p

router=APIRouter(tags=["Enterprise staff access"],dependencies=[Depends(HTTPBearer(auto_error=False))])
ROOT="/staff/manage"
Id=Annotated[int,Field(ge=1,le=2**53-1,strict=True)]
Key=Annotated[str,Field(min_length=16,max_length=100,pattern=r"^[A-Za-z0-9._:-]+$")]
Pass=Annotated[str,Field(min_length=1,max_length=128)]
Strong=Annotated[str,Field(min_length=12,max_length=128)]
Department=Literal["operations","support","finance","compliance","marketing","kitchen","management"]
ScopeKind=Literal["global","city","zone","restaurant"]
DAY=86400000

class RoleCreate(BaseModel):
    name:str=Field(min_length=2,max_length=80)
    department:Department
    permissions:list[str]=Field(min_length=1,max_length=9)
    password:Pass
class Grant(BaseModel):
    role_id:Id
    scope_kind:ScopeKind
    city:str|None=Field(default=None,max_length=100)
    zone_id:Id|None=None
    restaurant_id:Id|None=None
class NewStaff(Grant):
    name:str=Field(min_length=2,max_length=100)
    email:str=Field(min_length=3,max_length=254)
    temporary_password:Strong
    password:Pass
    reason:str=Field(min_length=10,max_length=500)
    request_key:Key
class Change(BaseModel):
    kind:Literal["activate","change_grant","enable","emergency","reset_credentials"]
    grant:Grant|None=None
    permission:str|None=Field(default=None,max_length=32)
    duration_minutes:Annotated[int,Field(ge=5,le=60,strict=True)]|None=None
    expected_version:Id
    reason:str=Field(min_length=10,max_length=500)
    request_key:Key
    password:Pass
class Review(BaseModel):
    decision:Literal["approve","reject"]
    note:str=Field(min_length=10,max_length=500)
    password:Pass
    temporary_password:Strong|None=None
    confirmation:Literal["INDEPENDENT STAFF ACCESS REVIEW"]
class Disable(BaseModel):
    expected_version:Id
    password:Pass
    reason:str=Field(min_length=10,max_length=500)
class InitialPassword(BaseModel):
    current_password:Pass
    new_password:Strong
class RevokeTemporary(BaseModel):
    permission:str=Field(min_length=1,max_length=32)
    expected_version:Id
    reason:str=Field(min_length=10,max_length=500)
    password:Pass

def manager(db,request,root_only=False):
    u=actor(db,request)
    if u["role"] not in ("admin","partner") or p.managed(db,u["id"]) or (root_only and u["role"]!="admin"):
        fail("Staff management requires an authorized owner or administrator",403)
    if u["role"]=="admin" and os.getenv("SWAD_ENVIRONMENT") in ("staging","production") and u["session_method"]!="password_totp":
        fail("Administrator authenticator sign-in required for staff management",403)
    return u

def check_password(u,pw):
    if not verify_password(pw,u["password"]):fail("Current password is incorrect",403)

def note(value):
    v=text(value,500,True)
    if len(v)<10:fail("Enter a meaningful reason of at least 10 characters")
    return v

def owner(u):return u["id"] if u["role"]=="partner" else None

def staff(db,uid,u,lock=False):
    a=one(db,"""SELECT a.*,r.name role_name,r.department,r.permissions,r.owner_id role_owner,
      x.name,x.email,x.blocked FROM staff_accounts a JOIN staff_roles r ON r.id=a.role_id JOIN users x ON x.id=a.user_id
      WHERE a.user_id=?"""+(" FOR UPDATE OF a,x" if lock else ""),(uid,))
    if not a or (u["role"]=="partner" and a["owner_id"]!=u["id"]):fail("Staff account not found",404)
    return a

def view(a):
    return dict(userId=a["user_id"],name=a["name"],email=a["email"],ownerId=a["owner_id"],roleId=a["role_id"],roleName=a["role_name"],
        department=a["department"],scopeKind=a["scope_kind"],city=a["city"],zoneId=a["zone_id"],restaurantId=a["restaurant_id"],
        status=a["status"],version=a["version"],mustChangePassword=a["must_change_password"],blocked=bool(a["blocked"]),
        permissions=sorted(a["permissions"]),createdAt=a["created_at"])

def role_view(r):return dict(id=r["id"],name=r["name"],ownerId=r["owner_id"],department=r["department"],permissions=sorted(r["permissions"]))

def grant_values(db,g,org):
    r=one(db,"SELECT * FROM staff_roles WHERE id=?",(g.role_id,))
    if not r or r["owner_id"]!=org:fail("Permission role not found",404)
    if (g.scope_kind=="city")!=(g.city is not None) or (g.scope_kind=="zone")!=(g.zone_id is not None) or (g.scope_kind=="restaurant")!=(g.restaurant_id is not None):
        fail("Provide only the reference matching the selected scope")
    if org is not None and g.scope_kind!="restaurant":fail("Restaurant team accounts must be restaurant-scoped",403)
    city=None
    if g.scope_kind=="city":
        city=one(db,"SELECT swad_city(?) city",(text(g.city,100,True),))["city"]
        if not city or not one(db,"SELECT 1 FROM restaurants WHERE swad_city(profile::jsonb->>'city')=? LIMIT 1",(city,)):fail("Restaurant city not found",404)
    if g.scope_kind=="zone" and not one(db,"SELECT 1 FROM delivery_zones WHERE id=?",(g.zone_id,)):fail("Delivery zone not found",404)
    if g.scope_kind=="restaurant":
        rest=one(db,"SELECT id,owner_id FROM restaurants WHERE id=?",(g.restaurant_id,))
        if not rest or org is not None and rest["owner_id"]!=org:fail("Restaurant not found",404)
    return dict(role_id=g.role_id,scope_kind=g.scope_kind,city=city,zone_id=g.zone_id,restaurant_id=g.restaurant_id)

def req_view(r,db):
    proposed=None
    role_id=r["payload"].get("role_id")
    if role_id:
        role=one(db,"SELECT * FROM staff_roles WHERE id=?",(role_id,))
        if role:proposed=role_view(role)
    return dict(proposedRole=proposed,id=r["id"],staffId=r["staff_id"],staffName=r.get("staff_name"),kind=r["kind"],payload=r["payload"],
       staffVersion=r["staff_version"],requestKey=r["request_key"],requestedBy=r["requested_by"],requestedAt=r["requested_at"],
       expiresAt=r["expires_at"],reason=r["reason"],status="expired" if r["status"]=="pending" and r["expires_at"]<=now() else r["status"],
       reviewedBy=r["reviewed_by"],reviewedAt=r["reviewed_at"],reviewNote=r["review_note"])

def request_row(db,rid):return one(db,"SELECT q.*,u.name staff_name FROM staff_access_requests q JOIN users u ON u.id=q.staff_id WHERE q.id=?",(rid,))

def ensure_version(a,v):
    if a["version"]!=v:fail("Staff access changed. Refresh before continuing.",409)

def expire_pending(db,uid):
    db.execute("UPDATE staff_access_requests SET status='expired' WHERE staff_id=? AND status='pending' AND expires_at<=?",(uid,now()))

def request_new(db,u,a,kind,payload,key,reason):
    expire_pending(db,a["user_id"])
    if one(db,"SELECT 1 FROM staff_access_requests WHERE staff_id=? AND status='pending'",(a["user_id"],)):fail("A staff access request is already pending",409)
    rid=insert(db,"""INSERT INTO staff_access_requests(staff_id,kind,payload,staff_version,request_key,requested_by,requested_at,expires_at,reason)
                VALUES(?,?,?::jsonb,?,?,?,?,?,?)""",(a["user_id"],kind,dump(payload),a["version"],key,u["id"],now(),now()+DAY,reason))
    p.evt(db,u["id"],a["user_id"],"access_requested","request",rid)
    audit(db,u["id"],f"Staff access request #{rid} created")
    return req_view(request_row(db,rid),db)

def find_replay(db,u,key):
    return one(db,"SELECT * FROM staff_access_requests WHERE requested_by=? AND request_key=?",(u["id"],key))

def clear_grants(db,uid):
    db.execute("UPDATE staff_temporary_permissions SET revoked_at=? WHERE staff_id=? AND revoked_at IS NULL",(now(),uid))
    revoke_sessions(db,uid)

@router.get(ROOT+"/context")
def manage_context(request:Request):
    with transaction() as db:
        u=manager(db,request)
        # Choices are bounded lists, not unrestricted full-table snapshots.
        return dict(userId=u["id"],root=u["role"]=="admin",
            permissions=sorted(p.PERMISSIONS if u["role"]=="admin" else p.PARTNER_PERMISSIONS),
            restaurants=rows(db,"SELECT id,profile::jsonb->>'name' name,profile::jsonb->>'city' city,profile::jsonb->>'area' area FROM restaurants"+
            (" WHERE owner_id=?" if u["role"]=="partner" else "")+" ORDER BY id DESC LIMIT 100",(u["id"],) if u["role"]=="partner" else ()),
            zones=rows(db,"SELECT id,city,area FROM delivery_zones ORDER BY id DESC LIMIT 100") if u["role"]=="admin" else [])

@router.get(ROOT+"/roles")
def list_roles(request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u=manager(db,request)
        rs=rows(db,"SELECT * FROM staff_roles WHERE owner_id IS NOT DISTINCT FROM ? AND id<? ORDER BY id DESC LIMIT ?",(owner(u),decode(cursor) or MAX_BIGINT,limit+1))
        return page_result(rs,limit,lambda xs:[role_view(x) for x in xs],lambda x:str(x["id"]))

@router.post(ROOT+"/roles",status_code=201)
def create_role(body:RoleCreate,request:Request):
    throttle(request,"security-staff-role",10)
    with transaction(True) as db:
        u=manager(db,request);check_password(u,body.password)
        perms=set(body.permissions)
        if len(perms)!=len(body.permissions) or not perms<=(p.PERMISSIONS if u["role"]=="admin" else p.PARTNER_PERMISSIONS):
            fail("Select valid permissions for this role")
        if any(k in perms and v not in perms for k,v in p.DEPENDENCIES.items()):fail("Write permissions require the matching read permission")
        role_name=text(body.name,80,True)
        if len(role_name)<2:fail("Role name must be at least two characters")
        rid=insert(db,"INSERT INTO staff_roles(owner_id,name,department,permissions,created_by,created_at) VALUES(?,?,?,?,?,?)",
                   (owner(u),role_name,body.department,sorted(perms),u["id"],now()))
        p.evt(db,u["id"],None,"role_created","role",rid);audit(db,u["id"],f"Immutable staff role #{rid} created")
        return role_view(one(db,"SELECT * FROM staff_roles WHERE id=?",(rid,)))

@router.get(ROOT+"/accounts")
def list_staff(request:Request,status:Literal["pending","active","disabled"]|None=None,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u=manager(db,request)
        sql="""SELECT a.*,r.name role_name,r.department,r.permissions,r.owner_id role_owner,x.name,x.email,x.blocked
               FROM staff_accounts a JOIN staff_roles r ON r.id=a.role_id JOIN users x ON x.id=a.user_id WHERE a.user_id<?"""
        args=[decode(cursor) or MAX_BIGINT]
        if u["role"]=="partner":sql+=" AND a.owner_id=?";args.append(u["id"])
        if status:sql+=" AND a.status=?";args.append(status)
        rs=rows(db,sql+" ORDER BY a.user_id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda xs:[view(x) for x in xs],lambda x:str(x["user_id"]))

@router.post(ROOT+"/accounts",status_code=201)
def create_staff(body:NewStaff,request:Request):
    throttle(request,"security-staff-create",10)
    with transaction(True) as db:
        u=manager(db,request);check_password(u,body.password)
        org=owner(u);g=grant_values(db,body,org);why=note(body.reason)
        prior=find_replay(db,u,body.request_key)
        if prior:
            a=staff(db,prior["staff_id"],u)
            if prior["kind"]!="activate" or prior["payload"]!=g or prior["reason"]!=why or a["name"]!=body.name.strip() or a["email"]!=body.email.strip().lower():
                fail("Request reference already used",409)
            return req_view(request_row(db,prior["id"]),db)
        # Only create a new managed identity. An existing owner, customer, rider
        # or administrator can never be converted into a scoped identity here.
        new=create_user(db,body.email,body.name,body.temporary_password,"partner" if org is not None else "admin")
        uid=new["id"];t=now()
        db.execute("UPDATE users SET blocked=1 WHERE id=?",(uid,))
        db.execute("""INSERT INTO staff_accounts(user_id,owner_id,role_id,scope_kind,city,zone_id,restaurant_id,status,created_by,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,'pending',?,?,?)""",(uid,org,g["role_id"],g["scope_kind"],g["city"],g["zone_id"],g["restaurant_id"],u["id"],t,t))
        p.evt(db,u["id"],uid,"staff_created","staff",uid)
        return request_new(db,u,staff(db,uid,u), "activate",g,body.request_key,why)

@router.get(ROOT+"/accounts/{uid}")
def account_detail(uid:int,request:Request):
    with transaction() as db:
        u=manager(db,request);a=staff(db,uid,u)
        v=view(a);v["temporaryPermissions"]=rows(db,"SELECT permission,expires_at,revoked_at FROM staff_temporary_permissions WHERE staff_id=? ORDER BY permission",(uid,))
        v["sessions"]=rows(db,"SELECT session_id::text id,created_at,expires,device,auth_method FROM sessions WHERE user_id=? AND expires>? ORDER BY created_at DESC LIMIT 100",(uid,now()))
        v["mfaEnabled"]=bool(one(db,"SELECT 1 FROM admin_mfa WHERE user_id=? AND enabled",(uid,)))
        return v

@router.post(ROOT+"/accounts/{uid}/requests",status_code=201)
def change_staff(uid:int,body:Change,request:Request):
    throttle(request,"security-staff-request",15)
    with transaction(True) as db:
        u=manager(db,request);check_password(u,body.password);a=staff(db,uid,u,True);why=note(body.reason)
        if body.kind=="change_grant":
            if not body.grant or body.permission is not None or body.duration_minutes is not None:fail("Provide a replacement role and scope")
            payload=grant_values(db,body.grant,a["owner_id"])
        elif body.kind=="activate":
            if body.grant is not None or body.permission is not None or body.duration_minutes is not None:fail("Unexpected replacement fields")
            payload=grant_values(db,Grant(role_id=a["role_id"],scope_kind=a["scope_kind"],city=a["city"],zone_id=a["zone_id"],restaurant_id=a["restaurant_id"]),a["owner_id"])
        elif body.kind=="emergency":
            if body.grant is not None or body.permission not in p.EMERGENCY or body.duration_minutes is None:fail("Select a bounded temporary permission and duration")
            if a["owner_id"] is not None and body.permission not in p.PARTNER_PERMISSIONS:fail("Permission unavailable for a restaurant staff account",403)
            payload={"permission":body.permission,"duration_minutes":body.duration_minutes}
        else:
            if body.grant is not None or body.permission is not None or body.duration_minutes is not None:fail("Unexpected grant or emergency fields")
            payload={}
        prior=find_replay(db,u,body.request_key)
        if prior:
            if (prior["staff_id"],prior["kind"],prior["payload"],prior["reason"])!=(uid,body.kind,payload,why):fail("Request reference already used",409)
            return req_view(request_row(db,prior["id"]),db)
        ensure_version(a,body.expected_version)
        if body.kind=="enable" and a["status"]!="disabled":fail("Only disabled staff can be reenabled",409)
        if body.kind=="activate" and a["status"]!="pending":fail("Only pending staff can request activation",409)
        if body.kind not in ("enable","activate") and a["status"]!="active":fail("Staff account must be active",409)
        if body.kind=="emergency":
            perms=p.effective(db,a)
            if body.permission in perms:fail("Permission is already granted",409)
            if body.permission in p.DEPENDENCIES and p.DEPENDENCIES[body.permission] not in perms:fail("Matching read permission required",409)
        return request_new(db,u,a,body.kind,payload,body.request_key,why)

@router.get(ROOT+"/requests")
def requests_list(request:Request,status:Literal["pending","approved","rejected","expired","superseded"]|None=None,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u=manager(db,request)
        sql="SELECT q.*,x.name staff_name FROM staff_access_requests q JOIN staff_accounts a ON a.user_id=q.staff_id JOIN users x ON x.id=q.staff_id WHERE q.id<?"
        args=[decode(cursor) or MAX_BIGINT]
        if u["role"]=="partner":sql+=" AND a.owner_id=?";args.append(u["id"])
        if status=="pending":sql+=" AND q.status='pending' AND q.expires_at>?";args.append(now())
        elif status=="expired":sql+=" AND (q.status='expired' OR (q.status='pending' AND q.expires_at<=?))";args.append(now())
        elif status:sql+=" AND q.status=?";args.append(status)
        rs=rows(db,sql+" ORDER BY q.id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda xs:[req_view(x,db) for x in xs],lambda x:str(x["id"]))

@router.post(ROOT+"/requests/{rid}/review")
def review(rid:int,body:Review,request:Request):
    throttle(request,"security-staff-review",15)
    with transaction(True) as db:
        u=manager(db,request,True);check_password(u,body.password);why=note(body.note)
        q=one(db,"SELECT * FROM staff_access_requests WHERE id=? FOR UPDATE",(rid,))
        if not q:fail("Access request not found",404)
        if q["requested_by"]==u["id"] or q["staff_id"]==u["id"]:fail("An independent administrator must review this request",403)
        wanted="approved" if body.decision=="approve" else "rejected"
        if q["status"]!="pending":
            if q["status"]==wanted and q["reviewed_by"]==u["id"] and q["review_note"]==why:return req_view(request_row(db,rid),db)
            fail("Access request is no longer pending",409)
        if q["expires_at"]<=now():fail("Access request expired; submit another",409)
        a=staff(db,q["staff_id"],u,True);ensure_version(a,q["staff_version"])
        uid=a["user_id"];payload=q["payload"];t=now();kind=q["kind"]
        if body.decision=="approve":
            if kind in ("activate","change_grant","enable"):
                g=grant_values(db,Grant(**payload) if kind!="enable" else Grant(role_id=a["role_id"],scope_kind=a["scope_kind"],city=a["city"],zone_id=a["zone_id"],restaurant_id=a["restaurant_id"]),a["owner_id"])
                expected={"activate":"pending","change_grant":"active","enable":"disabled"}[kind]
                if a["status"]!=expected:fail("Staff state changed",409)
                db.execute("UPDATE staff_accounts SET role_id=?,scope_kind=?,city=?,zone_id=?,restaurant_id=?,status='active' WHERE user_id=?",
                           (g["role_id"],g["scope_kind"],g["city"],g["zone_id"],g["restaurant_id"],uid))
                db.execute("UPDATE users SET blocked=0 WHERE id=?",(uid,));clear_grants(db,uid)
            elif kind=="emergency":
                perm=payload["permission"];mins=payload["duration_minutes"]
                if not p.eligible(db,a) or perm not in p.EMERGENCY or perm in p.effective(db,a) or not 5<=mins<=60:fail("Temporary grant no longer eligible",409)
                if perm in p.DEPENDENCIES and p.DEPENDENCIES[perm] not in p.effective(db,a):fail("Matching read permission required",409)
                db.execute("""INSERT INTO staff_temporary_permissions(staff_id,permission,request_id,expires_at) VALUES(?,?,?,?)
                    ON CONFLICT(staff_id,permission) DO UPDATE SET request_id=excluded.request_id,expires_at=excluded.expires_at,revoked_at=NULL""",
                    (uid,perm,rid,t+mins*60000))
            elif kind=="reset_credentials":
                if a["status"]!="active" or body.temporary_password is None:fail("Supply a new private temporary password for the identity-verified staff member")
                db.execute("UPDATE users SET password=? WHERE id=?",(password_hash(body.temporary_password),uid))
                db.execute("UPDATE staff_accounts SET must_change_password=true WHERE user_id=?",(uid,))
                db.execute("DELETE FROM admin_mfa WHERE user_id=?",(uid,));db.execute("UPDATE otp_challenges SET used=1 WHERE user_id=?",(uid,));clear_grants(db,uid)
            else:fail("Unknown access request",409)
            db.execute("UPDATE staff_accounts SET version=version+1,updated_at=? WHERE user_id=?",(t,uid))
        if body.temporary_password is not None and (kind!="reset_credentials" or body.decision!="approve"):fail("Temporary password only allowed for a reviewed reset")
        # Rejected activation deliberately stays blocked; owner may disable it, and
        # another independent enable review can activate after verification.
        db.execute("UPDATE staff_access_requests SET status=?,reviewed_by=?,reviewed_at=?,review_note=? WHERE id=?",(wanted,u["id"],t,why,rid))
        p.evt(db,u["id"],uid,"access_"+wanted,"request",rid);audit(db,u["id"],f"Staff access request #{rid} {wanted}")
        return req_view(request_row(db,rid),db)

@router.post(ROOT+"/accounts/{uid}/disable")
def disable(uid:int,body:Disable,request:Request):
    throttle(request,"security-staff-disable",15)
    with transaction(True) as db:
        u=manager(db,request);check_password(u,body.password);why=note(body.reason);a=staff(db,uid,u,True);ensure_version(a,body.expected_version)
        db.execute("UPDATE staff_accounts SET status='disabled',version=version+1,updated_at=? WHERE user_id=?",(now(),uid))
        db.execute("UPDATE users SET blocked=1 WHERE id=?",(uid,));clear_grants(db,uid)
        db.execute("UPDATE staff_access_requests SET status='superseded' WHERE staff_id=? AND status='pending'",(uid,))
        p.evt(db,u["id"],uid,"staff_disabled","staff",uid,why);audit(db,u["id"],f"Staff account #{uid} disabled")
        return view(staff(db,uid,u))

@router.post(ROOT+"/accounts/{uid}/revoke-sessions")
def revoke_staff_sessions(uid:int,body:Disable,request:Request):
    throttle(request,"security-staff-revoke",15)
    with transaction(True) as db:
        u=manager(db,request);check_password(u,body.password);why=note(body.reason);a=staff(db,uid,u,True);ensure_version(a,body.expected_version)
        revoke_sessions(db,uid)
        p.evt(db,u["id"],uid,"staff_sessions_revoked","staff",uid,why);audit(db,u["id"],f"Staff account #{uid} sessions revoked")
        return {"ok":True}

@router.post(ROOT+"/accounts/{uid}/revoke-temporary")
def revoke_temporary(uid:int,body:RevokeTemporary,request:Request):
    throttle(request,"security-staff-emergency-revoke",15)
    with transaction(True) as db:
        u=manager(db,request);check_password(u,body.password);why=note(body.reason);a=staff(db,uid,u,True);ensure_version(a,body.expected_version)
        if not db.execute("UPDATE staff_temporary_permissions SET revoked_at=? WHERE staff_id=? AND permission=? AND revoked_at IS NULL AND expires_at>?",
                          (now(),uid,body.permission,now())).rowcount:fail("Active temporary permission not found",404)
        db.execute("UPDATE staff_accounts SET version=version+1,updated_at=? WHERE user_id=?",(now(),uid))
        p.evt(db,u["id"],uid,"temporary_revoked","staff",uid,why);audit(db,u["id"],f"Staff account #{uid} temporary permission revoked")
        return {"ok":True}

@router.get(ROOT+"/dashboard")
def dashboard(request:Request):
    with transaction() as db:
        u=manager(db,request);clause="TRUE" if u["role"]=="admin" else "a.owner_id=?";args=() if u["role"]=="admin" else (u["id"],)
        metrics=one(db,"""SELECT count(*) total,count(*) FILTER(WHERE a.status='active') active,
        count(*) FILTER(WHERE a.status='disabled') disabled,count(*) FILTER(WHERE a.status='pending') pending,
        count(*) FILTER(WHERE a.status='active' AND NOT EXISTS(SELECT 1 FROM admin_mfa m WHERE m.user_id=a.user_id AND m.enabled)) unprotected
        FROM staff_accounts a WHERE """+clause,args)
        metrics["pendingReviews"]=one(db,"SELECT count(*) n FROM staff_access_requests q JOIN staff_accounts a ON a.user_id=q.staff_id WHERE q.status='pending' AND q.expires_at>? AND "+clause,(now(),*args))["n"]
        metrics["denied24h"]=one(db,"SELECT count(*) n FROM staff_access_events e JOIN staff_accounts a ON a.user_id=e.staff_id WHERE e.action IN ('access_denied','resource_denied') AND e.at>? AND "+clause,(now()-DAY,*args))["n"]
        metrics["temporaryActive"]=one(db,"SELECT count(*) n FROM staff_temporary_permissions t JOIN staff_accounts a ON a.user_id=t.staff_id WHERE t.revoked_at IS NULL AND t.expires_at>? AND "+clause,(now(),*args))["n"]
        return metrics

@router.get(ROOT+"/events")
def events(request:Request,cursor:Cursor=None,limit:Limit=25):
    with transaction() as db:
        u=manager(db,request)
        sql="SELECT e.id,e.actor_id,e.staff_id,e.action,e.resource_type,e.resource_id,e.at,e.note FROM staff_access_events e WHERE e.id<?";args=[decode(cursor) or MAX_BIGINT]
        if u["role"]=="partner":sql+=" AND (e.actor_id=? OR EXISTS(SELECT 1 FROM staff_accounts a WHERE a.user_id=e.staff_id AND a.owner_id=?))";args.extend([u["id"],u["id"]])
        rs=rows(db,sql+" ORDER BY e.id DESC LIMIT ?",(*args,limit+1))
        return page_result(rs,limit,lambda xs:xs,lambda x:str(x["id"]))

@router.post("/auth/staff/password")
def initial_password(body:InitialPassword,request:Request):
    throttle(request,"security-staff-password",6)
    with transaction(True) as db:
        u=actor(db,request);a=p.managed(db,u["id"])
        if not a or not a["must_change_password"]:fail("Initial credential change is not available",403)
        check_password(u,body.current_password)
        if body.current_password==body.new_password:fail("Choose a different private password")
        db.execute("UPDATE users SET password=? WHERE id=?",(password_hash(body.new_password),u["id"]))
        db.execute("UPDATE staff_accounts SET must_change_password=false,version=version+1,updated_at=? WHERE user_id=?",(now(),u["id"]))
        revoke_sessions(db,u["id"]);p.evt(db,u["id"],u["id"],"initial_password_changed","staff",u["id"])
        audit(db,u["id"],"Managed staff initial password changed");return {"signInRequired":True}

def maintenance():
    # Expiry is checked on authorization even if worker is down.
    with transaction(True) as db:
        q=rows(db,"SELECT id,staff_id FROM staff_access_requests WHERE status='pending' AND expires_at<=? ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED",(now(),))
        for r in q:
            db.execute("UPDATE staff_access_requests SET status='expired' WHERE id=?",(r["id"],))
            p.evt(db,None,r["staff_id"],"access_expired","request",r["id"])
        grants=rows(db,"SELECT staff_id,permission,request_id FROM staff_temporary_permissions WHERE revoked_at IS NULL AND expires_at<=? ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED",(now(),))
        for g in grants:
            db.execute("UPDATE staff_temporary_permissions SET revoked_at=? WHERE staff_id=? AND permission=?",(now(),g["staff_id"],g["permission"]))
            p.evt(db,None,g["staff_id"],"temporary_expired","request",g["request_id"])
        return len(q)+len(grants)
