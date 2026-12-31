"""Deny-by-default managed staff boundaries, independent of client routes.

Only brand-new managed staff identities enter this boundary. Existing owner and
root admin identities retain their previous access. Scoped staff must never be
passed to a legacy owner/admin endpoint, even if the account's login role matches.
"""
from .db import now,one,rows
from .validation import fail

PERMISSIONS={"orders.read","orders.prepare","menu.read","menu.availability","support.read","support.reply","finance.read","analytics.read","security.read"}
PARTNER_PERMISSIONS={"orders.read","orders.prepare","menu.read","menu.availability","finance.read","analytics.read"}
EMERGENCY=PERMISSIONS-{"security.read"}
# Dependencies are explicit; do not silently grant extra access.
DEPENDENCIES={"orders.prepare":"orders.read","menu.availability":"menu.read","support.reply":"support.read"}
WORK_ROUTES={
    ("GET","/staff/work/orders"),("POST","/staff/work/orders/{oid}/prepare"),
    ("GET","/staff/work/menu"),("POST","/staff/work/menu/{did}/availability"),
    ("GET","/staff/work/support"),("GET","/staff/work/support/{tid}"),
    ("POST","/staff/work/support/{tid}/reply"),
    ("GET","/staff/work/finance"),("GET","/staff/work/analytics"),("GET","/staff/work/security"),
}
SETUP_ROUTES={
    ("GET","/{role}/view"),("GET","/auth/me"),("POST","/auth/logout"),
    ("GET","/auth/security"),("POST","/auth/staff/password"),
    ("POST","/auth/security/mfa/start"),("POST","/auth/security/mfa/confirm"),
}
OWN_ROUTES=SETUP_ROUTES|{("POST","/auth/security/revoke")}

def managed(db,uid):
    return one(db,"""SELECT a.*,r.name role_name,r.department,r.permissions,r.owner_id role_owner
    FROM staff_accounts a JOIN staff_roles r ON r.id=a.role_id WHERE a.user_id=?""",(uid,))

def effective(db,a,t=None):
    t=now() if t is None else t
    ps=set(a["permissions"])
    if a["status"]!="active":return set()
    # Role scope / ownership must still match; earlier grants are not a bypass.
    if a["role_owner"]!=a["owner_id"]:return set()
    for rec in rows(db,"SELECT permission FROM staff_temporary_permissions WHERE staff_id=? AND revoked_at IS NULL AND expires_at>?",(a["user_id"],t)):
        ps.add(rec["permission"])
    for action,read in DEPENDENCIES.items():
        if read not in ps:ps.discard(action)
    return ps

def eligible(db,a):
    if a["status"]!="active" or a["role_owner"]!=a["owner_id"]:return False
    if a["owner_id"] is not None:
        return bool(one(db,"""SELECT 1 FROM restaurants r JOIN users u ON u.id=r.owner_id
              WHERE r.id=? AND r.owner_id=? AND u.role='partner' AND u.blocked=0""",(a["restaurant_id"],a["owner_id"])))
    return True

def route_tuple(request):
    path=getattr(request.scope.get("route"),"path","")
    if path.startswith("/api/v1"):path=path[7:]
    return request.method,path

def enforce(db,request,u,a):
    request.state.staff_actor=u["id"]
    if not eligible(db,a):fail("Staff account unavailable",403)
    key=route_tuple(request)
    if key not in OWN_ROUTES and key not in WORK_ROUTES:fail("Managed staff must use their authorized workspace",403)
    setup=a["must_change_password"] or u["session_method"]!="password_totp"
    if setup and key not in SETUP_ROUTES:fail("Complete password change and authenticator enrollment",403)
    if a["must_change_password"] and key in {("POST","/auth/security/mfa/start"),("POST","/auth/security/mfa/confirm")}:
        fail("Change the initial password before enrolling MFA",403)
    if not setup and key[1]=="/auth/staff/password":
        fail("Initial password has already been changed",409)
    if u["role"] not in ("admin","partner"):fail("Invalid managed staff identity",403)

def access(db,request,u,permission):
    a=managed(db,u["id"])
    if not a or not eligible(db,a) or a["must_change_password"] or u["session_method"]!="password_totp" or permission not in effective(db,a):
        fail("This permission is not granted",403)
    return a

def scope(db,a,alias="r"):
    # alias is always an internal fixed SQL identifier. Never interpolate user text.
    cond=[];args=[]
    if a["owner_id"] is not None:cond.append(f"{alias}.owner_id=?");args.append(a["owner_id"])
    if a["scope_kind"]=="restaurant":cond.append(f"{alias}.id=?");args.append(a["restaurant_id"])
    elif a["scope_kind"]=="city":cond.append(f"swad_city({alias}.profile::jsonb->>'city')=swad_city(?)");args.append(a["city"])
    elif a["scope_kind"]=="zone":
        cond.append(f"""EXISTS(SELECT 1 FROM delivery_zones sz WHERE sz.id=? AND
          sz.city_key=swad_city({alias}.profile::jsonb->>'city') AND sz.area_key=lower(btrim({alias}.profile::jsonb->>'area')))""")
        args.append(a["zone_id"])
    elif a["scope_kind"]!="global":return "FALSE",[]
    return " AND ".join(cond) or "TRUE",args

def restaurant(db,a,rid,lock=False):
    clause,args=scope(db,a)
    r=one(db,"SELECT r.* FROM restaurants r WHERE r.id=? AND "+clause+(" FOR UPDATE OF r" if lock else ""),(rid,*args))
    if not r:fail("Resource not found",404)
    return r

def context(db,u,a):
    from . import mfa,field_crypto
    rec=mfa.factor(db,u["id"])
    return {"managedStaff":True,"userId":u["id"],"name":u["name"],"roleName":a["role_name"],"department":a["department"],
        "scopeKind":a["scope_kind"],"city":a["city"],"zoneId":a["zone_id"],"restaurantId":a["restaurant_id"],
        "version":a["version"],"mustChangePassword":a["must_change_password"],"mfaEnabled":bool(rec and rec["enabled"]),
        "encryptionConfigured":field_crypto.key() is not None,"setupRequired":a["must_change_password"] or u["session_method"]!="password_totp",
        "permissions":sorted(effective(db,a)) if not a["must_change_password"] and u["session_method"]=="password_totp" else []}

def evt(db,actor,staff,action,resource_type="",resource_id=None,note=""):
    db.execute("INSERT INTO staff_access_events(actor_id,staff_id,action,resource_type,resource_id,at,note) VALUES(?,?,?,?,?,?,?)",
               (actor,staff,action,resource_type,resource_id,now(),note))
